"""Every check runs, and every result is reported.

Validation that refuses to tell you the second problem until you fix the first
is what v0.1's definition of done rules out. A check whose input is missing
reports SKIPPED rather than vanishing from the list, so every code is always
there and a caller can render the same shape every time.

The Git work happens between transactions: the caller gathers the inputs in one,
closes it, and hands them here.
"""

from __future__ import annotations

import asyncio
import math
import uuid
from dataclasses import dataclass, field

from sqlalchemy.ext.asyncio import AsyncSession

from plimsoll_api.errors import PlimsollError
from plimsoll_api.git.client import GitAccess, GitError, fetch_plan, resolve_ref
from plimsoll_api.plans.jmx import PlanParseError, PlanSummary, parse_plan_file
from plimsoll_api.repositories import pools as pools_repo
from plimsoll_api.services import (
    credentials,
    data_files,
    limits,
    performance_tests,
    pools,
    script_repos,
    target_policy,
)
from plimsoll_contracts import arrivals
from plimsoll_contracts.arrivals import ArrivalStage
from plimsoll_contracts.data import SharedOut
from plimsoll_contracts.errors import ErrorCode
from plimsoll_contracts.lint import Advice
from plimsoll_contracts.performance_tests import WorkloadSpec
from plimsoll_contracts.targets import judge, refused_elements
from plimsoll_contracts.validation import Check, CheckStatus, PreflightReport


@dataclass(frozen=True)
class PlanInput:
    script_repo_id: uuid.UUID
    repo_name: str
    access: GitAccess
    plan_path: str
    ref: str
    virtual_users: int


@dataclass(frozen=True)
class PreflightInput:
    requested_users: int
    plans: list[PlanInput] = field(default_factory=list)
    # What the organisation and the project both permit.
    allowlist: list[str] = field(default_factory=list)
    # Whether that is less than the organisation does, so that a refusal can say so.
    project_targets: bool = False
    # What this run would exceed, in words.
    over_limits: list[str] = field(default_factory=list)
    allowed_elements: list[str] = field(default_factory=list)
    # Variable name -> stored value, for every variable that the test's project
    # may read. Values are used to resolve a target host and nothing else.
    variables: dict[str, str] = field(default_factory=dict)
    # None means the pool is gone or no longer active, which is a capacity
    # failure rather than a reason to refuse the whole report.
    free_capacity: int | None = None
    # How many the pool would spread these users over.
    generators: int = 1
    arrivals: list[ArrivalStage] = field(default_factory=list)
    # One user, once: the plan's own thread group is not used.
    check: bool = False


async def gather(
    session: AsyncSession, test_id: uuid.UUID, ref: str | None = None, *, check: bool = False
) -> PreflightInput:
    """Everything the checks need, read in one transaction and nothing more.

    The Git work runs after this returns, outside the transaction: a clone held
    open against a stranger's host would hold a connection with it.
    """
    document = await performance_tests.require_live(session, test_id)
    configuration = WorkloadSpec.model_validate(document.row.configuration)
    if ref is not None and not configuration.allow_run_ref:
        raise PlimsollError(
            ErrorCode.TEST_NOT_RUNNABLE,
            "This test does not let a run choose its commit. Somebody who may edit the test "
            "can allow it, on the test's page.",
        )
    if check:
        configuration = configuration.for_a_check()

    plans = []
    for plan in document.plans:
        row = await script_repos.require(session, plan.script_repo_id)
        if row.project_id != document.row.project_id:
            # Made before that was refused.
            raise PlimsollError(
                ErrorCode.TEST_NOT_RUNNABLE,
                "The plan of this test is in a repository of another project. Connect that "
                "repository to this project as well, and choose it on the test's page.",
            )
        plans.append(
            PlanInput(
                script_repo_id=plan.script_repo_id,
                repo_name=row.name,
                access=await script_repos.access_for(session, row),
                plan_path=row.plan_path,
                ref=ref or plan.pinned_ref or row.default_ref,
                virtual_users=1 if check else plan.virtual_users,
            )
        )

    policy = await target_policy.current_policy(session)
    project_id = document.row.project_id
    allowlist = await limits.targets_for(session, project_id)
    try:
        free_capacity: int | None = await pools.capacity_for(
            session, configuration.generator_pool_id
        )
    except PlimsollError:
        # An archived or deleted pool is a capacity failure to report, not a
        # reason to refuse the caller an answer about everything else.
        free_capacity = None
    pool = await pools_repo.get(session, configuration.generator_pool_id)
    each = pool.max_vus_per_generator if pool is not None else configuration.virtual_users

    return PreflightInput(
        requested_users=configuration.virtual_users,
        plans=plans,
        allowlist=allowlist,
        project_targets=policy is not None and set(allowlist) != set(policy.allowlist),
        over_limits=await limits.problems(
            session,
            project_id,
            users=configuration.virtual_users,
            seconds=configuration.duration_seconds,
        ),
        allowed_elements=list(policy.allowed_elements) if policy is not None else [],
        variables=await credentials.variables(session, project_id),
        free_capacity=free_capacity,
        generators=math.ceil(configuration.virtual_users / max(each, 1)),
        arrivals=configuration.arrivals or [],
        check=check,
    )


