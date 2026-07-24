"""Persistence tests for the SAGE store layer (PR 2).

Exercises save/load round-trips, list/query helpers, append-only enforcement
for evidence entities, and the idempotency-key ledger.  Uses a temp SQLite DB
via the store's lazy ``create_all`` (no migration step needed for tests, same
as the fabric suite); the Alembic migration is round-tripped separately.
"""

from __future__ import annotations

import sys

import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/sage-store.db")
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import store as store_mod
    return store_mod


def _program(**kw):
    from forge_sage import ResearchProgram
    return ResearchProgram(name=kw.pop("name", "prog"), objective="explore", **kw)


def test_program_round_trip_and_list(store):
    from forge_sage import ProgramStatus
    prog = _program(name="warp-search")
    store.save_program(prog)
    loaded = store.load_program(prog.id)
    assert loaded is not None
    assert loaded["name"] == "warp-search"
    assert loaded["status"] == ProgramStatus.DRAFT.value
    assert any(p["id"] == prog.id for p in store.list_programs())


def test_program_merge_updates_status_in_place(store):
    from forge_sage import ProgramStatus
    prog = _program()
    store.save_program(prog)
    prog.status = ProgramStatus.AWAITING_APPROVAL
    store.save_program(prog)
    assert store.load_program(prog.id)["status"] == "awaiting_approval"
    # merge, not insert — still exactly one row.
    assert len([p for p in store.list_programs() if p["id"] == prog.id]) == 1


def test_hypothesis_and_plan_queries(store):
    from forge_sage import ExperimentPlan, Hypothesis
    prog = _program()
    store.save_program(prog)
    hyp = Hypothesis(program_id=prog.id, statement="mutation lowers exotic energy")
    store.save_hypothesis(hyp)
    plan = ExperimentPlan(program_id=prog.id, hypothesis_id=hyp.id,
                          experiment_specs=[{"kind": "baseline"}])
    store.save_plan(plan)
    assert store.hypotheses_for_program(prog.id)[0]["id"] == hyp.id
    got = store.plans_for_program(prog.id)[0]
    assert got["plan_hash"] == plan.plan_hash


def test_model_run_progresses_then_becomes_immutable(store):
    from forge_sage import ModelRun, Role
    from forge_sage.states import ModelRunStatus
    prog = _program()
    store.save_program(prog)
    # Created PENDING, then advanced to a terminal status in place.
    mr = ModelRun(program_id=prog.id, role=Role.PLANNER, provider="mock",
                  model="mock-1", model_version="v0")
    store.save_model_run(mr)
    mr.status = ModelRunStatus.SUCCEEDED
    mr.structured_output = {"statement": "hypothesis text"}
    store.save_model_run(mr)
    assert store.model_runs_for_program(prog.id)[0]["status"] == "succeeded"
    # Re-saving the identical terminal record is an idempotent no-op...
    store.save_model_run(mr)
    # ...but mutating a terminal record fails loud.
    mr.structured_output = {"statement": "tampered"}
    with pytest.raises(store.TerminalRecordError):
        store.save_model_run(mr)


def test_terminal_program_cannot_be_mutated(store):
    from forge_sage import ProgramStatus
    prog = _program()
    store.save_program(prog)
    prog.status = ProgramStatus.CANCELLED  # terminal
    store.save_program(prog)
    prog.description = "changed after cancel"
    with pytest.raises(store.TerminalRecordError):
        store.save_program(prog)


def test_critique_progresses_and_is_never_deleted(store):
    from forge_sage import Critique
    from forge_sage.states import CritiqueStatus
    prog = _program()
    store.save_program(prog)
    crit = Critique(program_id=prog.id, target_type="plan", target_id="plan1",
                    critique_type="resolution", statement="grid too coarse",
                    severity="major")
    store.save_critique(crit)
    crit.status = CritiqueStatus.ADDRESSED
    store.save_critique(crit)
    crit.status = CritiqueStatus.DISMISSED  # human override — terminal
    store.save_critique(crit)
    # The critique still exists (never deleted) and is now immutable.
    got = store.critiques_for_target("plan1")
    assert len(got) == 1 and got[0]["status"] == "dismissed"
    crit.statement = "rewritten"
    with pytest.raises(store.TerminalRecordError):
        store.save_critique(crit)


def test_decision_and_evidence_append_only_queries(store):
    from forge_sage import (
        Claim, DecisionRecord, DecisionType, EvidenceLink, EvidenceRelationship,
    )
    prog = _program()
    store.save_program(prog)
    dec = DecisionRecord(program_id=prog.id, decision_type=DecisionType.EXECUTE,
                         summary="submit two analyses")
    store.save_decision(dec)
    assert store.decisions_for_program(prog.id)[0]["hash"] == dec.hash

    claim = Claim(program_id=prog.id, statement="NEC violated in bubble wall")
    store.save_claim(claim)
    link = EvidenceLink(program_id=prog.id, claim_id=claim.id,
                        source_type="validation", source_id="v1",
                        relationship=EvidenceRelationship.SUPPORTS)
    store.save_evidence_link(link)
    ev = store.evidence_for_claim(claim.id)
    assert ev[0]["relationship"] == "supports"


def test_approval_and_critique_queries(store):
    from forge_sage import ApprovalRequest, Critique
    prog = _program()
    store.save_program(prog)
    appr = ApprovalRequest(program_id=prog.id, action="execute_plan",
                           target_type="plan", target_id="plan1",
                           target_hash="abc123")
    store.save_approval(appr)
    assert store.pending_approvals(prog.id)[0]["id"] == appr.id

    crit = Critique(program_id=prog.id, target_type="plan", target_id="plan1",
                    critique_type="resolution", statement="grid too coarse",
                    severity="veto")
    store.save_critique(crit)
    assert store.critiques_for_target("plan1")[0]["severity"] == "veto"


def test_idempotency_ledger_returns_original(store):
    prog = _program()
    store.save_program(prog)
    first = store.record_idempotent(prog.id, "key-1", "hypothesis", "obj-A")
    # A duplicate write with the same key resolves to the original object id.
    second = store.record_idempotent(prog.id, "key-1", "hypothesis", "obj-B")
    assert first == "obj-A"
    assert second == "obj-A"
    assert store.idempotent_object_id(prog.id, "key-1") == "obj-A"
    assert store.idempotent_object_id(prog.id, "absent") is None


def test_idempotency_scoped_per_program(store):
    p1, p2 = _program(name="p1"), _program(name="p2")
    store.save_program(p1)
    store.save_program(p2)
    store.record_idempotent(p1.id, "k", "plan", "A")
    # Same key under a different program is independent.
    assert store.record_idempotent(p2.id, "k", "plan", "B") == "B"
