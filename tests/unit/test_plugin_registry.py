"""Plugin manifest + registry contract tests (platform-split Phase 2).

The load-bearing requirement is failure isolation: a faulty or incompatible
plugin is disabled and reported, and never prevents the platform (or other
plugins) from coming up.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from forge_sdk import PluginManifest, PluginRegistry


def manifest(**over) -> PluginManifest:
    base = dict(id="test-plugin", display_name="Test Plugin", version="1.0.0")
    base.update(over)
    return PluginManifest(**base)


class FakePlugin:
    def __init__(self, mani, register=None):
        self.manifest = mani
        self._register = register

    def register(self, registry):
        if self._register is not None:
            self._register(registry)


class FakeEntryPoint:
    def __init__(self, name, plugin=None, error=None):
        self.name = name
        self._plugin = plugin
        self._error = error

    def load(self):
        if self._error is not None:
            raise self._error
        return self._plugin


# ----------------------------------------------------------------- manifest

def test_minimal_manifest_valid():
    m = manifest()
    assert m.id == "test-plugin"
    assert m.is_compatible_with("0.4.0")


@pytest.mark.parametrize("bad_id", ["Test", "1abc", "has_underscore", "has space", ""])
def test_bad_plugin_id_rejected(bad_id):
    with pytest.raises(ValidationError):
        manifest(id=bad_id)


def test_bad_version_rejected():
    with pytest.raises(ValidationError):
        manifest(version="not-a-version")


def test_bad_specifier_rejected():
    with pytest.raises(ValidationError):
        manifest(compatible_forge="approximately 4")


@pytest.mark.parametrize("spec,version,ok", [
    (">=0.4,<0.5", "0.4.0", True),
    (">=0.4,<0.5", "0.5.0", False),
    (">=0.4,<0.5", "0.4.9.dev1", True),  # prereleases of in-range versions count
    ("", "99.0", True),                   # empty = no constraint
])
def test_compatibility_ranges(spec, version, ok):
    assert manifest(compatible_forge=spec).is_compatible_with(version) is ok


# ----------------------------------------------------------------- registry

def test_register_active_plugin_and_router():
    reg = PluginRegistry(forge_version="0.4.0")
    rec = reg.register_plugin(FakePlugin(
        manifest(), register=lambda r: r.add_api_router("router-object")))
    assert rec.status == "active"
    assert reg.api_routers() == ["router-object"]
    assert rec.contributions == {"api_routers": 1}


def test_incompatible_plugin_disabled_without_running_hook():
    ran = []
    reg = PluginRegistry(forge_version="0.5.0")
    rec = reg.register_plugin(FakePlugin(
        manifest(compatible_forge=">=0.4,<0.5"),
        register=lambda r: ran.append(True)))
    assert rec.status == "disabled"
    assert "requires Forge" in rec.error
    assert ran == []


def test_register_hook_failure_is_isolated():
    reg = PluginRegistry(forge_version="0.4.0")

    def boom(r):
        r.add_api_router("half-registered")
        raise RuntimeError("plugin blew up")

    bad = reg.register_plugin(FakePlugin(manifest(id="bad-plugin"), register=boom))
    good = reg.register_plugin(FakePlugin(
        manifest(id="good-plugin"),
        register=lambda r: r.add_api_router("good-router")))

    assert bad.status == "disabled"
    assert "plugin blew up" in bad.error
    assert good.status == "active"
    # the failed plugin's partial contributions must not leak into the app
    assert reg.api_routers() == ["good-router"]


def test_invalid_manifest_disabled_under_fallback_id():
    reg = PluginRegistry(forge_version="0.4.0")
    rec = reg.register_plugin(FakePlugin({"id": "Bad Id", "version": "x"}),
                              fallback_id="ep-name")
    assert rec.status == "disabled"
    assert rec.plugin_id == "ep-name"
    assert "invalid manifest" in rec.error


def test_duplicate_id_rejected():
    reg = PluginRegistry(forge_version="0.4.0")
    assert reg.register_plugin(FakePlugin(manifest())).status == "active"
    dup = reg.register_plugin(FakePlugin(manifest()))
    assert dup.status == "disabled"
    assert "duplicate" in dup.error


def test_operator_disable_env(monkeypatch):
    monkeypatch.setenv("FORGE_PLUGINS_DISABLE", "test-plugin, other")
    reg = PluginRegistry(forge_version="0.4.0")
    rec = reg.register_plugin(FakePlugin(manifest()))
    assert rec.status == "disabled"
    assert "FORGE_PLUGINS_DISABLE" in rec.error


def test_requirement_chain_cascades():
    reg = PluginRegistry(forge_version="0.4.0")
    reg.register_plugin(FakePlugin(
        manifest(id="base-plugin", compatible_forge=">=9000")))  # disabled
    reg.register_plugin(FakePlugin(
        manifest(id="mid-plugin", requires=["base-plugin"]),
        register=lambda r: r.add_api_router("mid-router")))
    reg.register_plugin(FakePlugin(
        manifest(id="leaf-plugin", requires=["mid-plugin"])))
    reg.register_plugin(FakePlugin(manifest(id="independent-plugin")))
    reg.finalize()

    status = {r.plugin_id: r.status for r in reg.records()}
    assert status == {"base-plugin": "disabled", "mid-plugin": "disabled",
                      "leaf-plugin": "disabled", "independent-plugin": "active"}
    assert reg.api_routers() == []  # disabled mid-plugin's router withdrawn


def test_missing_requirement_disables():
    reg = PluginRegistry(forge_version="0.4.0")
    reg.register_plugin(FakePlugin(manifest(requires=["never-installed"])))
    reg.finalize()
    (rec,) = reg.records()
    assert rec.status == "disabled"
    assert "never-installed" in rec.error


def test_discover_isolates_entry_point_load_failure():
    reg = PluginRegistry(forge_version="0.4.0")
    reg.discover(entry_points=[
        FakeEntryPoint("broken-dist", error=ImportError("no module named nope")),
        FakeEntryPoint("ok", plugin=FakePlugin(manifest(id="ok-plugin"))),
    ])
    status = {r.plugin_id: (r.status, r.error) for r in reg.records()}
    assert status["ok-plugin"] == ("active", None)
    assert status["broken-dist"][0] == "disabled"
    assert "failed to load" in status["broken-dist"][1]


def test_router_registration_outside_hook_rejected():
    reg = PluginRegistry(forge_version="0.4.0")
    with pytest.raises(RuntimeError, match="register\\(\\) hook"):
        reg.add_api_router("rogue-router")


def test_report_shape():
    """The Admin/health view: manifest claims beside what actually happened."""
    reg = PluginRegistry(forge_version="0.4.0")
    reg.register_plugin(FakePlugin(manifest(
        description="a test plugin", owner="lab@example.org",
        safety_policies=["never does anything"])))
    (row,) = reg.report()
    assert row == {
        "id": "test-plugin", "status": "active", "version": "1.0.0",
        "display_name": "Test Plugin", "description": "a test plugin",
        "owner": "lab@example.org", "compatible_forge": "",
        "requires": [], "permissions": [], "capabilities": [],
        "safety_policies": ["never does anything"],
        "error": None, "contributions": {},
    }


def test_report_survives_a_manifest_that_never_validated():
    """A plugin disabled before its manifest parsed has no claims to show;
    the row must still render rather than throwing in the Admin page."""
    reg = PluginRegistry(forge_version="0.4.0")
    reg.register_plugin(FakePlugin({"id": "Bad Id"}), fallback_id="ep-name")
    (row,) = reg.report()
    assert row["id"] == "ep-name" and row["status"] == "disabled"
    assert row["version"] is None and row["capabilities"] == []
    assert "invalid manifest" in row["error"]
