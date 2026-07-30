"""The experiment-protocol contract (backlog P-4).

The governed loop used to contain matter's experimental method, so only
matter could run a research program.  These tests assert the loop is now
domain-neutral — driven entirely against the synthetic widget plugin, which
has no physics at all.  If the platform ever re-learns a domain's method,
these break.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forge_sdk import ExperimentArm, ExperimentProtocol, PluginManifest, SimplePlugin


@pytest.fixture(autouse=True)
def _registry(monkeypatch):
    import plugin_fixture
    from apps.plugins.registry import reset_registry

    plugin_fixture._ARTIFACTS.clear()
    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    yield
    reset_registry()


class _Plan:
    """Just enough of an ExperimentPlan for the resolution helpers."""

    def __init__(self, specs, plan_id="plan-1"):
        self.id = plan_id
        self.experiment_specs = specs


# ------------------------------------------------------------- registration

def test_protocol_resolves_by_domain_and_by_default():
    from apps.coordinator import sage_protocol
    import plugin_fixture

    assert sage_protocol.resolve("widget") is plugin_fixture.PROTOCOL
    # exactly one installed, so an unnamed plan is unambiguous
    assert sage_protocol.resolve(None) is plugin_fixture.PROTOCOL


def test_missing_domain_fails_with_an_actionable_message():
    from apps.coordinator import sage_protocol

    with pytest.raises(sage_protocol.NoExperimentProtocol) as exc:
        sage_protocol.resolve("nonexistent")
    assert "installed: widget" in str(exc.value)
    assert "/api/v1/plugins" in str(exc.value)


def test_no_protocol_at_all_says_install_a_plugin(monkeypatch):
    import plugin_fixture
    from apps.coordinator import sage_protocol
    from forge_sdk import PluginManifest, SimplePlugin

    bare = SimplePlugin(PluginManifest(id="bare", display_name="B",
                                       version="1.0.0"))
    plugin_fixture.install(monkeypatch, bare)
    with pytest.raises(sage_protocol.NoExperimentProtocol) as exc:
        sage_protocol.resolve(None)
    assert "no experiment protocol is installed" in str(exc.value)


def test_a_plugin_may_declare_only_one_protocol():
    from forge_sdk import PluginRegistry

    def _proto(domain):
        return ExperimentProtocol(domain=domain, artifact_type="a",
                                  submit=lambda *a, **k: "x",
                                  exists=lambda i: True,
                                  verify=lambda i, **k: {},
                                  compare=lambda *a, **k: {})

    plugin = SimplePlugin(
        PluginManifest(id="greedy", display_name="G", version="1.0.0"),
        register=lambda r: [r.add_experiment_protocol(_proto("a")),
                            r.add_experiment_protocol(_proto("b"))])
    reg = PluginRegistry(forge_version="0.4.0")
    record = reg.register_plugin(plugin)
    assert record.status == "disabled"
    assert "at most one" in record.error


def test_incomplete_protocol_is_refused():
    from forge_sdk import PluginRegistry

    class Partial:
        domain = "partial"
        artifact_type = "a"
        submit = staticmethod(lambda *a, **k: "x")
        exists = staticmethod(lambda i: True)
        # no verify, no compare

    plugin = SimplePlugin(
        PluginManifest(id="partial", display_name="P", version="1.0.0"),
        register=lambda r: r.add_experiment_protocol(Partial()))
    reg = PluginRegistry(forge_version="0.4.0")
    record = reg.register_plugin(plugin)
    assert record.status == "disabled"
    assert "callable 'verify'" in record.error


# ------------------------------------------------------------- plan reading

def test_arms_are_read_baseline_first_with_n_candidates():
    from apps.coordinator import sage_protocol

    plan = _Plan([
        {"kind": "candidate", "domain": "widget", "payload": {"value": 2}},
        {"kind": "baseline", "domain": "widget", "payload": {"value": 1}},
        {"kind": "candidate", "domain": "widget", "payload": {"value": 3}},
    ])
    arms = sage_protocol.arms_from_plan(plan)
    assert [a.kind for a in arms] == ["baseline", "candidate", "candidate"]
    assert arms[0].payload == {"value": 1}      # baseline first, whatever the order
    assert {a.index for a in arms} == {0, 1, 2}  # original positions preserved


def test_legacy_fields_survive_a_planstepspec_round_trip():
    """Regression: the compat fold must fire for a *dumped* PlanStepSpec.

    A dump always carries ``payload={}``, so an ``is None`` test dropped
    every legacy field and the domain saw an empty arm.  Caught by running
    a stored-shape matter plan end to end, not by hand-built dicts.
    """
    from apps.coordinator import sage_protocol
    from forge_sage.schemas import PlanStepSpec

    steps = [PlanStepSpec(kind="baseline", configuration_id="cfg-1"),
             PlanStepSpec(kind="mutation", configuration_id="cfg-1",
                          mutation_operator="alter_separation")]
    plan = _Plan([s.model_dump(mode="json") for s in steps])
    arms = sage_protocol.arms_from_plan(plan)
    assert arms[0].payload["configuration_id"] == "cfg-1"
    assert arms[1].payload["mutation_operator"] == "alter_separation"


def test_pre_p4_plans_still_execute():
    """A plan stored before the rename: kind="mutation", domain fields at the
    top level, no payload.  It must keep running, or upgrading the platform
    would strand in-flight programs."""
    from apps.coordinator import sage_protocol

    plan = _Plan([
        {"kind": "baseline", "configuration_id": "cfg-1"},
        {"kind": "mutation", "configuration_id": "cfg-1",
         "mutation_operator": "alter_separation"},
    ])
    arms = sage_protocol.arms_from_plan(plan)
    assert [a.kind for a in arms] == ["baseline", "candidate"]
    assert arms[1].payload["mutation_operator"] == "alter_separation"
    # and its ledger keys keep the pre-P-4 spelling, so reservations resume
    assert sage_protocol.arm_key("p", arms[0]).endswith(":analysis:baseline")
    assert sage_protocol.arm_key("p", arms[1]).endswith(":analysis:mutation")


def test_every_arm_is_filed_under_one_key_shape():
    """Ownership is proven by rebuilding an arm's ledger key from its step
    name, so every arm — not just the first two — must be filed under
    ``plan:<id>:analysis:<step>``.  A third arm under a different shape
    submitted fine and then failed verification with nothing to explain it."""
    from apps.coordinator import sage_protocol

    plan = _Plan([{"kind": "baseline"}, {"kind": "candidate"},
                  {"kind": "candidate"}, {"kind": "candidate"}])
    arms = sage_protocol.arms_from_plan(plan)
    steps = [sage_protocol.arm_step_name(a) for a in arms]
    assert steps == ["baseline", "mutation", "arm2", "arm3"]
    assert len(set(steps)) == len(steps)          # one artifact each
    for arm, step in zip(arms, steps):
        assert sage_protocol.arm_key("p", arm) == f"plan:p:analysis:{step}"


def test_a_plan_needs_one_baseline_and_a_candidate():
    from apps.coordinator import sage_protocol

    with pytest.raises(sage_protocol.NoExperimentProtocol, match="one baseline"):
        sage_protocol.arms_from_plan(_Plan([{"kind": "candidate"}]))
    with pytest.raises(sage_protocol.NoExperimentProtocol, match="candidate arm"):
        sage_protocol.arms_from_plan(_Plan([{"kind": "baseline"}]))
    with pytest.raises(sage_protocol.NoExperimentProtocol, match="one baseline"):
        sage_protocol.arms_from_plan(
            _Plan([{"kind": "baseline"}, {"kind": "baseline"},
                   {"kind": "candidate"}]))


def test_a_plan_may_not_mix_domains():
    from apps.coordinator import sage_protocol

    plan = _Plan([{"kind": "baseline", "domain": "widget"},
                  {"kind": "candidate", "domain": "gadget"}])
    with pytest.raises(sage_protocol.NoExperimentProtocol, match="mixes domains"):
        sage_protocol.plan_domain(plan)


# ---------------------------------------------------------------- operations

@pytest.fixture()
def bundles(tmp_path, monkeypatch):
    """Somewhere for a domain to write its provenance bundles."""
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    (tmp_path / "experiments").mkdir()
    yield tmp_path


def test_protocol_operations_round_trip(bundles):
    """submit → exists → verify → compare, with the platform supplying the
    reserved id and the domain supplying everything else."""
    import plugin_fixture
    from apps.coordinator import sage_protocol
    from forge_domain.entities import new_id

    protocol = sage_protocol.resolve("widget")
    first, second = new_id(), new_id()
    ctx = sage_protocol.Context(program=None, reserved_id=first, seed=7,
                                _reserve=lambda *a: "", _call_tool=lambda *a: {})
    baseline = ExperimentArm(kind="baseline", index=0, payload={"value": 10.0})
    assert protocol.submit(ctx, baseline) == first
    assert protocol.exists(first)
    verified = protocol.verify(first)
    assert verified["verified"] is True
    # and it returns the two fields an evidence link is built from
    assert verified["manifest_checksum"]
    assert verified["artifact_path"] == f"widget-{first}/manifest.json"

    ctx2 = sage_protocol.Context(program=None, reserved_id=second, seed=7,
                                 _reserve=lambda *a: "", _call_tool=lambda *a: {})
    candidate = ExperimentArm(kind="candidate", index=1, payload={"value": 12.5},
                              baseline_artifact_id=first)
    protocol.submit(ctx2, candidate)

    comparison = protocol.compare(
        ctx, {"baseline:0": first, "candidate:1": second},
        mode="arms", tolerances=None)
    assert comparison["deltas"]["candidate:1"] == pytest.approx(2.5)


def test_verify_rejects_a_tampered_bundle(bundles):
    """The domain re-derives checksums from disk, so editing an artifact
    after the fact invalidates the evidence rather than going unnoticed."""
    import json

    import plugin_fixture
    from apps.coordinator import sage_evidence, sage_protocol
    from forge_domain.entities import new_id

    protocol = sage_protocol.resolve("widget")
    artifact_id = new_id()
    ctx = sage_protocol.Context(program=None, reserved_id=artifact_id, seed=7,
                                _reserve=lambda *a: "", _call_tool=lambda *a: {})
    protocol.submit(ctx, ExperimentArm(kind="baseline", index=0,
                                       payload={"value": 10.0}))
    bundle = bundles / "experiments" / f"widget-{artifact_id}"
    (bundle / "value.json").write_text(json.dumps({"value": 999.0}))

    with pytest.raises(sage_evidence.EvidenceError, match="checksum mismatch"):
        protocol.verify(artifact_id)


def test_verify_rejects_an_unknown_artifact():
    from apps.coordinator import sage_protocol

    protocol = sage_protocol.resolve("widget")
    with pytest.raises(ValueError):
        protocol.verify("never-submitted")


def test_repeat_mode_reruns_and_compares_within_tolerance():
    import plugin_fixture
    from apps.coordinator import sage_protocol

    protocol = sage_protocol.resolve("widget")

    def _submit(artifact_id, value, repeat_of=None):
        ctx = sage_protocol.Context(program=None, reserved_id=artifact_id,
                                    seed=1, _reserve=lambda *a: "",
                                    _call_tool=lambda *a: {})
        protocol.submit(ctx, ExperimentArm(kind="baseline", index=0,
                                           payload={"value": value}),
                        repeat_of=repeat_of)

    _submit("orig", 4.0)
    _submit("rerun", 0.0, repeat_of="orig")   # repeat_of wins over payload
    ctx = sage_protocol.Context(program=None, reserved_id="", seed=1,
                                _reserve=lambda *a: "", _call_tool=lambda *a: {})
    out = protocol.compare(ctx, {"original": {"baseline": "orig"},
                                 "repeat": {"baseline": "rerun"}},
                           mode="repeat", tolerances={"relative": 1e-9})
    assert out["baseline"]["agrees"] is True

    plugin_fixture._ARTIFACTS["rerun"]["value"] = 9.0   # a drifting rerun
    out = protocol.compare(ctx, {"original": {"baseline": "orig"},
                                 "repeat": {"baseline": "rerun"}},
                           mode="repeat", tolerances={"relative": 1e-9})
    assert out["baseline"]["agrees"] is False
    assert out["baseline"]["mismatches"] == ["value"]


def test_the_platform_never_reads_inside_a_payload():
    """A payload can hold anything; the loop must not care."""
    from apps.coordinator import sage_protocol

    plan = _Plan([
        {"kind": "baseline", "domain": "widget",
         "payload": {"anything": {"nested": [1, 2, 3]}, "value": 1}},
        {"kind": "candidate", "domain": "widget", "payload": {"value": 2}},
    ])
    arms = sage_protocol.arms_from_plan(plan)
    assert arms[0].payload["anything"] == {"nested": [1, 2, 3]}


# --------------------------------------------------- design-time validation

def _designer_output(steps):
    from forge_sage.schemas import DesignerOutput

    return DesignerOutput(
        rationale="probe", steps=steps, baselines=["baseline"],
        comparison_strategy="values", validations=["ran"],
        estimated_cpu_core_hours=0.0)


def _materialize(program, steps):
    from apps.coordinator.sage_runtime import _materialize_plan
    from forge_sage import Hypothesis

    hyp = Hypothesis(program_id=program.id, statement="s", rationale="r",
                     confidence=0.5)
    return _materialize_plan(program, hyp, _designer_output(steps))


@pytest.fixture()
def program(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/plan.db")
    from apps.coordinator import store
    from forge_sage import AutonomyLevel, AutonomyPolicy, ResearchProgram

    prog = ResearchProgram(name="p", objective="o",
                           policy=AutonomyPolicy(level=AutonomyLevel.L1_APPROVED_PLAN))
    store.save_program(prog)
    return prog


def test_the_domain_rejects_an_arm_its_policy_forbids(program):
    """Design-time validation is delegated: the platform does not know what
    a widget value means, the domain does."""
    from apps.coordinator.sage_tools import ToolExecutionError

    with pytest.raises(ToolExecutionError, match="exceeds the safe maximum"):
        _materialize(program, [
            {"kind": "baseline", "domain": "widget", "payload": {"value": 1}},
            {"kind": "candidate", "domain": "widget", "payload": {"value": 999}},
        ])


def test_a_valid_plan_of_three_arms_materializes(program):
    plan = _materialize(program, [
        {"kind": "baseline", "domain": "widget", "payload": {"value": 1}},
        {"kind": "candidate", "domain": "widget", "payload": {"value": 2}},
        {"kind": "candidate", "domain": "widget", "payload": {"value": 3}},
    ])
    assert [s["kind"] for s in plan.experiment_specs] == [
        "baseline", "candidate", "candidate"]


def test_a_plan_for_an_uninstalled_domain_is_refused_at_design_time(program):
    """Better here than at execution: the human gate should never be asked to
    approve a plan nothing can run."""
    from apps.coordinator.sage_tools import ToolExecutionError

    with pytest.raises(ToolExecutionError, match="no experiment protocol"):
        _materialize(program, [
            {"kind": "baseline", "domain": "astronomy", "payload": {}},
            {"kind": "candidate", "domain": "astronomy", "payload": {}},
        ])


# ------------------------------------------------- undomained legacy plans

def _claiming_plugin(plugin_id, domain, marker):
    """A protocol that recognises steps carrying ``marker``."""
    protocol = ExperimentProtocol(
        domain=domain, artifact_type=f"{domain}_artifact",
        submit=lambda *a, **k: "x", exists=lambda i: True,
        verify=lambda i, **k: {}, compare=lambda *a, **k: {},
        claims_undomained_plan=lambda steps: any(marker in s for s in steps))
    return SimplePlugin(
        PluginManifest(id=plugin_id, display_name=plugin_id, version="1.0.0"),
        register=lambda r: r.add_experiment_protocol(protocol))


def test_a_domain_can_claim_its_own_pre_p4_plan(monkeypatch):
    """Two domains installed, a stored plan naming neither: the domain that
    recognises the steps takes it, so upgrading does not strand in-flight
    programs."""
    import plugin_fixture
    from apps.coordinator import sage_protocol

    plugin_fixture.install(
        monkeypatch,
        _claiming_plugin("alpha", "alpha", "configuration_id"),
        _claiming_plugin("beta", "beta", "metric_hash"))

    steps = [{"kind": "baseline", "configuration_id": "cfg"},
             {"kind": "mutation", "configuration_id": "cfg"}]
    assert sage_protocol.resolve(None, steps).domain == "alpha"

    steps = [{"kind": "baseline", "metric_hash": "abc"},
             {"kind": "mutation", "metric_hash": "abc"}]
    assert sage_protocol.resolve(None, steps).domain == "beta"


def test_two_claimants_stay_ambiguous(monkeypatch):
    """Guessing would mean running the wrong domain's experiment."""
    import plugin_fixture
    from apps.coordinator import sage_protocol

    plugin_fixture.install(
        monkeypatch,
        _claiming_plugin("alpha", "alpha", "configuration_id"),
        _claiming_plugin("beta", "beta", "configuration_id"))
    steps = [{"kind": "baseline", "configuration_id": "cfg"}]
    with pytest.raises(sage_protocol.NoExperimentProtocol, match="each claim it"):
        sage_protocol.resolve(None, steps)


def test_an_unclaimed_plan_still_fails_loudly(monkeypatch):
    import plugin_fixture
    from apps.coordinator import sage_protocol

    plugin_fixture.install(
        monkeypatch,
        _claiming_plugin("alpha", "alpha", "configuration_id"),
        _claiming_plugin("beta", "beta", "metric_hash"))
    with pytest.raises(sage_protocol.NoExperimentProtocol, match="must say which domain"):
        sage_protocol.resolve(None, [{"kind": "baseline", "mystery": 1}])