def _passed(code: str, detail: str) -> Check:
    return Check(code=code, status=CheckStatus.PASS, detail=detail)


def _failed(code: str, detail: str) -> Check:
    return Check(code=code, status=CheckStatus.FAIL, detail=detail)


def _skipped(code: str, detail: str) -> Check:
    return Check(code=code, status=CheckStatus.SKIPPED, detail=detail)


def _structure_check(inputs: PreflightInput) -> Check:
    declared = sum(plan.virtual_users for plan in inputs.plans)
    if not inputs.plans:
        return _failed("TEST_STRUCTURE", "The test has no plan to execute.")
    if len(inputs.plans) > 1:
        # Refused rather than half-honoured: a generator runs one plan, so the
        # others would be accepted here and never executed.
        return _failed(
            "TEST_STRUCTURE",
            f"The test has {len(inputs.plans)} plans; a test runs one plan. Create one test "
            "for each.",
        )
    if declared != inputs.requested_users:
        return _failed(
            "TEST_STRUCTURE",
            f"The plans allocate {declared} virtual users; the workload asks for "
            f"{inputs.requested_users}.",
        )
    return _passed("TEST_STRUCTURE", f"{len(inputs.plans)} plan(s), {declared} virtual users.")


def _variables_check(
    summaries: list[PlanSummary], inputs: PreflightInput, *, blocked: bool
) -> Check:
    """Existence only.

    The value resolves at run start and is injected in memory, so knowing a
    variable has one is the whole of what can be checked here.
    """
    referenced = sorted({name for summary in summaries for name in summary.variables})
    missing = [name for name in referenced if name not in inputs.variables]
    if missing:
        return _failed(
            "VARIABLES_PRESENT",
            "The plan references variables with no stored value: " + ", ".join(missing),
        )
    if blocked or not summaries:
        return _skipped("VARIABLES_PRESENT", "Not attempted: not every plan was read.")
    return _passed(
        "VARIABLES_PRESENT",
        f"{len(referenced)} variable(s) resolved." if referenced else "No variables referenced.",
    )


def _targets_check(summaries: list[PlanSummary], inputs: PreflightInput, *, blocked: bool) -> Check:
    if not summaries:
        return _skipped("TARGET_ALLOWED", "Not attempted: no plan was read.")

    judgements = [judge(summary, inputs.variables, inputs.allowlist) for summary in summaries]
    rejected = sorted({host for item in judgements for host in item.rejected})
    unresolved = sorted({host for item in judgements for host in item.unresolved})
    # An absent policy is an empty allowlist, which permits nothing: the check
    # rejects, and there is no permit-all state.
    reasons = []
    if rejected:
        reasons.append(
            (
                "outside the targets this project may use: "
                if inputs.project_targets
                else "outside the target policy allowlist: "
            )
            + ", ".join(rejected)
        )
    if unresolved:
        reasons.append("unresolved: " + ", ".join(unresolved))
    if reasons:
        return _failed("TARGET_ALLOWED", "; ".join(reasons))
    if not all(item.ok for item in judgements):
        return _failed("TARGET_ALLOWED", "The plan names no target to check.")
    if blocked:
        return _skipped("TARGET_ALLOWED", "Incomplete: not every plan was read.")
    allowed = sorted({host for item in judgements for host in item.allowed})
    return _passed("TARGET_ALLOWED", "Permitted by the target policy: " + ", ".join(allowed))


