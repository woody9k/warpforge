"""The model policy is settable, and its defaults are the measured ones.

Until 2026-08-02 `POST /api/v1/sage/programs` accepted a budget and
allowlists but no model policy, so `max_output_tokens` and
`request_timeout_s` were fixed at values tuned for a fast hosted model. On a
local reasoning model both were wrong — the cap truncated real reasoning into
*empty* content (`finish_reason='length'`), and the timeout fired mid-loop —
and the only way to change either was to build the program in Python.
"""

from __future__ import annotations

import pytest

from forge_sage import ModelPolicy, ResearchProgram


def test_the_defaults_are_the_ones_the_live_run_justified():
    """Evidence, not taste: a real skeptic call used 7,420 completion tokens
    against an 8192 cap, and designer calls took 761 s against a 120 s
    timeout."""
    policy = ModelPolicy()

    assert policy.max_output_tokens >= 7420 * 2   # room above the observed peak
    assert policy.max_output_tokens == 16384
    assert policy.request_timeout_s >= 761        # covers the observed peak
    assert policy.request_timeout_s == 900.0


def test_the_output_cap_is_a_ceiling_not_a_spend():
    """Raising it must not raise what a program is charged — usage is charged
    as min(completion, cap), so the cap only bounds the worst case."""
    from apps.coordinator import sage_gateway

    small = ModelPolicy(max_output_tokens=1000)
    large = ModelPolicy(max_output_tokens=100000)
    prompt = "x" * 4000

    # The reservation grows with the cap (the conservative direction) ...
    assert (sage_gateway._worst_case_tokens(prompt, large)
            > sage_gateway._worst_case_tokens(prompt, small))
    # ... and is exactly prompt + cap, so it is auditable rather than a fudge.
    assert sage_gateway._worst_case_tokens(prompt, small) == 1000 + 1000


def test_the_claim_lease_still_outlasts_the_worst_case_hold():
    """The two defaults are coupled: a lease shorter than a legitimate hold
    preempts a slow-but-alive holder and duplicates its model call."""
    from apps.coordinator import store

    policy = ModelPolicy()
    worst_case_hold = policy.request_timeout_s * (1 + policy.max_retries)
    lease = store._claim_seconds("FORGE_SAGE_CLAIM_LEASE_S", 6750.0)

    assert lease > worst_case_hold, (
        f"lease {lease}s is shorter than a legitimate hold "
        f"{worst_case_hold}s; raising request_timeout_s requires raising "
        f"FORGE_SAGE_CLAIM_LEASE_S with it")


# ------------------------------------------------------------------ the API

@pytest.fixture()
def client(tmp_path, monkeypatch):
    import sys

    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/policy.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as c:
        yield c


def _create(client, key, **body):
    return client.post("/api/v1/sage/programs",
                       json={"name": "p", "objective": "o", **body},
                       headers={"x-idempotency-key": key})


def test_a_program_created_without_a_policy_gets_the_defaults(client):
    r = _create(client, "k1")

    assert r.status_code == 201, r.text
    policy = r.json()["program"]["model_policy"]
    assert policy["max_output_tokens"] == 16384
    assert policy["request_timeout_s"] == 900.0


def test_a_program_can_set_its_own_policy(client):
    r = _create(client, "k2", model_policy={"max_output_tokens": 32768,
                                            "request_timeout_s": 1800.0,
                                            "max_retries": 1})

    assert r.status_code == 201, r.text
    policy = r.json()["program"]["model_policy"]
    assert policy["max_output_tokens"] == 32768
    assert policy["request_timeout_s"] == 1800.0
    assert policy["max_retries"] == 1


def test_the_stored_program_really_carries_it(client):
    """Round-trip through the store, not just the response body — the policy
    is what the gateway reads on every later call."""
    created = _create(client, "k3",
                      model_policy={"max_output_tokens": 20000}).json()

    fetched = client.get(f"/api/v1/sage/programs/{created['program']['id']}")

    assert fetched.status_code == 200
    program = ResearchProgram.model_validate(fetched.json())
    assert program.model_policy.max_output_tokens == 20000


def test_a_nonsense_policy_is_refused_rather_than_coerced(client):
    r = _create(client, "k4", model_policy={"max_output_tokens": "lots"})

    assert r.status_code == 422
