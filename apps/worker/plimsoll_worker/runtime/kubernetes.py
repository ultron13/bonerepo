"""Generators as bare pods, one per ordinal.

A pod rather than a Job or a Deployment, and that is the whole design. Both of
the others exist to make work survive the loss of a node, and invariant 6 says
a generator must not: a Job retries under `backoffLimit`, a Deployment
reschedules, and either would restart a generator mid-run. A restarted
generator rejoins with an empty histogram and a fresh ramp-up, so the run it
rejoins reports numbers that describe neither the old load nor the new. Losing
capacity is a result that can be reported; quietly changing the experiment is
not. `restartPolicy: Never` on a pod nothing owns is the only shape that fails
the way this system needs it to.

The pod name is the handle, and it is derived from the run and the ordinal
rather than generated. That makes provisioning idempotent against a worker
that died between creating a pod and recording it: the second attempt collides
by name instead of quietly doubling the load.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from kubernetes_asyncio import client, config
from kubernetes_asyncio.client.exceptions import ApiException

from plimsoll_contracts.targets import never_in
from plimsoll_worker.addresses import look_up, look_up_all
from plimsoll_worker.runtime.base import (
    Egress,
    GeneratorHandle,
    GeneratorSpec,
    GeneratorState,
    LimitsNotApplied,
    in_bytes,
)

DEFAULT_MEMORY_LIMIT = "2Gi"
DEFAULT_CPU_LIMIT = 2.0

# Phases that mean the pod still exists as capacity. `Succeeded` and `Failed`
# are terminal: the generator is gone, and a run watching for capacity loss
# needs to see that rather than a pod object that still answers.
LIVE_PHASES = frozenset({"Pending", "Running", "Unknown"})

RUN_LABEL = "plimsoll.run"
ORDINAL_LABEL = "plimsoll.ordinal"
# What the chart's NetworkPolicy selects. Without it on the pod the policy
# matches nothing, and a generator may reach anything the cluster can.
COMPONENT_LABEL = "plimsoll.component"
COMPONENT = "generator"

DEFAULT_NAMESPACE = "plimsoll-generators"
# Another worker may write the policy of a run between our reading and our writing.
POLICY_TRIES = 5


def pod_name(run_id: uuid.UUID, ordinal: int) -> str:
    """Deterministic, and a valid DNS-1123 label.

    A UUID is 36 characters and the limit is 63, so the ordinal fits with room
    to spare. Deriving it rather than generating one is what makes a repeated
    provision collide instead of doubling the load.
    """
    return f"plimsoll-gen-{run_id}-{ordinal}"


def policy_name(run_id: uuid.UUID | str) -> str:
    return f"plimsoll-run-{run_id}"


def _addresses_in(policy: Any) -> set[str]:
    """Each single address that a run's policy lets through. Its networks are in the run."""
    found = set()
    for rule in policy.spec.egress or []:
        for place in rule.to or []:
            if place.ip_block is None:
                continue
            network = ipaddress.ip_network(place.ip_block.cidr, strict=False)
            if network.num_addresses == 1:
                found.add(str(network.network_address))
    return found


def _run_of(pod: str) -> str:
    return pod.removeprefix("plimsoll-gen-").rsplit("-", 1)[0]


