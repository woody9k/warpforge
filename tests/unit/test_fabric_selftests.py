"""Fabric selftest registry + baseline suite (platform-split R4).

Under test: fabric's worker validation works with no domain plugin (the
baseline suite), plugin suites register without fabric importing domains,
core suites cannot be shadowed, and coordinator-side verification still
refuses tampered or stale evidence — worker-reported success stays
evidence, not verdict.
"""

from __future__ import annotations

import pytest

from forge_fabric.selftests import (
    BASELINE_SUITE,
    CAPABILITY_SUITES,
    SuiteRegistrationError,
    clear_plugin_suites,
    register_capability_suite,
    run_baseline_selftest,
    verify_selftest_evidence,
)
import sys
from pathlib import Path

from forge_sdk.instruments import SelftestSuite

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture(autouse=True)
def _clean():
    from apps.plugins.registry import reset_registry
    clear_plugin_suites()
    reset_registry()
    yield
    clear_plugin_suites()
    reset_registry()


def _suite(capability="probe_capability", name="probe-suite-v1", **over):
    base = dict(capability=capability, name=name, version="1.0.0",
                runner=lambda: {"suite": name, "suite_version": "1.0.0",
                                "checks": [], "passed": True})
    base.update(over)
    return SelftestSuite(**base)


# ------------------------------------------------------------ baseline suite

def test_baseline_suite_passes_and_verifies():
    evidence = run_baseline_selftest()
    assert evidence["passed"] is True
    ok, problems = verify_selftest_evidence("baseline_execution", evidence)
    assert ok, problems


def test_baseline_rejects_tampered_values():
    evidence = run_baseline_selftest()
    for c in evidence["checks"]:
        if c["name"] == "content_hash_determinism":
            c["value"] = "0" * 64  # lying worker: passed=True, wrong value
    ok, problems = verify_selftest_evidence("baseline_execution", evidence)
    assert not ok
    assert any("golden" in p for p in problems)


def test_baseline_rejects_failed_check_and_missing_fingerprint():
    evidence = run_baseline_selftest()
    evidence["checks"][0]["passed"] = False
    evidence["environment"] = {}
    ok, problems = verify_selftest_evidence("baseline_execution", evidence)
    assert not ok
    assert any("failed" in p for p in problems)
    assert any("fingerprint" in p for p in problems)


def test_pluginless_registry_knows_only_baseline():
    assert CAPABILITY_SUITES == {"baseline_execution": "baseline-cpu-v1"}
    ok, problems = verify_selftest_evidence("symbolic_sympy", {})
    assert not ok
    assert "no suite registered" in problems[0]


# ----------------------------------------------------------------- registry

def test_register_and_clear_plugin_suite():
    register_capability_suite(_suite())
    assert CAPABILITY_SUITES["probe_capability"] == "probe-suite-v1"
    clear_plugin_suites()
    assert "probe_capability" not in CAPABILITY_SUITES


def test_cannot_shadow_baseline_suite_or_capability():
    with pytest.raises(SuiteRegistrationError, match="shadow a core"):
        register_capability_suite(_suite(name="baseline-cpu-v1"))
    with pytest.raises(SuiteRegistrationError, match="shadow a core"):
        register_capability_suite(_suite(capability="baseline_execution"))
    # core untouched either way
    assert CAPABILITY_SUITES["baseline_execution"] == "baseline-cpu-v1"


def test_conflicting_registrations_rejected_identical_ok():
    suite = _suite()
    register_capability_suite(suite)
    register_capability_suite(suite)  # identical → no-op
    with pytest.raises(SuiteRegistrationError, match="already registered"):
        register_capability_suite(_suite(version="9.9.9"))
    with pytest.raises(SuiteRegistrationError, match="already validated"):
        register_capability_suite(_suite(name="other-suite-v1"))


def test_non_suite_rejected():
    with pytest.raises(SuiteRegistrationError, match="must be a SelftestSuite"):
        register_capability_suite({"capability": "x", "name": "y"})


# --------------------------------------------- plugin suites via the registry

def test_plugin_suites_arrive_via_registry(monkeypatch):
    import plugin_fixture

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    assert CAPABILITY_SUITES["widget_assembly"] == "widget-cpu-v1"
    assert CAPABILITY_SUITES["baseline_execution"] == "baseline-cpu-v1"


def test_suite_verify_hook_travels_with_the_suite(monkeypatch):
    """Suite-specific semantics (tolerances, goldens) are enforced by the
    suite's own verify hook, wherever the suite is defined."""
    import plugin_fixture
    from forge_sdk import SelftestSuite

    def _verify(evidence):
        return ["probe out of tolerance"] if evidence.get("probe") != 1 else []

    suite = SelftestSuite(capability="widget_assembly", name="widget-cpu-v1",
                          version="1.0.0", runner=lambda: {}, verify=_verify)
    from forge_sdk import PluginManifest, SimplePlugin

    plugin_fixture.install(monkeypatch, SimplePlugin(
        PluginManifest(id="widget", display_name="w", version="1.0.0"),
        register=lambda r: r.add_selftest_suite(suite)))

    evidence = {"suite": "widget-cpu-v1", "suite_version": "1.0.0",
                "checks": [{"name": "c", "passed": True}], "passed": True,
                "probe": 2, "environment": {"packages": {"x": "1"}}}
    ok, problems = verify_selftest_evidence("widget_assembly", evidence)
    assert not ok
    assert any("out of tolerance" in p for p in problems)


def test_plugin_disabled_leaves_baseline_only(monkeypatch):
    import plugin_fixture
    from apps.plugins import registry as plug

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    monkeypatch.setenv("FORGE_PLUGINS_DISABLE", "widget")
    plug.reset_registry()
    plug.get_registry()
    assert "widget_assembly" not in CAPABILITY_SUITES
    assert CAPABILITY_SUITES["baseline_execution"] == "baseline-cpu-v1"
    evidence = run_baseline_selftest()
    ok, problems = verify_selftest_evidence("baseline_execution", evidence)
    assert ok, problems
