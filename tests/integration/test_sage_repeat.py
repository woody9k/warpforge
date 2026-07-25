"""Level-2 promotion: repeat-within-tolerance (`sage_repeat`).

The ladder has always been enforced; these tests cover the *only* mechanism
that can climb one rung of it, and the ways it must refuse to:

* a clean repeat promotes level 1 → 2 with two re-verified `reproduces` links;
* an out-of-tolerance repeat does **not** promote, and lands as durable
  counterevidence + a critique + a contested claim;
* a tampered repeat bundle fails checksum re-verification and cannot promote;
* a tampered *original* bundle likewise blocks promotion (level 2 accumulates
  level 1's requirement, so the original must still verify);
* replaying the repeat — same key or a different one — creates nothing new;
* level 3 remains unreachable, by the ladder rather than by convention.
"""

from __future__ import annotations

import json

import pytest

from tests.integration.test_sage_slice import (  # reuse the slice's fixtures
    ADMIN,
    _bootstrap_program,
    _designer_script,
    _seed_configuration,
    _start_and_step,
    env,  # noqa: F401  (pytest fixture)
)


def _run_slice_to_claim(client, tmp_path, monkeypatch) -> tuple[dict, dict]:
    """Drive the standard vertical slice to its level-1 claim.

    Returns ``(program, claim)``.
    """

    config_id = _seed_configuration()
    _designer_script(tmp_path, monkeypatch, config_id)
    prog = _bootstrap_program(client, config_id)
    state = _start_and_step(client, prog["id"])
    run_id = state["run"]["id"]
    hyp = client.get(f"/api/v1/sage/programs/{prog['id']}/hypotheses").json()[0]
    client.post(f"/api/v1/sage-admin/hypotheses/{hyp['id']}/review", json=ADMIN)
    client.post(f"/api/v1/sage/runs/{run_id}/step")
    approval = client.get("/api/v1/sage-admin/approvals").json()[0]
    client.post(f"/api/v1/sage-admin/approvals/{approval['id']}/decide", json=ADMIN)
    state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
    assert state["run"]["state"] == "promote", state
    claim = client.get(f"/api/v1/sage/programs/{prog['id']}/claims").json()[0]
    assert claim["level"] == 1
    return prog, claim


def _repeat(client, claim_id: str, key="repeat-1", body=None):
    return client.post(f"/api/v1/sage/claims/{claim_id}/repeat",
                       json=body if body is not None else {},
                       headers={"x-idempotency-key": key})


def _plan_id(program_id: str, claim_id: str) -> str:
    from apps.coordinator import sage_repeat
    pid = sage_repeat.plan_for_claim(program_id, claim_id)
    assert pid is not None
    return pid


# ------------------------------------------------------------------ happy path

