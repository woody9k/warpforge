"""A synthetic Forge plugin for platform tests.

The platform's plugin-contract tests used to assert against the geometry and
matter plugins because those happened to live in this repository.  That made
the contract tests depend on the domains they exist to be independent of —
and it would leave the platform untested the moment the domains moved out.

``sample_plugin`` is a complete, deliberately tiny plugin: a widget domain
with one API route, one SAGE tool, one selftest suite, one queue task type,
one table, and one SAGE pack.  It exercises every contribution point without
knowing any physics, so the platform can prove its contracts with nothing
installed but itself.
"""

from __future__ import annotations

import time

from fastapi import APIRouter
from sqlalchemy import Column, DateTime, String
from sqlalchemy.orm import DeclarativeBase

from forge_domain.entities import utcnow
from forge_sage import Role
from forge_sage.policies import RiskClass
from forge_sage.tools import read_tool, write_tool
from forge_sdk import (
    ExperimentProtocol,
    PluginManifest,
    QueueTaskType,
    SagePack,
    SelftestSuite,
    SimplePlugin,
    environment_fingerprint,
)

PLUGIN_ID = "widget"
TABLE_NAME = "widget_samples"


class WidgetBase(DeclarativeBase):
    pass


class WidgetRow(WidgetBase):
    __tablename__ = TABLE_NAME
    id = Column(String(64), primary_key=True)
    label = Column(String(64), nullable=False)
    created_at = Column(DateTime, nullable=False, default=utcnow)


router = APIRouter()


@router.get("/api/v1/widgets")
def list_widgets() -> list[dict]:
    return [{"id": "sample", "label": "sample widget"}]


def _list_widgets_tool(program, args):
    return {"widgets": [{"id": "sample"}]}


def _make_widget_tool(program, args):
    return {"widget_id": str(args.get("widget_id", "sample"))}


TOOLS = [
    (read_tool("list_widgets", set(Role), "List sample widgets."),
     _list_widgets_tool),
    (write_tool("make_widget", RiskClass.R1_LOW_COST_BASELINE, {Role.DESIGNER},
                "Create a sample widget."),
     _make_widget_tool),
]


def run_widget_selftest() -> dict:
    t0 = time.monotonic()
    return {
        "suite": "widget-cpu-v1",
        "suite_version": "1.0.0",
        "checks": [{"name": "widget_arithmetic", "passed": 2 + 2 == 4,
                    "detail": "arithmetic holds"}],
        "passed": True,
        "runtime_s": time.monotonic() - t0,
        "environment": environment_fingerprint(),
    }


SUITE = SelftestSuite(capability="widget_assembly", name="widget-cpu-v1",
                      version="1.0.0", runner=run_widget_selftest)


def run_widget_task(task, payload: dict) -> dict:
    return {"widget": payload.get("id"), "task_id": task.request.id}


TASK_TYPE = QueueTaskType(name="forge.run_widget", queue="symbolic",
                          handler=run_widget_task)

PACK = SagePack(
    name="widget",
    version="1",
    content="# Widget domain pack\n\nA widget is a sample object with a label.",
)


# ---------------------------------------------------------------- protocol
# A widget "experiment" is: record a number for each arm, then compare the
# numbers.  That is enough to drive the whole governed loop, which is the
# point — the loop should not need physics to work.

_ARTIFACTS: dict[str, dict] = {}


def _widget_bundle(artifact_id: str, record: dict) -> None:
    """Write a provenance bundle, the way a real domain does.

    Small, but a real one: a data file, a manifest recording its checksum,
    and nothing the platform has to take on trust.  It is what makes the
    evidence path in the platform's own loop test exercise re-verification
    rather than a stub.
    """
    import json

    from apps.coordinator.bundles import experiments_dir
    from apps.coordinator.provenance import file_checksum

    bundle = experiments_dir() / f"widget-{artifact_id}"
    bundle.mkdir(parents=True, exist_ok=True)
    data = bundle / "value.json"
    data.write_text(json.dumps(record, sort_keys=True))
    (bundle / "manifest.json").write_text(json.dumps({
        "widget_id": artifact_id,
        "artifact_checksums": {"value.json": file_checksum(data)},
    }, sort_keys=True))