def _elements_check(
    summaries: list[PlanSummary], inputs: PreflightInput, *, blocked: bool
) -> Check:
    refused = sorted(
        {said for item in summaries for said in refused_elements(item, inputs.allowed_elements)}
    )
    if refused:
        return _failed(
            "PLAN_ELEMENTS",
            "; ".join(refused) + ". An administrator can permit one by name, under Targets "
            "and secrets.",
        )
    if blocked or not summaries:
        return _skipped("PLAN_ELEMENTS", "Not attempted: not every plan was read.")
    return _passed("PLAN_ELEMENTS", "Made only of elements that are known or permitted.")


def _workload_check(
    summaries: list[PlanSummary], inputs: PreflightInput, *, blocked: bool
) -> Check:
    if inputs.check and summaries and not blocked:
        return _passed("WORKLOAD_WIRED", "One user goes through the plan once.")
    problems = [problem for summary in summaries for problem in summary.workload_problems]
    if not problems:
        # Each would do something, and not what was asked.
        if inputs.arrivals and not all(summary.takes_schedule for summary in summaries):
            problems.append(
                "The test asks for a rate of new users, and the plan runs a fixed number of "
                "them. Use an Open Model Thread Group whose schedule is ${__P(schedule)}."
            )
        elif not inputs.arrivals and any(summary.takes_schedule for summary in summaries):
            problems.append(
                "The plan starts new users at a rate, and the test does not say which. Give "
                "the test a rate."
            )
    if problems:
        return _failed("WORKLOAD_WIRED", " ".join(problems))
    if blocked or not summaries:
        return _skipped("WORKLOAD_WIRED", "Not attempted: no plan was read.")
    if inputs.arrivals:
        most = arrivals.peak(inputs.arrivals)
        return _passed(
            "WORKLOAD_WIRED",
            f"New users arrive at {arrivals.described(inputs.arrivals)}. With at most "
            f"{inputs.requested_users:,} at once, the run is stopped if one takes longer than "
            f"about {inputs.requested_users / most:.3g} seconds at the highest rate.",
        )
    return _passed("WORKLOAD_WIRED", "The plan takes its virtual users from the workload.")


def _data_check(found: list[data_files.DataRead], *, blocked: bool) -> Check:
    if problems := [problem for item in found for problem in item.problems]:
        return _failed("DATA_FILES", " ".join(problems))
    if blocked or not found:
        return _skipped("DATA_FILES", "Not attempted: no plan was read.")
    said = [line for item in found for line in item.said]
    return _passed("DATA_FILES", " ".join(said) or "Nothing to share out.")


def _capacity_check(inputs: PreflightInput) -> Check:
    if inputs.free_capacity is None:
        return _failed("CAPACITY", "The test's generator pool no longer exists or is not active.")
    if inputs.requested_users <= inputs.free_capacity:
        return _passed("CAPACITY", f"{inputs.requested_users} of {inputs.free_capacity} available.")
    return _failed(
        "CAPACITY",
        f"The test asks for {inputs.requested_users} virtual users; the pool has "
        f"{inputs.free_capacity} available.",
    )


def _limits_check(inputs: PreflightInput) -> Check:
    if inputs.over_limits:
        return _failed("LIMITS", " ".join(inputs.over_limits))
    return _passed("LIMITS", "Within what the project and the organisation may run.")


