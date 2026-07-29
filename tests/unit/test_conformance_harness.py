"""The plugin conformance harness (backlog P-2).

A plugin author runs one command and learns whether their plugin satisfies
the contract.  These tests check that the harness *catches* the things it
claims to: they build deliberately broken plugins and assert the specific
failure surfaces, because a conformance check that passes everything is
worse than none.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from forge_sdk import PluginManifest, SelftestSuite, QueueTaskType, SimplePlugin
from forge_sdk.testing import check_plugin
from forge_sdk.testing.conformance import FAIL, PASS, WARN, main


def _outcome(report, name):
    for r in report.results:
        if r.name == name:
            return r.outcome
    return None


def test_a_complete_plugin_conforms():
    import plugin_fixture

    report = check_plugin(plugin_fixture.sample_plugin(owner="lab@example.org"))
    assert report.ok, report.render()
    assert _outcome(report, "registers") == PASS
    assert _outcome(report, "withdraws cleanly when disabled") == PASS
    assert report.warnings == []


def test_missing_manifest_fails():
    class NoManifest:
        pass

    report = check_plugin(NoManifest())
    assert not report.ok
    assert _outcome(report, "manifest present") == FAIL


def test_incompatible_platform_range_fails():
    import plugin_fixture

    report = check_plugin(plugin_fixture.sample_plugin(
        compatible_forge=">=99.0"))
    assert not report.ok
    assert _outcome(report, "compatible with this platform") == FAIL


def test_missing_metadata_warns_without_failing():
    plugin = SimplePlugin(PluginManifest(
        id="bare", display_name="Bare", version="1.0.0"))
    report = check_plugin(plugin)
    assert report.ok  # warnings only
    assert _outcome(report, "declares a platform range") == WARN
    assert _outcome(report, "has a description") == WARN
    assert _outcome(report, "names an owner") == WARN
    assert _outcome(report, "contributes something") == WARN


def test_raising_register_hook_fails():
    def _boom(registry):
        raise RuntimeError("nope")

    plugin = SimplePlugin(
        PluginManifest(id="broken", display_name="Broken", version="1.0.0"),
        register=_boom)
    report = check_plugin(plugin)
    assert not report.ok
    assert _outcome(report, "registers") == FAIL


def test_tool_with_no_roles_fails():
    from forge_sage.tools import ToolKind, ToolSpec
    from forge_sage.policies import RiskClass

    spec = ToolSpec(name="unreachable", kind=ToolKind.READ,
                    risk=RiskClass.R0_READ_ONLY,
                    allowed_roles=frozenset(), description="nobody can call me")
    plugin = SimplePlugin(
        PluginManifest(id="roleless", display_name="R", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_sage_tool(spec, lambda p, a: {}))
    report = check_plugin(plugin)
    assert not report.ok
    assert _outcome(report, "sage tools well formed") == FAIL


def test_handlerless_tool_warns_but_conforms():
    from forge_sage.tools import ToolKind, ToolSpec
    from forge_sage.policies import Role, RiskClass

    spec = ToolSpec(name="planned_later", kind=ToolKind.WRITE,
                    risk=RiskClass.R1_LOW_COST_BASELINE,
                    allowed_roles=frozenset({Role.DESIGNER}),
                    description="declared, not implemented")
    plugin = SimplePlugin(
        PluginManifest(id="declaring", display_name="D", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_sage_tool(spec, None))
    report = check_plugin(plugin)
    assert report.ok
    assert _outcome(report, "sage tools well formed") == WARN


def test_unnamespaced_task_type_warns():
    plugin = SimplePlugin(
        PluginManifest(id="tasky", display_name="T", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_task_type(
            QueueTaskType(name="runthing", queue="symbolic",
                          handler=lambda t, p: p)))
    report = check_plugin(plugin)
    assert report.ok
    assert _outcome(report, "queue task types well formed") == WARN


def test_generic_table_names_warn():
    from sqlalchemy import Column, MetaData, String, Table

    md = MetaData()
    Table("observations", md, Column("id", String(64), primary_key=True))
    plugin = SimplePlugin(
        PluginManifest(id="squatter", display_name="S", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_persistence_metadata(md))
    report = check_plugin(plugin)
    assert report.ok
    assert _outcome(report, "persistence well formed") == WARN


def test_missing_ui_module_file_fails(tmp_path):
    plugin = SimplePlugin(
        PluginManifest(id="uiless", display_name="U", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_ui_module(tmp_path / "nope.js", "nope.js"))
    report = check_plugin(plugin)
    assert not report.ok
    assert _outcome(report, "ui modules resolvable") == FAIL


def test_empty_sage_pack_fails():
    from forge_sdk import SagePack

    plugin = SimplePlugin(
        PluginManifest(id="packless", display_name="P", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_sage_pack(
            SagePack(name="hollow", version="1", content="   ")))
    report = check_plugin(plugin)
    assert not report.ok
    assert _outcome(report, "sage packs well formed") == FAIL


def test_suite_with_uncallable_runner_fails():
    suite = SelftestSuite(capability="c", name="s-v1", version="1.0.0",
                         runner="not a function")
    plugin = SimplePlugin(
        PluginManifest(id="suiteless", display_name="S", version="1.0.0",
                       compatible_forge=">=0.4,<0.5"),
        register=lambda r: r.add_selftest_suite(suite))
    report = check_plugin(plugin)
    assert not report.ok
    assert _outcome(report, "selftest suites well formed") == FAIL


def test_cli_reports_when_nothing_matches(capsys):
    assert main(["definitely-not-installed"]) == 1
    out = capsys.readouterr().out
    assert "no installed plugin matched" in out
    assert "pip install" in out  # tells the author what to try


def test_cli_requires_a_target():
    with pytest.raises(SystemExit):
        main([])
