"""The governed research loop, end to end, with no domain installed but a
synthetic one (backlog P-4).

Until now the only test that drove SAGE past ``validate`` lived in the
forge-experiments repository, because the loop's later states — challenge,
memory, promote — needed matter.  So this repository could rewrite those
states, stay green, and ship a loop that raised ``KeyError`` in every domain;
that is exactly what happened, twice, and both times a *plugin* repository
found it.

The widget plugin has no physics: a number per arm, a tiny provenance bundle,
and a comparison of numbers.  Everything else here is the platform's own —
the state machine, the human gates, reserve-first idempotency, evidence
re-verification and the claim ladder.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

ADMIN = {"decision": "approve", "decided_by": "director@example.org"}


@pytest.fixture()
def env(tmp_path, monkeypatch):
    import plugin_fixture

    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/loop.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setenv("FORGE_SAGE_PROVIDER", "mock")
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    plugin_fixture._ARTIFACTS.clear()
    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())

    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as client:
        yield client, tmp_path


def _script(tmp_path, monkeypatch, values=(1.0, 2.0, 4.0)) -> None:
    """Script the designer to plan three widget arms.

    Three, not two: the platform's own suite never exercised an N-arm plan,
    and the arm that broke in practice was the third.
    """
    baseline, *candidates = values
    script = {"designer": [{"output": {
        "rationale": "one baseline widget and two larger candidates",
        "steps": [{"kind": "baseline", "domain": "widget",
                   "payload": {"value": baseline}}]
                 + [{"kind": "candidate", "domain": "widget",
                     "payload": {"value": v}} for v in candidates],
        "baselines": ["baseline"],
        "comparison_strategy": "difference from the baseline value",
        "validations": ["every arm produced a bundle"],
        "estimated_cpu_core_hours": 0.001,
    }}]}
    path = tmp_path / "widget-script.json"
    path.write_text(json.dumps(script))
    monkeypatch.setenv("FORGE_SAGE_MOCK_SCRIPT", str(path))
    from apps.coordinator import sage_gateway
    sage_gateway.reset_provider_cache()


def _program(client) -> dict:
    r = client.post("/api/v1/sage/programs", json={
        "name": "widget-values", "autonomy_level": 1,
        "objective": "does a larger widget value change the comparison?",
        "budget_limits": {"model_tokens": 200000, "max_loop_iterations": 5},
    }, headers={"x-idempotency-key": "widget-prog"})
    assert r.status_code == 201, r.text
    prog = r.json()["program"]
    r = client.post(f"/api/v1/sage-admin/programs/{prog['id']}/activate",
                    json=ADMIN)
    assert r.status_code == 200, r.text
    return prog


def _run_to_promote(client, prog_id: str) -> tuple[str, dict]:
    """Drive the loop through both human gates to a terminal state."""
    r = client.post(f"/api/v1/sage/programs/{prog_id}/runs",
                    headers={"x-idempotency-key": "run-1"})
    assert r.status_code == 201, r.text
    run_id = r.json()["run"]["id"]

    state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
    assert state["waiting_for"] == "hypothesis_approval", state
    hyps = client.get(f"/api/v1/sage/programs/{prog_id}/hypotheses").json()
    client.post(f"/api/v1/sage-admin/hypotheses/{hyps[0]['id']}/review",
                json=ADMIN)

    state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
    assert state["waiting_for"] == "human_approval", state
    approvals = client.get("/api/v1/sage-admin/approvals").json()
    client.post(f"/api/v1/sage-admin/approvals/{approvals[0]['id']}/decide",
                json=ADMIN)

    state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
    return run_id, state


def test_the_loop_runs_a_domain_it_knows_nothing_about(env, monkeypatch):
    client, tmp_path = env
    _script(tmp_path, monkeypatch)
    prog = _program(client)
    run_id, state = _run_to_promote(client, prog["id"])

    assert state["run"]["state"] == "promote", state
    # every state after execute — the ones no test in this repository reached
    for expected in ("execute", "wait_for_results", "validate", "interpret",
                     "challenge_result", "update_memory"):
        assert expected in state["trace"], (expected, state["trace"])


def test_a_claim_rests_on_one_re_verified_link_per_arm(env, monkeypatch):
    client, tmp_path = env
    _script(tmp_path, monkeypatch)
    prog = _program(client)
    _run_to_promote(client, prog["id"])

    claims = client.get(f"/api/v1/sage/programs/{prog['id']}/claims").json()
    assert len(claims) == 1
    detail = client.get(f"/api/v1/sage/claims/{claims[0]['id']}").json()
    assert detail["claim"]["level"] == 1
    evidence = detail["evidence"]
    assert len(evidence) == 3                     # baseline + two candidates
    rels = sorted(e["relationship"] for e in evidence)
    assert rels == ["baseline_for", "supports", "supports"]
    # the link fields are the domain's, re-derived here — not invented
    assert all(e["source_type"] == "widget_artifact" for e in evidence)
    assert all(e["artifact_checksum"] for e in evidence)
    assert all(e["artifact_path"].endswith("/manifest.json") for e in evidence)


def test_the_repeat_path_promotes_to_level_2_arm_for_arm(env, monkeypatch):
    """Level 2 is "it reproduced", decided arithmetically in the coordinator.

    One repeat artifact and one link per *arm the plan actually has* — the
    repeat path used to iterate a hardcoded (baseline, mutation) pair, which
    silently dropped the third arm's evidence.
    """
    client, tmp_path = env
    _script(tmp_path, monkeypatch)
    prog = _program(client)
    _run_to_promote(client, prog["id"])

    claim_id = client.get(
        f"/api/v1/sage/programs/{prog['id']}/claims").json()[0]["id"]
    r = client.post(f"/api/v1/sage/claims/{claim_id}/repeat",
                    headers={"x-idempotency-key": "repeat-1"})
    assert r.status_code == 200, r.text
    outcome = r.json()["repeat"]
    assert outcome["promoted"] is True, r.text
    assert outcome["level_after"] == 2
    assert len(outcome["evidence_link_ids"]) == 3      # one per arm

    detail = client.get(f"/api/v1/sage/claims/{claim_id}").json()
    assert detail["claim"]["level"] == 2
    assert sum(1 for e in detail["evidence"]
               if e["relationship"] == "reproduces") == 3


def test_stored_links_re_verify_and_tampering_breaks_them(env, monkeypatch):
    """Re-verification proves ownership in reverse and re-derives the
    checksum, with no knowledge of the domain: editing an artifact after the
    claim was made must invalidate its link."""
    client, tmp_path = env
    _script(tmp_path, monkeypatch)
    prog = _program(client)
    _run_to_promote(client, prog["id"])

    from apps.coordinator import sage_evidence, store
    from forge_sage import EvidenceLink, ResearchProgram

    program = ResearchProgram.model_validate(store.load_program(prog["id"]))
    claims = client.get(f"/api/v1/sage/programs/{prog['id']}/claims").json()
    links = [EvidenceLink.model_validate(p)
             for p in store.evidence_for_claim(claims[0]["id"])]
    for link in links:
        sage_evidence.verify_evidence_link(program, link)   # all stand

    victim = links[0]
    bundle = tmp_path / "experiments" / f"widget-{victim.source_id}"
    (bundle / "value.json").write_text(json.dumps({"value": 999.0}))
    with pytest.raises(sage_evidence.EvidenceError):
        sage_evidence.verify_evidence_link(program, victim)


def test_a_link_whose_domain_is_not_installed_cannot_be_re_verified(env):
    """An honest failure: a claim from an uninstalled domain is unverifiable,
    and says so, rather than passing because nothing checked it."""
    from apps.coordinator import sage_evidence
    from forge_sage import EvidenceLink, EvidenceRelationship, ResearchProgram

    client, _tmp = env
    prog = _program(client)
    from apps.coordinator import store
    program = ResearchProgram.model_validate(store.load_program(prog["id"]))
    link = EvidenceLink(program_id=program.id, claim_id="c" * 32,
                        source_type="gadget_artifact", source_id="a" * 32,
                        artifact_path="gadget-a/manifest.json",
                        artifact_checksum="0" * 64,
                        relationship=EvidenceRelationship.SUPPORTS)
    with pytest.raises(sage_evidence.EvidenceError, match="not installed"):
        sage_evidence.verify_evidence_link(program, link)