@dataclass(frozen=True)
class Assessment:
    """The report, and the commits behind it.

    A run's snapshot is built from `resolved`, so the commit that was checked
    and the commit that will execute are the same object rather than two
    lookups that agree today.
    """

    report: PreflightReport
    # Index into PreflightInput.plans -> resolved commit SHA. Indexed rather
    # than named: two repositories in one organisation may share a name.
    resolved: dict[int, str]
    # The stored variables each plan reads. A generator is sent these and no
    # others: it runs a stranger's plan, and the rest are none of its business.
    variables: dict[int, list[str]] = field(default_factory=dict)
    # The hosts the plans name, as they were when that was permitted.
    targets: list[str] = field(default_factory=list)
    # What each plan could do better, kept with the run whose numbers it explains.
    advice: dict[int, list[Advice]] = field(default_factory=dict)
    # The data files that are shared out, for each plan.
    shared_out: dict[int, list[SharedOut]] = field(default_factory=dict)
    # Whether some of its transactions are reported in place of their requests.
    parents: dict[int, bool] = field(default_factory=dict)


async def assess(inputs: PreflightInput) -> Assessment:
    checks: list[Check] = [_structure_check(inputs)]

    # Every ref resolves. Failures accumulate; the loop does not stop. Keyed by
    # position: two plans may name one repository at different refs, and what
    # is checked must be what will run.
    resolved: dict[int, str] = {}
    unresolved: list[str] = []
    for index, plan in enumerate(inputs.plans):
        try:
            resolved[index] = (await resolve_ref(plan.access, plan.ref)).sha
        except GitError as exc:
            unresolved.append(f"{plan.repo_name} at {plan.ref}: {exc}")
    checks.append(
        _failed("SCRIPT_REF", "; ".join(unresolved))
        if unresolved
        else _passed(
            "SCRIPT_REF",
            ", ".join(f"{inputs.plans[i].repo_name}@{sha[:8]}" for i, sha in resolved.items())
            or "No ref to resolve.",
        )
    )

    # The plan-derived checks share one fetch each.
    read: dict[int, PlanSummary] = {}
    parse_failures: list[str] = []
    data: dict[int, data_files.DataRead] = {}
    for index, sha in resolved.items():
        plan = inputs.plans[index]
        try:
            async with fetch_plan(plan.access, sha, plan.plan_path) as root:
                # Off the event loop: a large plan takes long enough to parse
                # that every other request would notice.
                read[index] = await asyncio.to_thread(parse_plan_file, root / plan.plan_path, root)
                data[index] = await asyncio.to_thread(
                    data_files.read,
                    root,
                    plan.plan_path,
                    read[index],
                    users=plan.virtual_users,
                    generators=inputs.generators,
                )
        except FileNotFoundError:
            parse_failures.append(f"{plan.repo_name}: no plan at {plan.plan_path}")
        except (GitError, OSError, PlanParseError) as exc:
            parse_failures.append(f"{plan.repo_name}: {exc}")
    summaries = list(read.values())

    if parse_failures:
        checks.append(_failed("PLAN_PARSES", "; ".join(parse_failures)))
    elif unresolved:
        checks.append(_skipped("PLAN_PARSES", "Incomplete: a ref did not resolve."))
    else:
        checks.append(_passed("PLAN_PARSES", f"{len(summaries)} plan(s) parsed."))

    blocked = bool(unresolved or parse_failures)
    checks.append(_workload_check(summaries, inputs, blocked=blocked))
    checks.append(_data_check(list(data.values()), blocked=blocked))
    checks.append(_variables_check(summaries, inputs, blocked=blocked))
    checks.append(_targets_check(summaries, inputs, blocked=blocked))
    checks.append(_elements_check(summaries, inputs, blocked=blocked))
    checks.append(_limits_check(inputs))
    checks.append(_capacity_check(inputs))

    report = PreflightReport(
        ok=all(check.status is CheckStatus.PASS for check in checks),
        checks=checks,
        advice=[item for summary in summaries for item in summary.advice],
    )
    return Assessment(
        report=report,
        resolved=resolved,
        variables={index: summary.variables for index, summary in read.items()},
        advice={index: summary.advice for index, summary in read.items()},
        shared_out={index: item.shared_out for index, item in data.items()},
        parents={index: bool(summary.parent_transactions) for index, summary in read.items()},
        targets=sorted(
            {
                host
                for summary in summaries
                for host in judge(summary, inputs.variables, inputs.allowlist).allowed
            }
        ),
    )


async def run(inputs: PreflightInput) -> PreflightReport:
    """The report alone, for callers that only need the answer."""
    return (await assess(inputs)).report
