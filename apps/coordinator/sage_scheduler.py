"""SAGE run scheduler — starts iterations and drives them until blocked.

Loop iterations are a hard-capped resource: starting a run charges one
iteration against both the program budget and the policy cap, and a program
that hits either cap transitions to ``budget_exhausted`` instead of silently
continuing (acceptance plan §2: "Maximum loop iterations stop runs").
"""

from __future__ import annotations

from apps.coordinator import sage_runtime, store
from forge_domain.entities import utcnow
from forge_sage import (
    BudgetExceeded,
    ResearchProgram,
    ResearchRun,
    charge,
    transition,
)
from forge_sage.states import ProgramStatus, ResearchRunState


class RunNotStartable(RuntimeError):
    pass


def start_research_run(program_id: str) -> ResearchRun:
    """Create the next loop iteration for an active program.

    Idempotent per iteration: the run is registered in the ledger under its
    iteration number, so a duplicate start request returns the existing run.
    """

    payload = store.load_program(program_id)
    if payload is None:
        raise RunNotStartable(f"unknown program {program_id!r}")
    program = ResearchProgram.model_validate(payload)
    if program.status != ProgramStatus.ACTIVE:
        raise RunNotStartable(
            f"program status {program.status.value!r} does not permit runs "
            f"(activate it via the admin surface first)")

    iteration = len(store.research_runs_for_program(program_id)) + 1
    key = f"program:{program_id}:iteration:{iteration}"
    existing = store.idempotent_object_id(program_id, key)
    if existing is not None:
        run_payload = store.load_research_run(existing)
        if run_payload is not None:
            return ResearchRun.model_validate(run_payload)

    # The loop cap is a hard ceiling enforced before any work happens.
    if program.budget.usage.loop_iterations >= program.policy.max_loop_iterations:
        program.status = transition(program.status, ProgramStatus.BUDGET_EXHAUSTED)
        program.updated_at = utcnow()
        store.save_program(program)
        raise RunNotStartable(
            f"loop-iteration cap ({program.policy.max_loop_iterations}) reached; "
            f"program moved to budget_exhausted")
    try:
        new_budget = charge(program.budget, loop_iterations=1)
    except BudgetExceeded as exc:
        program.status = transition(program.status, ProgramStatus.BUDGET_EXHAUSTED)
        program.updated_at = utcnow()
        store.save_program(program)
        raise RunNotStartable(f"budget exhausted: {exc}") from exc
    program = program.model_copy(update={"budget": new_budget,
                                         "updated_at": utcnow()})
    store.save_program(program)

    run = ResearchRun(program_id=program_id, iteration=iteration,
                      policy_version=program.policy.version,
                      budget_snapshot=program.budget.model_dump(mode="json"))
    store.save_research_run(run)
    store.record_idempotent(program_id, key, "research_run", run.id)
    return run


def advance_until_blocked(run: ResearchRun, max_steps: int = 32) -> dict:
    """Drive one run forward until it blocks, terminates, or hits max_steps.

    ``max_steps`` is a defensive bound only — the loop state machine is
    acyclic apart from explicit critique-driven redesign, so a normal
    iteration finishes well under it.  Returns the trace of visited states.
    """

    trace = [run.state.value]
    waiting_for = None
    for _ in range(max_steps):
        result = sage_runtime.advance(run)
        run = result["run"]
        if not result["advanced"]:
            waiting_for = result["waiting_for"]
            break
        trace.append(run.state.value)
        if run.state == ResearchRunState.PAUSE or run.state in (
                ResearchRunState.PROMOTE, ResearchRunState.BRANCH,
                ResearchRunState.REJECT, ResearchRunState.STOP):
            break
    return {"run": run, "trace": trace, "waiting_for": waiting_for}