def test_clean_repeat_promotes_claim_to_level_2(env, monkeypatch):  # noqa: F811
    client, tmp_path = env
    from apps.coordinator import store

    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    before = len(store.list_matter_configurations())

    r = _repeat(client, claim["id"])
    assert r.status_code == 200, r.text
    out = r.json()["repeat"]

    assert out["promoted"] is True
    assert out["agrees"] is True and out["mismatches"] == []
    assert out["level_before"] == 1 and out["level_after"] == 2
    assert out["requirement_key"] == "repeated_result_within_tolerance"
    # The tolerance is an explicit, recorded parameter — not a hidden constant.
    assert out["tolerance"] == {"relative": 1e-9, "absolute": 0.0}
    # Same deterministic seed as the original execution.
    plan = store.load_plan(_plan_id(prog["id"], claim["id"]))
    assert out["seed"] == int(plan["plan_hash"][:8], 16) % (2**31)
    # Real observables were compared, not an empty set.
    for step in ("baseline", "mutation"):
        assert out["comparisons"][step]["compared_observables"] > 0

    # Two fresh analyses, two fresh bundles, and NO new configuration: the
    # repeat re-runs the recorded computation, it does not invent lineage.
    assert set(out["repeat_analysis_ids"]) == {"baseline", "mutation"}
    assert set(out["repeat_analysis_ids"].values()).isdisjoint(
        set(out["original_analysis_ids"].values()))
    assert len(store.list_matter_configurations()) == before

    # The claim is level 2 with four verified links: the original pair plus a
    # `reproduces` link per repeat analysis.
    detail = client.get(f"/api/v1/sage/claims/{claim['id']}").json()
    assert detail["claim"]["level"] == 2
    rels = sorted(e["relationship"] for e in detail["evidence"])
    assert rels == ["baseline_for", "reproduces", "reproduces", "supports"]
    reproduces = [e for e in detail["evidence"] if e["relationship"] == "reproduces"]
    assert len(reproduces) == 2
    assert all(e["artifact_checksum"] for e in reproduces)
    assert sorted(e["source_id"] for e in reproduces) == \
        sorted(out["repeat_analysis_ids"].values())

    # The claim detail is honest about where it now stands.
    assert "repeated_result_within_tolerance" in detail["satisfied_requirements"]
    assert detail["next_level"] == 3
    assert detail["missing_for_next_level"] == ["passing_convergence_study"]
    assert detail["reproduction"]["agrees"] is True
    assert any("not independent reproduction" in lim
               for lim in detail["claim"]["limitations"])

    # Durable decision trail; no model was involved in the tolerance call.
    decisions = client.get(f"/api/v1/sage/programs/{prog['id']}/decisions").json()
    promote = [d for d in decisions if d["decision_type"] == "promote_claim"]
    assert len(promote) == 1
    assert promote[0]["policy_checks"]["kind"] == "repeat_within_tolerance"
    assert promote[0]["model_run_id"] is None
    assert sorted(promote[0]["evidence_ids"]) == sorted(out["evidence_link_ids"])
    model_runs = client.get(f"/api/v1/sage/programs/{prog['id']}/model-runs").json()
    assert len(model_runs) == 6  # unchanged: the five slice roles (skeptic twice)


# ------------------------------------------------------------- negative results

def test_out_of_tolerance_repeat_does_not_promote(env, monkeypatch):  # noqa: F811
    """Divergent observables must contest the claim, not quietly vanish."""
    client, tmp_path = env
    from apps.coordinator import store

    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    plan_id = _plan_id(prog["id"], claim["id"])

    # Rewrite the ORIGINAL baseline's recorded effect so the (deterministic)
    # repeat cannot possibly match it.
    original_baseline = store.idempotent_object_id(
        prog["id"], f"plan:{plan_id}:analysis:baseline")
    from forge_matter import MatterAnalysis
    analysis = MatterAnalysis.model_validate(
        store.load_matter_analysis(original_baseline))
    assert analysis.effects
    analysis.effects[0].value = (analysis.effects[0].value or 1.0) * 2.0
    store.save_matter_analysis(analysis)

    r = _repeat(client, claim["id"])
    assert r.status_code == 200, r.text
    out = r.json()["repeat"]

    assert out["promoted"] is False
    assert out["agrees"] is False
    assert out["failure"] is None          # it ran; it simply disagreed
    assert out["mismatches"]
    assert all(m.startswith("baseline:") for m in out["mismatches"])
    assert out["level_after"] == 1

    detail = client.get(f"/api/v1/sage/claims/{claim['id']}").json()
    assert detail["claim"]["level"] == 1
    assert detail["claim"]["status"] == "contested"
    assert "repeated_result_within_tolerance" in detail["missing_for_next_level"]
    # Counterevidence is durable and linked to the claim.
    counter = [e for e in detail["evidence"]
               if e["relationship"] == "fails_to_reproduce"]
    assert len(counter) == 2
    assert sorted(detail["claim"]["counterevidence_ids"]) == \
        sorted(e["id"] for e in counter)
    # …as is the critique.
    repro = [c for c in detail["critiques"] if c["critique_type"] == "reproducibility"]
    assert len(repro) == 1 and repro[0]["severity"] == "major"
    assert repro[0]["id"] == out["critique_id"]
    assert repro[0]["target_id"] == claim["id"]
    # …and the decision.
    decisions = client.get(f"/api/v1/sage/programs/{prog['id']}/decisions").json()
    rejects = [d for d in decisions
               if (d["policy_checks"] or {}).get("kind") == "repeat_within_tolerance"]
    assert len(rejects) == 1 and rejects[0]["decision_type"] == "reject"


