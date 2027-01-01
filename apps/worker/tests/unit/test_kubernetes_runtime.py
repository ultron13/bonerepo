"""What the manifest says, and what the runtime does with what comes back.

A fake API server rather than a real cluster: these are assertions about the
shape of the pod this system asks for, and about how it reads the answers.
Whether a cluster accepts that shape is a different question, answered by
applying the manifest to a real API server.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from kubernetes_asyncio.client.exceptions import ApiException

from plimsoll_worker.runtime import kubernetes
from plimsoll_worker.runtime.base import Egress, GeneratorHandle, GeneratorSpec, LimitsNotApplied
from plimsoll_worker.runtime.kubernetes import KubernetesRuntime, _memory, pod_name

RUN = uuid.UUID("11111111-2222-3333-4444-555555555555")


class FakePolicies:
    def __init__(self) -> None:
        self.kept: dict[str, dict[str, Any]] = {}
        self.writes = 0

    async def read_namespaced_network_policy(self, name: str, _: str) -> Any:
        if name not in self.kept:
            raise ApiException(status=404)
        return SimpleNamespace(
            metadata=SimpleNamespace(resource_version=str(self.writes)),
            spec=SimpleNamespace(
                egress=[
                    SimpleNamespace(
                        to=[
                            SimpleNamespace(ip_block=SimpleNamespace(cidr=item["ipBlock"]["cidr"]))
                            for item in rule["to"]
                        ]
                    )
                    for rule in self.kept[name].get("spec", {}).get("egress", [])
                ]
            ),
        )

    async def create_namespaced_network_policy(self, _: str, body: dict[str, Any]) -> None:
        if body["metadata"]["name"] in self.kept:
            raise ApiException(status=409)
        self.writes += 1
        self.kept[body["metadata"]["name"]] = body

    async def replace_namespaced_network_policy(
        self, name: str, _: str, body: dict[str, Any]
    ) -> None:
        if body["metadata"]["resourceVersion"] != str(self.writes):
            raise ApiException(status=409)
        self.writes += 1
        self.kept[name] = body

    async def delete_namespaced_network_policy(self, name: str, _: str) -> None:
        if self.kept.pop(name, None) is None:
            raise ApiException(status=404)


class FakeApi:
    def __init__(self, pods: dict[str, Any] | None = None) -> None:
        self.created: list[dict[str, Any]] = []
        self.deleted: list[tuple[str, int | None]] = []
        self.pods = pods or {}
        self.refuse_after: int | None = None

    async def create_namespaced_pod(self, namespace: str, body: dict[str, Any]) -> None:
        if self.refuse_after is not None and len(self.created) >= self.refuse_after:
            raise ApiException(status=409, reason="AlreadyExists")
        self.created.append(body)

    async def list_namespaced_pod(self, namespace: str, label_selector: str = "") -> Any:
        wanted = label_selector.split("=", 1)[1] if "=" in label_selector else None
        items = [
            pod
            for pod in self.pods.values()
            if wanted is None or (pod.metadata.labels or {}).get("plimsoll.run") == wanted
        ]
        return SimpleNamespace(items=items)

    async def read_namespaced_pod(self, name: str, namespace: str) -> Any:
        if name not in self.pods:
            raise ApiException(status=404, reason="NotFound")
        return self.pods[name]

    async def delete_namespaced_pod(
        self, name: str, namespace: str, grace_period_seconds: int | None = None
    ) -> None:
        if name not in self.pods:
            raise ApiException(status=404, reason="NotFound")
        self.deleted.append((name, grace_period_seconds))
        del self.pods[name]


def _pod(ordinal: int, phase: str, exit_code: int | None = None) -> Any:
    terminated = SimpleNamespace(exit_code=exit_code) if exit_code is not None else None
    return SimpleNamespace(
        metadata=SimpleNamespace(
            name=pod_name(RUN, ordinal),
            labels={"plimsoll.run": str(RUN), "plimsoll.ordinal": str(ordinal)},
        ),
        status=SimpleNamespace(
            phase=phase,
            reason=None,
            message=None,
            container_statuses=[SimpleNamespace(state=SimpleNamespace(terminated=terminated))],
        ),
    )


def _spec(ordinal: int, **overrides: Any) -> GeneratorSpec:
    body: dict[str, Any] = {
        "run_id": RUN,
        "ordinal": ordinal,
        "image": "ghcr.io/ultron13/plimsoll-generator:0.1.0",
        "network": "",
        "environment": {"PLIMSOLL_RUN_ID": str(RUN)},
    }
    body.update(overrides)
    return GeneratorSpec(**body)


async def test_a_generator_never_restarts() -> None:
    """Invariant 6. A Job would retry and a Deployment would reschedule; the
    pod says Never, which is why it is a bare pod."""
    api = FakeApi()
    await KubernetesRuntime(policies=FakePolicies(), api=api).provision([_spec(0)])
    assert api.created[0]["kind"] == "Pod"
    assert api.created[0]["spec"]["restartPolicy"] == "Never"


async def test_a_generator_is_bounded_and_requests_what_it_limits() -> None:
    """Under-requesting lets the scheduler pack generators onto a node that
    then throttles them, and a throttled load generator measures itself."""
    api = FakeApi()
    await KubernetesRuntime(policies=FakePolicies(), api=api).provision(
        [_spec(0, memory_limit="4g", cpu_limit=3.0)]
    )
    resources = api.created[0]["spec"]["containers"][0]["resources"]
    disk = "ephemeral-storage"
    assert resources["limits"] == {"memory": "4Gi", "cpu": "3.0", disk: "10Gi"}
    # All but the disk: no node has room for many who might fill theirs.
    assert resources["requests"] == {**resources["limits"], disk: "1Gi"}


async def test_what_a_generator_writes_is_bounded_and_said() -> None:
    api = FakeApi()
    await KubernetesRuntime(policies=FakePolicies(), api=api).provision(
        [_spec(0, disk_limit="500m")]
    )
    pod = api.created[0]["spec"]
    assert pod["volumes"] == [{"name": "tmp", "emptyDir": {"sizeLimit": "500Mi"}}]
    resources = pod["containers"][0]["resources"]
    assert resources["limits"]["ephemeral-storage"] == "500Mi"
    assert resources["requests"]["ephemeral-storage"] == "500Mi"

    # In the kubelet's words. The last is about the node, whoever filled it.
    pods = {}
    for ordinal, message in enumerate(
        (
            "Pod ephemeral local storage usage exceeds the total limit of containers 10Gi. ",
            'Usage of EmptyDir volume "tmp" exceeds the limit "10Gi". ',
            'Container generator exceeded its local ephemeral storage limit "10Gi". ',
            "The node was low on resource: ephemeral-storage. ",
        )
    ):
        pods[f"p{ordinal}"] = pod = _pod(ordinal, "Failed")
        pod.status.reason, pod.status.message = "Evicted", message
    pods["alive"] = _pod(4, "Running")
    runtime = KubernetesRuntime(policies=FakePolicies(), api=FakeApi(pods))
    assert await runtime.over_disk(RUN) == [0, 1, 2]


async def test_a_pool_that_says_nothing_still_gets_a_bound() -> None:
    api = FakeApi()
    await KubernetesRuntime(policies=FakePolicies(), api=api).provision([_spec(0)])
    limits = api.created[0]["spec"]["containers"][0]["resources"]["limits"]
    assert limits["memory"] == "2Gi" and limits["cpu"] == "2.0"


@pytest.mark.parametrize(
    ("given", "expected"),
    [("2g", "2Gi"), ("512m", "512Mi"), ("4Gi", "4Gi"), ("1024Mi", "1024Mi"), (None, "2Gi")],
)
def test_docker_memory_sizes_are_understood(given: str | None, expected: str) -> None:
    """Pools are configured once and used by both runtimes, so `2g` has to
    mean the same thing in each."""
    assert _memory(given) == expected


async def test_provisioning_is_all_or_nothing() -> None:
    """A pod created without a database row is one nothing will ever reap."""
    api = FakeApi()
    api.refuse_after = 2
    runtime = KubernetesRuntime(policies=FakePolicies(), api=api)
    api.pods = {pod_name(RUN, 0): _pod(0, "Pending"), pod_name(RUN, 1): _pod(1, "Pending")}

    with pytest.raises(ApiException):
        await runtime.provision([_spec(0), _spec(1), _spec(2)])

    assert [name for name, _ in api.deleted] == [pod_name(RUN, 0), pod_name(RUN, 1)]
    assert api.pods == {}


async def test_a_name_is_derived_so_a_repeat_collides_rather_than_doubling() -> None:
    """A worker that died after creating a pod and before recording it must
    not be able to create a second one driving the same load."""
    assert pod_name(RUN, 3) == f"plimsoll-gen-{RUN}-3"
    assert len(pod_name(RUN, 3)) <= 63


async def test_a_run_finds_its_own_pods_and_no_others() -> None:
    other = uuid.uuid4()
    api = FakeApi(
        {
            pod_name(RUN, 1): _pod(1, "Running"),
            pod_name(RUN, 0): _pod(0, "Running"),
            "plimsoll-gen-other-0": SimpleNamespace(
                metadata=SimpleNamespace(
                    name="plimsoll-gen-other-0",
                    labels={"plimsoll.run": str(other), "plimsoll.ordinal": "0"},
                ),
                status=SimpleNamespace(phase="Running", container_statuses=[]),
            ),
        }
    )
    found = await KubernetesRuntime(policies=FakePolicies(), api=api).find_by_run(RUN)
    assert [handle.ordinal for handle in found] == [0, 1]


async def test_a_finished_pod_is_capacity_loss_not_a_live_generator() -> None:
    """`Succeeded` and `Failed` are terminal. A run watching for capacity loss
    has to see that rather than a pod object that still answers."""
    api = FakeApi(
        {
            pod_name(RUN, 0): _pod(0, "Running"),
            pod_name(RUN, 1): _pod(1, "Failed", exit_code=137),
            pod_name(RUN, 2): _pod(2, "Succeeded", exit_code=0),
        }
    )
    states = await KubernetesRuntime(policies=FakePolicies(), api=api).status(
        [GeneratorHandle(ordinal=i, external_ref=pod_name(RUN, i)) for i in range(3)]
    )
    assert [state.present for state in states] == [True, False, False]
    assert [state.exit_code for state in states] == [None, 137, 0]


async def test_a_pod_that_is_gone_reports_absent_rather_than_raising() -> None:
    states = await KubernetesRuntime(policies=FakePolicies(), api=FakeApi()).status(
        [GeneratorHandle(ordinal=0, external_ref=pod_name(RUN, 0))]
    )
    assert states == [
        type(states[0])(ordinal=0, present=False, exit_code=None),
    ]


async def test_teardown_gives_the_agent_time_to_upload() -> None:
    """A zero grace period truncates the results the run exists to produce."""
    api = FakeApi({pod_name(RUN, 0): _pod(0, "Running")})
    await KubernetesRuntime(policies=FakePolicies(), api=api).teardown(
        [GeneratorHandle(ordinal=0, external_ref=pod_name(RUN, 0))]
    )
    assert api.deleted == [(pod_name(RUN, 0), 30)]


async def test_tearing_down_something_already_gone_is_the_outcome_wanted() -> None:
    api = FakeApi()
    await KubernetesRuntime(policies=FakePolicies(), api=api).teardown(
        [GeneratorHandle(ordinal=0, external_ref=pod_name(RUN, 0))]
    )
    assert api.deleted == []


ANYWHERE_PUBLIC = [{"cidr": "0.0.0.0/0", "except": ["10.0.0.0/8", "169.254.0.0/16"]}]


@pytest.mark.parametrize(
    ("wanted", "blocks"),
    [
        ("203.0.113.7", [{"cidr": "203.0.113.7/32"}]),
        ("10.1.2.3", []),
        ("2001:db8::1", []),
        # Wider than one of the holes, so the hole stays.
        ("169.0.0.0/8", [{"cidr": "169.0.0.0/8", "except": ["169.254.0.0/16"]}]),
        # A hole that the operator did not think of.
        ("100.64.0.0/10", [{"cidr": "100.64.0.0/10", "except": ["100.100.100.200/32"]}]),
        ("168.63.129.16/32", []),
    ],
)
def test_a_run_gets_no_more_than_the_operator_lets_any(
    wanted: str, blocks: list[dict[str, Any]]
) -> None:
    assert kubernetes.within(wanted, ANYWHERE_PUBLIC) == blocks
    # The other way round, the organisation asks for more than there is.
    assert kubernetes.within("10.0.0.0/8", [{"cidr": "10.20.0.0/16"}]) == [{"cidr": "10.20.0.0/16"}]


def _places(policies: FakePolicies, run_id: uuid.UUID) -> list[str]:
    [rule] = policies.kept[kubernetes.policy_name(run_id)]["spec"]["egress"]
    return [item["ipBlock"]["cidr"] for item in rule["to"]]


async def test_each_run_has_limits_of_its_own_that_follow_its_target(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    where = {"shop.test": {"203.0.113.7"}, "bank.test": {"198.51.100.1"}}
    monkeypatch.setattr(
        kubernetes, "look_up_all", lambda hosts: set().union(*(where[h] for h in hosts))
    )
    policies, other = FakePolicies(), uuid.uuid4()
    runtime = KubernetesRuntime(
        namespace="g", api=FakeApi(), policies=policies, permitted=ANYWHERE_PUBLIC
    )
    shop = Egress(hosts=["shop.test"], networks=[], control=[])
    await runtime.limit_egress(RUN, [], shop)
    await runtime.limit_egress(other, [], Egress(hosts=["bank.test"], networks=[], control=[]))
    assert _places(policies, RUN) == ["203.0.113.7/32"]
    assert _places(policies, other) == ["198.51.100.1/32"]
    assert policies.kept[kubernetes.policy_name(RUN)]["spec"]["podSelector"] == {
        "matchLabels": {"plimsoll.run": str(RUN)}
    }

    # Asked on every tick, and written only when there is something to write.
    await runtime.limit_egress(RUN, [], shop)
    assert policies.writes == 2
    # A load balancer that grew. The old address may still be in use.
    where["shop.test"] = {"203.0.113.8"}
    await runtime.limit_egress(RUN, [], shop)
    assert _places(policies, RUN) == ["203.0.113.7/32", "203.0.113.8/32"]

    await runtime.teardown([GeneratorHandle(0, pod_name(RUN, 0))])
    assert list(policies.kept) == [kubernetes.policy_name(other)]


async def test_two_workers_keep_what_either_let_through(monkeypatch: pytest.MonkeyPatch) -> None:
    """They look after a run in turn. Each knew only what it had seen, and wrote the whole
    policy: an address that the generators still used was closed again."""
    where = {"203.0.113.1"}
    monkeypatch.setattr(kubernetes, "look_up_all", lambda _: set(where))
    policies = FakePolicies()
    one, other = (
        KubernetesRuntime(
            namespace="g", api=FakeApi(), policies=policies, permitted=ANYWHERE_PUBLIC
        )
        for _ in range(2)
    )
    shop = Egress(hosts=["shop.test"], networks=["192.0.2.0/24", "203.0.113.1/32"], control=[])
    everything = ["203.0.113.1/32"]
    for last, worker in ((2, one), (2, other), (3, other), (4, one)):
        where.clear()
        where.add(f"203.0.113.{last}")
        await worker.limit_egress(RUN, [], shop)
        everything = sorted({*everything, f"203.0.113.{last}/32"})
        assert set(everything) <= set(_places(policies, RUN))
    writes = policies.writes
    await one.limit_egress(RUN, [], shop)
    assert policies.writes == writes


async def test_a_policy_that_another_worker_changes_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(kubernetes, "look_up_all", lambda _: {"203.0.113.2"})
    policies, read = FakePolicies(), FakePolicies.read_namespaced_network_policy
    runtime = KubernetesRuntime(
        namespace="g", api=FakeApi(), policies=policies, permitted=ANYWHERE_PUBLIC
    )
    shop = Egress(hosts=["shop.test"], networks=[], control=[])
    name = kubernetes.policy_name(RUN)
    policies.kept[name] = runtime._policy(RUN, [{"cidr": "203.0.113.1/32"}])

    async def and_then_it_changes(name: str, namespace: str) -> Any:
        found = await read(policies, name, namespace)
        if not policies.writes:
            policies.writes += 1
            policies.kept[name] = runtime._policy(RUN, [{"cidr": "203.0.113.9/32"}])
        return found

    monkeypatch.setattr(policies, "read_namespaced_network_policy", and_then_it_changes)
    await runtime.limit_egress(RUN, [], shop)
    assert {"203.0.113.2/32", "203.0.113.9/32"} <= set(_places(policies, RUN))


async def test_a_run_with_nowhere_to_go_is_not_started(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(kubernetes, "look_up_all", lambda hosts: {"10.96.0.9"})
    monkeypatch.setattr(kubernetes, "look_up", lambda host: {"10.96.0.9"})
    runtime = KubernetesRuntime(
        namespace="g", api=FakeApi(), policies=FakePolicies(), permitted=ANYWHERE_PUBLIC
    )
    with pytest.raises(LimitsNotApplied, match=r"shop.svc is at 10.96.0.9.*generators.egress"):
        await runtime.limit_egress(RUN, [], Egress(hosts=["shop.svc"], networks=[], control=[]))


@pytest.mark.parametrize("refused", ["create", "read", "replace"])
async def test_a_role_that_allows_too_little_is_said_at_once(
    monkeypatch: pytest.MonkeyPatch, refused: str
) -> None:
    policies = FakePolicies()

    async def no(*_: Any) -> None:
        raise ApiException(status=403)

    monkeypatch.setattr(policies, f"{refused}_namespaced_network_policy", no)
    policies.kept[kubernetes.policy_name(RUN)] = {}
    runtime = KubernetesRuntime(
        namespace="g", api=FakeApi(), policies=policies, permitted=ANYWHERE_PUBLIC
    )
    with pytest.raises(LimitsNotApplied, match="Upgrade the chart"):
        await runtime.limit_egress(
            RUN, [], Egress(hosts=[], networks=["203.0.113.7/32"], control=[])
        )
