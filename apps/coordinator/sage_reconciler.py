"""SAGE reconciler — restart recovery and time-based housekeeping.

Everything here is idempotent by construction: runs resume from persisted
state via the same ``advance()`` the live path uses (side effects are guarded
by ledger pointers), and approval expiry only ever moves PENDING → EXPIRED
through the domain state machine.  Called at API startup and available as an
admin sweep, mirroring ``fabric_runtime.process_missed_heartbeats``.
"""

from __future__ import annotations

import logging

from apps.coordinator import sage_scheduler, store
from forge_domain.entities import utcnow
from forge_sage import ApprovalRequest, ResearchRun, transition
from forge_sage.states import ApprovalStatus, ResearchRunState

log = logging.getLogger("forge.sage.reconciler")

_TERMINAL = {ResearchRunState.PROMOTE, ResearchRunState.BRANCH,
             ResearchRunState.REJECT, ResearchRunState.PAUSE,
             ResearchRunState.STOP}


def expire_stale_approvals() -> int:
    """Move past-deadline PENDING approvals to EXPIRED.  Returns count."""

    expired = 0
    now = utcnow().replace(tzinfo=None)
    for payload in store.pending_approvals():
        approval = ApprovalRequest.model_validate(payload)
        if approval.expires_at is not None and \
                approval.expires_at.replace(tzinfo=None) <= now:
            approval.status = transition(approval.status, ApprovalStatus.EXPIRED)
            approval.decided_at = utcnow()
            store.save_approval(approval)
            expired += 1
    return expired


def resume_incomplete_runs(program_id: str | None = None) -> list[dict]:
    """Re-drive every non-terminal run from its persisted state.

    Safe after a crash at any point: completed side effects are found through
    the ledger, waiting states simply report what they are waiting for, and no
    submission is ever duplicated.  Returns one status entry per run touched.
    """

    programs = ([{"id": program_id}] if program_id
                else store.list_programs(limit=500))
    touched: list[dict] = []
    for prog in programs:
        for payload in store.research_runs_for_program(prog["id"]):
            run = ResearchRun.model_validate(payload)
            if run.state in _TERMINAL:
                continue
            try:
                result = sage_scheduler.advance_until_blocked(run)
            except Exception as exc:  # reconciliation must not kill startup
                log.exception("resume failed for run %s", run.id)
                touched.append({"run_id": run.id, "error": str(exc)})
                continue
            touched.append({
                "run_id": run.id,
                "state": result["run"].state.value,
                "waiting_for": result["waiting_for"],
                "trace": result["trace"],
            })
    return touched


def reconcile() -> dict:
    """One full sweep: expire approvals, then resume incomplete runs."""

    return {"approvals_expired": expire_stale_approvals(),
            "runs": resume_incomplete_runs()}