def test_tampered_repeat_bundle_fails_evidence_verification(env, monkeypatch):  # noqa: F811
    """A repeat whose bundle does not re-checksum is not evidence of anything."""
    client, tmp_path = env
    from apps.coordinator import sage_repeat, store
    from apps.coordinator.matter_runner import analyze_and_bundle
    from forge_domain.entities import new_id
    from forge_matter import MatterConfiguration

    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    plan_id = _plan_id(prog["id"], claim["id"])
    plan = store.load_plan(plan_id)
    baseline_config = [s for s in plan["experiment_specs"]
                       if s["kind"] == "baseline"][0]["configuration_id"]

    # Stand in for a crashed-then-resumed repeat: the ledger key is reserved and
    # the analysis exists under it, so `run_repeat` will re-use rather than
    # re-submit — and then find the bundle corrupted.
    reserved = new_id()
    store.record_idempotent(
        prog["id"], f"plan:{plan_id}:analysis:repeat1:baseline",
        "matter_analysis", reserved)
    config = MatterConfiguration.model_validate(
        store.load_matter_configuration(baseline_config))
    analysis, bundle = analyze_and_bundle(
        config, max_gate=2, seed=0, analysis_id=reserved)
    store.save_matter_analysis(analysis)
    (bundle / "analysis.json").write_text(
        json.dumps({"tampered": True}))   # checksum no longer matches manifest

    r = _repeat(client, claim["id"])
    assert r.status_code == 200, r.text
    out = r.json()["repeat"]

    assert out["promoted"] is False
    assert "checksum mismatch" in out["failure"]
    assert out["evidence_link_ids"] == []   # unverifiable bundles are never linked
    detail = client.get(f"/api/v1/sage/claims/{claim['id']}").json()
    assert detail["claim"]["level"] == 1
    assert detail["claim"]["status"] == "contested"
    assert out["critique_id"] is not None
    assert not any(e["relationship"] == "reproduces" for e in detail["evidence"])
    assert sage_repeat.outcome_for_claim(prog["id"], claim["id"])["promoted"] is False


def test_tampered_original_bundle_blocks_promotion(env, monkeypatch):  # noqa: F811
    """Level 2 accumulates level 1: a clean repeat cannot rescue a bad original."""
    client, tmp_path = env
    from apps.coordinator import store

    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    plan_id = _plan_id(prog["id"], claim["id"])
    mutation_id = store.idempotent_object_id(
        prog["id"], f"plan:{plan_id}:analysis:mutation")
    bundle = tmp_path / "experiments" / f"matter-{mutation_id}"
    (bundle / "analysis.json").write_text(json.dumps({"tampered": True}))

    out = _repeat(client, claim["id"]).json()["repeat"]
    assert out["promoted"] is False
    assert "original evidence failed re-verification" in out["failure"]
    assert out["repeat_analysis_ids"] == {}   # nothing was even submitted
    assert client.get(
        f"/api/v1/sage/claims/{claim['id']}").json()["claim"]["level"] == 1


# ------------------------------------------------------------------ idempotency

