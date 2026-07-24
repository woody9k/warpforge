"""Versioned candidate scoring.

    F = w_u·U − w_n·E₋ − w_e·E_total − w_k·K_max − w_t·T − w_c·C − w_i·I − w_s·S

v0.1 ships the framework only: component scores are computed from experiment
diagnostics where available and stored individually — the aggregate is a
derived convenience, never the record of truth.  Scoring does not gate
validation and validation does not consult scores.
"""

from __future__ import annotations

from forge_domain.entities import CandidateScore

SCORING_FUNCTION_VERSION = "0.1.0"

DEFAULT_WEIGHTS = {
    "usefulness": 1.0,
    "negative_energy": 1.0,
    "total_energy": 0.5,
    "curvature": 0.5,
    "tidal_force": 0.5,
    "causal_horizon": 1.0,
    "instability": 1.0,
    "singularity": 2.0,
}


def score_candidate(
    experiment_id: str,
    components: dict[str, float],
    weights: dict[str, float] | None = None,
) -> CandidateScore:
    """Build a CandidateScore from raw component values.

    ``components`` keys: usefulness, negative_energy_penalty,
    total_energy_penalty, curvature_penalty, tidal_force_penalty,
    causal_horizon_penalty, instability_penalty, singularity_penalty, novelty.
    Missing components default to 0 and that default is visible in the record.
    """
    w = {**DEFAULT_WEIGHTS, **(weights or {})}
    c = {k: float(components.get(k, 0.0)) for k in (
        "usefulness", "negative_energy_penalty", "total_energy_penalty",
        "curvature_penalty", "tidal_force_penalty", "causal_horizon_penalty",
        "instability_penalty", "singularity_penalty", "novelty",
    )}
    aggregate = (
        w["usefulness"] * c["usefulness"]
        - w["negative_energy"] * c["negative_energy_penalty"]
        - w["total_energy"] * c["total_energy_penalty"]
        - w["curvature"] * c["curvature_penalty"]
        - w["tidal_force"] * c["tidal_force_penalty"]
        - w["causal_horizon"] * c["causal_horizon_penalty"]
        - w["instability"] * c["instability_penalty"]
        - w["singularity"] * c["singularity_penalty"]
    )
    return CandidateScore(
        experiment_id=experiment_id,
        usefulness=c["usefulness"],
        negative_energy_penalty=c["negative_energy_penalty"],
        total_energy_penalty=c["total_energy_penalty"],
        curvature_penalty=c["curvature_penalty"],
        tidal_force_penalty=c["tidal_force_penalty"],
        causal_horizon_penalty=c["causal_horizon_penalty"],
        instability_penalty=c["instability_penalty"],
        singularity_penalty=c["singularity_penalty"],
        novelty=c["novelty"],
        aggregate=aggregate,
        scoring_function_version=SCORING_FUNCTION_VERSION,
        weights=w,
    )