def within(network: str, permitted: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The part of `network` that the operator lets any generator reach, as the
    blocks a NetworkPolicy takes."""
    wanted = ipaddress.ip_network(network, strict=False)
    blocks = []
    for entry in permitted:
        allowed = ipaddress.ip_network(entry["cidr"], strict=False)
        if allowed.version != wanted.version or not allowed.overlaps(wanted):
            continue
        # Two networks that overlap are one inside the other.
        inner = wanted if wanted.prefixlen >= allowed.prefixlen else allowed
        holes = [ipaddress.ip_network(hole, strict=False) for hole in entry.get("except") or []]
        for closed in map(ipaddress.ip_network, never_in(str(inner))):
            if not any(h.version == closed.version and h.supernet_of(closed) for h in holes):  # type: ignore[arg-type]
                holes.append(closed)
        if any(hole.supernet_of(inner) for hole in holes if hole.version == inner.version):  # type: ignore[arg-type]
            continue
        block: dict[str, Any] = {"cidr": str(inner)}
        if kept := [str(h) for h in holes if h.version == inner.version and h.subnet_of(inner)]:  # type: ignore[arg-type]
            block["except"] = kept
        blocks.append(block)
    return blocks


def _memory(limit: str | None) -> str:
    """Docker's `2g` and Kubernetes' `2Gi` mean the same thing and are spelled
    differently. Pools are configured once, so the translation lives here
    rather than in every pool."""
    value = (limit or DEFAULT_MEMORY_LIMIT).strip()
    if value.lower().endswith(("gi", "mi", "ki")):
        return value[:-2] + value[-2:].capitalize()
    if value.lower().endswith(("g", "m", "k")):
        return f"{value[:-1]}{value[-1].upper()}i"
    return value


def _at_most_a_gigabyte(size: str) -> str:
    return "1Gi" if in_bytes(size) > 1024**3 else _memory(size)


class KubernetesRuntime:
    """The production runtime. Docker is the development one."""

    def __init__(
        self,
        namespace: str | None = None,
        *,
        api: Any | None = None,
        policies: Any | None = None,
        permitted: list[dict[str, Any]] | None = None,
    ) -> None:
        self._namespace = namespace or os.environ.get(
            "PLIMSOLL_GENERATOR_NAMESPACE", DEFAULT_NAMESPACE
        )
        self._api = api
        self._policies = policies
        # What the operator lets any generator reach at all. A run gets the part of it
        # that its organisation permits.
        self._permitted: list[dict[str, Any]] = (
            json.loads(os.environ.get("PLIMSOLL_GENERATOR_EGRESS") or "[]")
            if permitted is None
            else permitted
        )
        self._reached: dict[uuid.UUID, set[str]] = {}
        self._applied: dict[uuid.UUID, list[dict[str, Any]]] = {}
        self._loaded = api is not None

    async def _core(self) -> Any:
        if not self._loaded:
            try:
                # In-cluster first: the worker runs as a pod in production and
                # its service account is the credential. A kubeconfig is the
                # development and operator case.
                config.load_incluster_config()
            except config.ConfigException:
                await config.load_kube_config()
            self._loaded = True
        if self._api is None:
            self._api = client.CoreV1Api()
        return self._api

    async def _networking(self) -> Any:
        await self._core()
        if self._policies is None:
            self._policies = client.NetworkingV1Api()
        return self._policies

    async def limit_egress(
        self, run_id: uuid.UUID, handles: list[GeneratorHandle], egress: Egress
    ) -> None:
        """One NetworkPolicy for the run, beside the chart's own.

        The chart's lets every generator reach the API, the resolver and the object
        store. Policies add up, so this one says only what is this run's.
        """
        reached = self._reached.setdefault(run_id, set())
        # Added to and never taken from: a generator may still hold a connection to
        # an address that its name has stopped giving.
        reached |= await asyncio.to_thread(look_up_all, egress.hosts)
        blocks = self._blocks(reached, egress)
        if not blocks:
            raise LimitsNotApplied(await asyncio.to_thread(self._nowhere, egress))
        if self._applied.get(run_id) == blocks:
            return
        api = await self._networking()
        try:
            for _ in range(POLICY_TRIES):
                try:
                    await api.create_namespaced_network_policy(
                        self._namespace, self._policy(run_id, blocks)
                    )
                    break
                except ApiException as exc:
                    if exc.status != 409:
                        raise
                # Several workers look after one run in turn, and each has seen the addresses
                # that it has seen. What is there is the only place that has them all.
                try:
                    there = await api.read_namespaced_network_policy(
                        policy_name(run_id), self._namespace
                    )
                except ApiException as exc:
                    if exc.status != 404:
                        raise
                    continue
                reached |= _addresses_in(there)
                blocks = self._blocks(reached, egress)
                try:
                    await api.replace_namespaced_network_policy(
                        policy_name(run_id),
                        self._namespace,
                        # Refused when another worker has changed it since.
                        self._policy(run_id, blocks, there.metadata.resource_version),
                    )
                    break
                except ApiException as exc:
                    if exc.status not in (404, 409):
                        raise
            else:
                raise LimitsNotApplied("The run's network policy keeps being changed by others.")
        except ApiException as exc:
            if exc.status != 403:
                raise
            raise LimitsNotApplied(
                "The worker may not read, create or change network policies. Upgrade the chart "
                "with the images: its Role has to allow all three."
            ) from exc
        self._applied[run_id] = blocks

    def _blocks(self, reached: set[str], egress: Egress) -> list[dict[str, Any]]:
        blocks: list[dict[str, Any]] = []
        for target in [*sorted(reached), *egress.networks]:
            blocks += [b for b in within(target, self._permitted) if b not in blocks]
        return blocks

    def _policy(
        self, run_id: uuid.UUID, blocks: list[dict[str, Any]], version: str | None = None
    ) -> dict[str, Any]:
        return {
            "apiVersion": "networking.k8s.io/v1",
            "kind": "NetworkPolicy",
            "metadata": {
                "name": policy_name(run_id),
                "namespace": self._namespace,
                "labels": {RUN_LABEL: str(run_id), COMPONENT_LABEL: COMPONENT},
                **({"resourceVersion": version} if version else {}),
            },
            "spec": {
                "podSelector": {"matchLabels": {RUN_LABEL: str(run_id)}},
                "policyTypes": ["Egress"],
                "egress": [{"to": [{"ipBlock": block} for block in blocks]}],
            },
        }

    def _nowhere(self, egress: Egress) -> str:
        found = ", ".join(
            f"{host} is at {', '.join(sorted(look_up(host))) or 'no address'}"
            for host in egress.hosts[:5]
        )
        return (
            f"No target is within what this cluster lets generators reach. {found}. An operator "
            "sets that in the chart, as generators.egress. For a Service inside the cluster, "
            "permit its pods' network as a target too."
        )

    async def _forget(self, runs: set[str]) -> None:
        if not runs:
            return
        api = await self._networking()
        for run_id in runs:
            self._reached.pop(uuid.UUID(run_id), None)
            self._applied.pop(uuid.UUID(run_id), None)
            try:
                await api.delete_namespaced_network_policy(policy_name(run_id), self._namespace)
            except ApiException as exc:
                # Gone already, or from before this worker had them to delete.
                if exc.status not in (403, 404):
                    raise

    def _manifest(self, spec: GeneratorSpec) -> dict[str, Any]:
        return {
            "apiVersion": "v1",
            "kind": "Pod",
            "metadata": {
                "name": pod_name(spec.run_id, spec.ordinal),
                "namespace": self._namespace,
                "labels": {
                    **spec.labels,
                    RUN_LABEL: str(spec.run_id),
                    ORDINAL_LABEL: str(spec.ordinal),
                    COMPONENT_LABEL: COMPONENT,
                },
            },
            "spec": {
                # Invariant 6, stated where Kubernetes reads it.
                "restartPolicy": "Never",
                # A generator that outlives its run is capacity nobody is
                # using and load nobody asked for. This is the backstop for a
                # worker that never gets to tear it down; the reconciler is
                # the normal path.
                "activeDeadlineSeconds": 24 * 60 * 60,
                # It runs a stranger's plan. A credential for the cluster's own
                # API is mounted into every pod unless somebody says not to.
                "automountServiceAccountToken": False,
                "enableServiceLinks": False,
                "securityContext": {
                    "runAsNonRoot": True,
                    "runAsUser": 10001,
                    "seccompProfile": {"type": "RuntimeDefault"},
                },
                # The kubelet ends this pod, and this one alone, when it has written more.
                # Without a limit it is the node that runs out, and with it everybody's.
                "volumes": [{"name": "tmp", "emptyDir": {"sizeLimit": _memory(spec.disk_limit)}}],
                "containers": [
                    {
                        "name": "generator",
                        "image": spec.image,
                        "env": [
                            {"name": key, "value": value}
                            for key, value in sorted(spec.environment.items())
                        ],
                        # Requests equal limits, so a generator is scheduled on
                        # a node that can actually give it what it was sized
                        # for. Under-requesting would let the scheduler pack
                        # generators onto a node that then throttles them, and
                        # a throttled load generator measures itself.
                        "resources": {
                            "requests": {
                                "memory": _memory(spec.memory_limit),
                                "cpu": str(spec.cpu_limit or DEFAULT_CPU_LIMIT),
                                # Not the limit: few come near it, and no node would have
                                # room for many. Unsaid, the cluster asks for the limit.
                                "ephemeral-storage": _at_most_a_gigabyte(spec.disk_limit),
                            },
                            "limits": {
                                "memory": _memory(spec.memory_limit),
                                "cpu": str(spec.cpu_limit or DEFAULT_CPU_LIMIT),
                                "ephemeral-storage": _memory(spec.disk_limit),
                            },
                        },
                        "securityContext": {
                            "allowPrivilegeEscalation": False,
                            "readOnlyRootFilesystem": True,
                            "runAsNonRoot": True,
                            "capabilities": {"drop": ["ALL"]},
                        },
                        "volumeMounts": [{"name": "tmp", "mountPath": "/tmp"}],  # noqa: S108
                    }
                ],
            },
        }

    async def provision(self, specs: list[GeneratorSpec]) -> list[GeneratorHandle]:
        """All of them or none of them.

        A half-provisioned run is worse than a failed one: the pods that were
        created carry no database row yet, so nothing downstream knows to reap
        them and they outlive the run that wanted them.
        """
        api = await self._core()
        handles: list[GeneratorHandle] = []
        try:
            for spec in specs:
                await api.create_namespaced_pod(self._namespace, self._manifest(spec))
                handles.append(
                    GeneratorHandle(
                        ordinal=spec.ordinal,
                        external_ref=pod_name(spec.run_id, spec.ordinal),
                    )
                )
        except Exception:
            await self.teardown(handles)
            raise
        return handles

    async def find_by_run(self, run_id: uuid.UUID) -> list[GeneratorHandle]:
        """What this run actually has, asked of the cluster rather than the
        database. The two disagree exactly when it matters."""
        api = await self._core()
        listing = await api.list_namespaced_pod(
            self._namespace, label_selector=f"{RUN_LABEL}={run_id}"
        )
        found = []
        for pod in listing.items:
            ordinal = (pod.metadata.labels or {}).get(ORDINAL_LABEL)
            # One that is being deleted is on its way out, and is nobody's generator.
            if ordinal is None or getattr(pod.metadata, "deletion_timestamp", None):
                continue
            found.append(GeneratorHandle(ordinal=int(ordinal), external_ref=pod.metadata.name))
        return sorted(found, key=lambda handle: handle.ordinal)

    async def over_disk(self, run_id: uuid.UUID) -> list[int]:
        """The kubelet has ended them already, and said why."""
        api = await self._core()
        listing = await api.list_namespaced_pod(
            self._namespace, label_selector=f"{RUN_LABEL}={run_id}"
        )
        return sorted(
            int((pod.metadata.labels or {}).get(ORDINAL_LABEL) or 0)
            for pod in listing.items
            if pod.status.reason == "Evicted" and _wrote_too_much(pod.status.message or "")
        )

    async def status(self, handles: list[GeneratorHandle]) -> list[GeneratorState]:
        api = await self._core()
        states = []
        for handle in handles:
            try:
                pod = await api.read_namespaced_pod(handle.external_ref, self._namespace)
            except ApiException as exc:
                if exc.status != 404:
                    raise
                states.append(GeneratorState(ordinal=handle.ordinal, present=False))
                continue
            states.append(
                GeneratorState(
                    ordinal=handle.ordinal,
                    present=pod.status.phase in LIVE_PHASES,
                    exit_code=_exit_code(pod),
                )
            )
        return states

    async def abandoned(self, older_than: timedelta) -> list[GeneratorHandle]:
        """Pods that finished long ago and were never removed. Never a live
        one: ending a generator is the reconciler's decision."""
        api = await self._core()
        listing = await api.list_namespaced_pod(
            self._namespace, label_selector=f"{COMPONENT_LABEL}={COMPONENT}"
        )
        cutoff = datetime.now(UTC) - older_than
        return [
            GeneratorHandle(
                ordinal=int((pod.metadata.labels or {}).get(ORDINAL_LABEL) or 0),
                external_ref=pod.metadata.name,
            )
            for pod in listing.items
            if pod.status.phase not in LIVE_PHASES and pod.metadata.creation_timestamp < cutoff
        ]

    async def teardown(self, handles: list[GeneratorHandle]) -> None:
        api = await self._core()
        for handle in handles:
            try:
                await api.delete_namespaced_pod(
                    handle.external_ref,
                    self._namespace,
                    # The agent is asked to finish and upload what it has. A
                    # zero grace period would truncate the results the run
                    # exists to produce.
                    grace_period_seconds=30,
                )
            except ApiException as exc:
                if exc.status != 404:
                    raise
                # Already gone is the outcome teardown wanted.
        await self._forget({_run_of(handle.external_ref) for handle in handles})

    async def check(self, image: str) -> tuple[bool, str]:
        """Can this runtime create a generator right now?

        The image is deliberately not verified. Kubernetes pulls on the node
        that ends up scheduling the pod, so nothing the control plane can ask
        would be true of every node -- and answering from the worker's own view
        would be a check that passes and then fails at pull time. What is worth
        checking is what this system actually needs: an API server that answers
        and permission to create a pod in the namespace.
        """
        try:
            api = await self._core()
        except Exception as exc:
            return False, f"The cluster is unreachable: {exc}"

        review = client.V1SelfSubjectAccessReview(
            spec=client.V1SelfSubjectAccessReviewSpec(
                resource_attributes=client.V1ResourceAttributes(
                    namespace=self._namespace, verb="create", resource="pods"
                )
            )
        )
        try:
            answer = await client.AuthorizationV1Api(
                api.api_client
            ).create_self_subject_access_review(review)
        except ApiException as exc:
            return False, f"The cluster refused the access review: {exc.reason}."
        if not answer.status.allowed:
            return False, (
                f"This service account may not create pods in {self._namespace}. "
                f"{answer.status.reason or ''}".strip()
            )
        return True, (
            f"The cluster is reachable and pods may be created in {self._namespace}. "
            f"The image {image} is pulled by the node that schedules the generator."
        )


def _wrote_too_much(message: str) -> bool:
    """Not for a node that is short of disk whoever used it, which says "low on resource"."""
    said = ("exceeds the total limit", "exceeds the limit", "exceeded its local")
    return any(words in message for words in said)


def _exit_code(pod: Any) -> int | None:
    for status in pod.status.container_statuses or []:
        terminated = getattr(status.state, "terminated", None)
        if terminated is not None:
            return int(terminated.exit_code)
    return None