def test_repeat_replay_creates_nothing_new(env, monkeypatch):  # noqa: F811
    client, tmp_path = env
    from apps.coordinator import store

    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    first = _repeat(client, claim["id"], key="repeat-1").json()["repeat"]
    assert first["promoted"] is True and first["replayed"] is False

    configs = [c["id"] for c in store.list_matter_configurations()]

    def snapshot():
        return {
            "analyses": sorted(a["id"] for c in configs
                               for a in store.matter_analyses_for(c)),
            "configs": sorted(c["id"] for c in store.list_matter_configurations()),
            "evidence": sorted(e["id"] for e in
                               store.evidence_for_claim(claim["id"])),
            "decisions": len(store.decisions_for_program(prog["id"])),
            "critiques": len(store.critiques_for_program(prog["id"])),
            "claim": store.load_claim(claim["id"]),
        }

    baseline = snapshot()

    # Same key replays…
    again = _repeat(client, claim["id"], key="repeat-1").json()["repeat"]
    assert again["replayed"] is True and again["promoted"] is True
    # …and so does a *different* key: the repeat is idempotent per plan, not
    # merely per request key, so a second caller cannot burn a second run.
    third = _repeat(client, claim["id"], key="repeat-2").json()["repeat"]
    assert third["replayed"] is True and third["promoted"] is True
    assert third["repeat_analysis_ids"] == first["repeat_analysis_ids"]

    assert snapshot() == baseline

    # A stale reconcile sweep changes nothing either.
    assert client.post("/api/v1/sage-admin/reconcile").status_code == 200
    assert snapshot() == baseline


def test_repeat_refuses_when_program_is_paused(env, monkeypatch):  # noqa: F811
    client, tmp_path = env
    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    client.post(f"/api/v1/sage-admin/programs/{prog['id']}/pause", json=ADMIN)
    r = _repeat(client, claim["id"])
    assert r.status_code == 409
    assert "does not permit execution" in r.json()["detail"]
    assert client.get(
        f"/api/v1/sage/claims/{claim['id']}").json()["claim"]["level"] == 1


def test_repeat_requires_idempotency_key(env, monkeypatch):  # noqa: F811
    client, tmp_path = env
    _, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    r = client.post(f"/api/v1/sage/claims/{claim['id']}/repeat", json={})
    assert r.status_code == 422


def test_repeat_refuses_a_claim_already_at_level_2(env, monkeypatch):  # noqa: F811
    """One repeat per plan; a second rung needs a different kind of evidence."""
    client, tmp_path = env
    from apps.coordinator import sage_repeat, store
    from forge_sage import Claim, ExperimentPlan, ResearchProgram

    prog, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    assert _repeat(client, claim["id"]).json()["repeat"]["promoted"] is True

    # Call the runtime directly with a *fresh* decision id — i.e. bypass the
    # replay short-circuit — to prove the level guard itself refuses.
    plan_id = _plan_id(prog["id"], claim["id"])
    program = ResearchProgram.model_validate(store.load_program(prog["id"]))
    promoted = Claim.model_validate(store.load_claim(claim["id"]))
    plan = ExperimentPlan.model_validate(store.load_plan(plan_id))
    from forge_domain.entities import new_id
    with pytest.raises(sage_repeat.RepeatNotPossible) as exc:
        sage_repeat.run_repeat(program, promoted, plan, decision_id=new_id(),
                               relative_tolerance=1e-9, absolute_tolerance=0.0)
    assert "level 2" in str(exc.value)


# --------------------------------------------------------- the ladder holds