def _widget_submit(ctx, arm, repeat_of=None):
    """Produce one arm's artifact under the id the platform reserved."""
    value = float(arm.payload.get("value", arm.index))
    if repeat_of is not None:
        # A rerun: same inputs, so the same value (a deterministic domain).
        value = _ARTIFACTS[repeat_of]["value"]
    record = {
        "id": ctx.reserved_id, "arm": arm.kind, "index": arm.index,
        "value": value, "seed": ctx.seed,
        "derived_from": arm.baseline_artifact_id,
    }
    _ARTIFACTS[ctx.reserved_id] = record
    _widget_bundle(ctx.reserved_id, record)
    return ctx.reserved_id


def _widget_exists(artifact_id):
    return artifact_id in _ARTIFACTS


def _widget_verify(artifact_id, *, program=None, plan_id="", arm="", **_kw):
    """Re-derive this artifact's evidence, coordinator-side.

    The shape every domain's verify has: prove the platform's plan submitted
    it, decide in the domain's own terms whether it is valid, and re-verify
    the bundle on disk.
    """
    from apps.coordinator import sage_evidence

    record = _ARTIFACTS.get(artifact_id)
    if record is None:
        raise ValueError(f"no widget artifact {artifact_id!r}")
    if program is not None:
        sage_evidence.assert_owned(program, artifact_id, plan_id=plan_id,
                                   arm=arm)
    verified = sage_evidence.verify_bundle(f"widget-{artifact_id}", artifact_id,
                                           label=f"widget {artifact_id!r}")
    return {"artifact": artifact_id, "verified": True,
            "value": record["value"], **verified}


def _widget_compare(ctx, artifacts, mode="arms", tolerances=None):
    if mode == "arms":
        values = {key: _ARTIFACTS[aid]["value"] for key, aid in artifacts.items()}
        baseline = values.get("baseline:0", 0.0)
        return {"mode": "arms", "values": values,
                "deltas": {k: v - baseline for k, v in values.items()
                           if not k.startswith("baseline")}}
    rel = (tolerances or {}).get("relative", 0.0)
    out = {}
    for step, original_id in artifacts["original"].items():
        a = _ARTIFACTS[original_id]["value"]
        b = _ARTIFACTS[artifacts["repeat"][step]]["value"]
        agrees = abs(a - b) <= abs(a) * rel
        out[step] = {"agrees": agrees, "mismatches": [] if agrees else ["value"],
                     "original": a, "repeat": b}
    return out


def _widget_validate_arm(program, arm):
    """Design-time policy check, in the domain's own vocabulary."""
    value = arm.payload.get("value")
    if value is not None and float(value) > 100:
        raise ValueError(f"widget value {value} exceeds the safe maximum 100")


PROTOCOL = ExperimentProtocol(
    domain=PLUGIN_ID, artifact_type="widget_artifact",
    submit=_widget_submit, exists=_widget_exists, verify=_widget_verify,
    compare=_widget_compare, validate_arm=_widget_validate_arm,
    description="Record a number per arm and compare the numbers.")


def _register(registry) -> None:
    registry.add_api_router(router)
    for spec, handler in TOOLS:
        registry.add_sage_tool(spec, handler)
    registry.add_selftest_suite(SUITE)
    registry.add_task_type(TASK_TYPE)
    registry.add_persistence_metadata(WidgetBase.metadata)
    registry.add_sage_pack(PACK)
    registry.add_experiment_protocol(PROTOCOL)


def sample_plugin(plugin_id: str = PLUGIN_ID, **manifest_overrides) -> SimplePlugin:
    """A ready-to-register plugin; overrides let a test bend one field."""
    fields = dict(
        id=plugin_id,
        display_name="Widget Lab",
        version="1.0.0",
        description="Synthetic domain used to test platform plugin contracts.",
        compatible_forge=">=0.4,<0.5",
    )
    fields.update(manifest_overrides)
    return SimplePlugin(PluginManifest(**fields), register=_register)


def install(monkeypatch, *plugins) -> None:
    """Build the process-wide registry from ``plugins`` only.

    Patches the registry builder so ``get_registry()`` everywhere in the
    platform — policy, fabric, the store bootstrap, the API — sees exactly
    these plugins and no others.
    """
    from apps.plugins import registry as plug
    from forge_sdk import PluginRegistry

    def _build():
        reg = PluginRegistry()
        for plugin in plugins:
            reg.register_plugin(plugin)
        reg.finalize()
        plug._sync_sage_tools(reg)
        plug._sync_selftest_suites(reg)
        return reg

    monkeypatch.setattr(plug, "_build", _build)
    plug.reset_registry()
    # Build now: "installed" must mean the specs and suites are synced, not
    # that they will be on whatever call happens to touch the registry first.
    plug.get_registry()
