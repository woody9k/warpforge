"""SAGE vertical-slice demo (§21 of the architecture spec).

Runs the complete governed research loop in-process on the deterministic mock
model: seed program → planner hypothesis → director approves → designer plan
(baseline + allowlisted mutation) → skeptic critique → director approves the
plan hash → two real Casimir funnel analyses → coordinator re-verifies both
bundles → analyst → skeptic challenge → evidence-linked level-1 claim →
archivist summary → repeat within tolerance promotes the claim to level 2 →
replay proves nothing duplicates.

Self-contained: uses a temporary database and experiment store; touches no
existing data. Requires only the base + service dependencies (no API keys).

    FORGE_EAGER=1 .venv/bin/python scripts/run_sage_demo.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

_tmp = tempfile.mkdtemp(prefix="sage-demo-")
os.environ.setdefault("FORGE_EAGER", "1")
os.environ["DATABASE_URL"] = f"sqlite:///{_tmp}/sage-demo.db"
os.environ["EXPERIMENTS_DIR"] = f"{_tmp}/experiments"
os.environ["FORGE_DATA_DIR"] = f"{_tmp}/data"
os.environ["FORGE_SAGE_PROVIDER"] = "mock"

CASIMIR_GENOME = {
    "name": "casimir_stack_sage_demo", "version": "0.1.0",
    "description": "SAGE demo: 2 gold plates, 100 nm gap, 1 cm^2",
    "coordinate_system": {"type": "cartesian", "units": "SI"},
    "quantum_boundaries": [{
        "id": "stack", "type": "parallel_plate_array",
        "plate_count": 2, "plate_area_m2": 1e-4, "separation_m": 1e-7,
        "plate_thickness_m": 1e-4, "material_model": "ideal_conductor",
        "plate_material_id": "gold", "temperature_k": 0.0,
    }],
    "observation_regions": [
        {"id": "center", "type": "point", "position": [0, 0, 0]}],
}

ADMIN = {"decision": "approve", "decided_by": "demo-director"}


def banner(text: str) -> None:
    print(f"\n{'=' * 72}\n{text}\n{'=' * 72}")


def main() -> int:
    from fastapi.testclient import TestClient

    from apps.api.main import app
    from apps.coordinator import store
    from forge_matter.compiler import load_configuration

    with TestClient(app) as client:
        banner("1. Trusted baseline configuration (human-provided input)")
        config = load_configuration(CASIMIR_GENOME)
        store.save_matter_configuration(config)
        print(f"  configuration {config.id} (genome {config.genome_hash[:12]})")

        # Script the designer so the plan references the real configuration.
        script = {"designer": [{"output": {
            "rationale": "baseline vs halved separation, identical funnel",
            "steps": [
                {"kind": "baseline", "configuration_id": config.id},
                {"kind": "mutation", "configuration_id": config.id,
                 "mutation_operator": "alter_separation",
                 "mutation_target": "stack", "parameters": {"factor": 0.5}}],
            "baselines": ["baseline"],
            "comparison_strategy": "paired effects via compare_with_parent",
            "validations": ["funnel gates 0-2 completed"],
            "estimated_cpu_core_hours": 0.01}}]}
        script_path = Path(_tmp) / "mock-script.json"
        script_path.write_text(json.dumps(script))
        os.environ["FORGE_SAGE_MOCK_SCRIPT"] = str(script_path)

        banner("2. Level-1 research program, activated by the director")
        r = client.post("/api/v1/sage/programs", json={
            "name": "sage-demo", "objective": "reduce exotic energy",
            "autonomy_level": 1,
            "allowed_matter_versions": [config.id],
            "allowed_mutation_operators": ["alter_separation"],
            "budget_limits": {"model_tokens": 200000}},
            headers={"x-idempotency-key": "demo-prog"})
        prog = r.json()["program"]
        client.post(f"/api/v1/sage-admin/programs/{prog['id']}/activate", json=ADMIN)
        print(f"  program {prog['id']} active (autonomy L1)")

        banner("3. Planner proposes; run blocks on the hypothesis gate")
        r = client.post(f"/api/v1/sage/programs/{prog['id']}/runs",
                        headers={"x-idempotency-key": "demo-run"})
        run_id = r.json()["run"]["id"]
        state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
        hyp = client.get(f"/api/v1/sage/programs/{prog['id']}/hypotheses").json()[0]
        print(f"  waiting_for={state['waiting_for']}")
        print(f"  hypothesis: {hyp['statement'][:70]}…")

        banner("4. Director approves the hypothesis; skeptic critiques the plan")
        client.post(f"/api/v1/sage-admin/hypotheses/{hyp['id']}/review", json=ADMIN)
        state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
        plan = client.get(f"/api/v1/sage/programs/{prog['id']}/plans").json()[0]
        crit = client.get(f"/api/v1/sage/programs/{prog['id']}/critiques").json()[0]
        print(f"  plan {plan['id']} hash {plan['plan_hash'][:12]}… "
              f"status {plan['status']}")
        print(f"  skeptic ({crit['severity']}): {crit['statement'][:60]}…")
        print(f"  waiting_for={state['waiting_for']}")

        banner("5. Director approves the plan hash; SAGE executes + verifies")
        approval = client.get("/api/v1/sage-admin/approvals").json()[0]
        client.post(f"/api/v1/sage-admin/approvals/{approval['id']}/decide", json=ADMIN)
        state = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
        print(f"  states: {' -> '.join(state['trace'])}")
        print(f"  outcome: {state['run']['state']} — {state['run']['stop_reason']}")

        banner("6. The scientific record")
        claim = client.get(f"/api/v1/sage/programs/{prog['id']}/claims").json()[0]
        detail = client.get(f"/api/v1/sage/claims/{claim['id']}").json()
        print(f"  claim (level {claim['level']}): {claim['statement'][:68]}…")
        for e in detail["evidence"]:
            print(f"    evidence [{e['relationship']}] {e['source_id'][:12]}… "
                  f"checksum {e['artifact_checksum'][:12]}…")
        print(f"  limitations: {', '.join(claim['limitations'])}")
        print(f"  missing for level 2: {detail['missing_for_next_level']}")
        budget = client.get(f"/api/v1/sage/programs/{prog['id']}/budget").json()
        print(f"  budget: {budget['usage']['model_tokens']} model tokens, "
              f"{budget['usage']['loop_iterations']} loop iteration(s)")
        decisions = client.get(f"/api/v1/sage/programs/{prog['id']}/decisions").json()
        print(f"  decision trail ({len(decisions)}): "
              + " -> ".join(d["decision_type"] for d in decisions))

        banner("7. Repeat within tolerance → level 2 (decided in code)")
        rep = client.post(f"/api/v1/sage/claims/{claim['id']}/repeat", json={},
                          headers={"x-idempotency-key": "demo-repeat"}).json()["repeat"]
        print(f"  tolerance: relative {rep['tolerance']['relative']}, "
              f"absolute {rep['tolerance']['absolute']} (seed {rep['seed']})")
        print(f"  compared {sum(c['compared_observables'] for c in rep['comparisons'].values())} "
              f"observables across baseline + mutation; "
              f"mismatches: {rep['mismatches'] or 'none'}")
        print(f"  promoted: {rep['promoted']} → level {rep['level_after']} "
              f"(no model was consulted)")
        after = client.get(f"/api/v1/sage/claims/{claim['id']}").json()
        print(f"  still missing for level {after['next_level']}: "
              f"{after['missing_for_next_level']} — a repeat is determinism, "
              f"not independent reproduction")

        banner("8. Replay: stepping the finished run duplicates nothing")
        replay = client.post(f"/api/v1/sage/runs/{run_id}/step").json()
        n_claims = len(client.get(f"/api/v1/sage/programs/{prog['id']}/claims").json())
        n_configs = len(store.list_matter_configurations())
        print(f"  state stays {replay['run']['state']}; "
              f"claims={n_claims}, configurations={n_configs} (unchanged)")
        print(f"\n  bundles + audit db retained under {_tmp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
