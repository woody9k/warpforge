from forge_scoring import SCORING_FUNCTION_VERSION, score_candidate


def test_aggregate_and_components_preserved():
    s = score_candidate("exp1", {
        "usefulness": 2.0,
        "negative_energy_penalty": 1.0,
        "singularity_penalty": 0.5,
    })
    # F = 1.0*2.0 − 1.0*1.0 − 2.0*0.5 = 0.0 with default weights
    assert s.aggregate == 0.0
    assert s.usefulness == 2.0
    assert s.negative_energy_penalty == 1.0
    assert s.singularity_penalty == 0.5
    assert s.scoring_function_version == SCORING_FUNCTION_VERSION
    assert s.weights["singularity"] == 2.0


def test_weight_override_recorded():
    s = score_candidate("exp1", {"usefulness": 1.0}, weights={"usefulness": 3.0})
    assert s.aggregate == 3.0
    assert s.weights["usefulness"] == 3.0