def test_level_3_remains_unreachable(env, monkeypatch):  # noqa: F811
    """A reproduced claim still cannot climb to numerically_converged.

    Level 3 needs a convergence study and level 4 needs an independent backend
    and architecture (backlog B-2/F-9).  Nothing in the platform produces those
    requirement keys, so the ladder — not a convention — blocks the rung.
    """
    client, tmp_path = env
    from apps.coordinator import sage_repeat
    from forge_sage import (
        ClaimLevel,
        PromotionError,
        assert_can_promote,
        cumulative_requirements,
        missing_requirements,
    )

    # Everything the repeat path can ever satisfy.
    satisfied = set(cumulative_requirements(ClaimLevel.REPRODUCIBLE_OBSERVATION))
    assert sage_repeat.REQUIREMENT_KEY in satisfied
    assert missing_requirements(ClaimLevel.NUMERICALLY_CONVERGED, satisfied) == \
        ["passing_convergence_study"]

    with pytest.raises(PromotionError, match="passing_convergence_study"):
        assert_can_promote(ClaimLevel.REPRODUCIBLE_OBSERVATION,
                           ClaimLevel.NUMERICALLY_CONVERGED, satisfied,
                           autonomous=True)
    # …and no skipping straight past it.
    with pytest.raises(PromotionError, match="one rung at a time"):
        assert_can_promote(ClaimLevel.REPRODUCIBLE_OBSERVATION,
                           ClaimLevel.INDEPENDENTLY_REPRODUCED,
                           satisfied | {"passing_convergence_study"},
                           autonomous=True)

    # End to end: the promoted claim's API detail says exactly this.
    _, claim = _run_slice_to_claim(client, tmp_path, monkeypatch)
    assert _repeat(client, claim["id"]).json()["repeat"]["level_after"] == 2
    detail = client.get(f"/api/v1/sage/claims/{claim['id']}").json()
    assert detail["next_level"] == 3
    assert detail["missing_for_next_level"] == ["passing_convergence_study"]


def test_tolerance_comparison_never_coerces_non_finite():
    """NaN/±Inf are mismatches and are recorded verbatim, never nulled."""
    from apps.coordinator.matter_runner import (
        ComparisonError, compare_within_tolerance,
    )
    from forge_matter.entities import EnergyAccount, MatterAnalysis, ObservedEffect

    def analysis(value, **kw) -> MatterAnalysis:
        return MatterAnalysis(
            configuration_id="c" * 32, genome_hash="g", phenotype_hash="p",
            compiler_version="1", material_db_version="1",
            highest_gate_completed=2, status="completed",
            effects=[ObservedEffect(
                observation_region_id="center", effect="casimir_pressure",
                value=value, units="Pa", model="m", confidence=3)],
            **kw)

    nan = float("nan")
    report = compare_within_tolerance(analysis(nan), analysis(nan),
                                      relative_tolerance=1.0,
                                      absolute_tolerance=1e300)
    entry = report["observables"]["center/casimir_pressure"]
    assert entry["agrees"] is False and entry["reason"] == "non_finite"
    assert entry["original"] == "nan" and entry["repeat"] == "nan"
    assert report["agrees"] is False
    # Survives the Postgres-safe JSON transport that nulls raw NaN.
    from apps.coordinator.store import _finite_json
    assert _finite_json(report)["observables"][
        "center/casimir_pressure"]["original"] == "nan"

    # "not computable" reproduces only as "not computable".
    assert compare_within_tolerance(analysis(None), analysis(None),
                                    relative_tolerance=0.0,
                                    absolute_tolerance=0.0)["agrees"] is True
    mixed = compare_within_tolerance(analysis(None), analysis(1.0),
                                     relative_tolerance=1.0,
                                     absolute_tolerance=1e300)
    assert mixed["agrees"] is False
    assert mixed["observables"]["center/casimir_pressure"]["reason"] == \
        "presence_mismatch"

    # Structural divergence is a mismatch however close the numbers are.
    structural = compare_within_tolerance(
        analysis(1.0), analysis(1.0, energy_account=EnergyAccount()),
        relative_tolerance=0.0, absolute_tolerance=0.0)
    assert structural["agrees"] is False
    assert any(m.startswith("energy_account/") for m in structural["mismatches"])

    # A comparison with nothing to compare is an error, never a pass.
    empty = MatterAnalysis(
        configuration_id="c" * 32, genome_hash="g", phenotype_hash="p",
        compiler_version="1", material_db_version="1", status="completed")
    with pytest.raises(ComparisonError, match="no observables"):
        compare_within_tolerance(empty, empty, relative_tolerance=0.0,
                                 absolute_tolerance=0.0)
