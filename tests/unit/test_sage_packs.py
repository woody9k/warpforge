"""SAGE domain packs (platform-split Phase 2, risk R6).

Packs are plugin-contributed expertise composed into the role prompt's
instruction half. Under test: composition order (role rules first, packs
before the untrusted-context fence), role filtering, hash provenance
covering pack content, disabled plugins contributing nothing, and the role
prompts themselves staying free of domain vocabulary now that it lives in
the packs.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from forge_sage import Role

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "tests"))


@pytest.fixture(autouse=True)
def _widget_plugin(monkeypatch):
    """Compose against the synthetic plugin: the platform's pack contract
    must hold with no domain plugin in this repository."""
    import plugin_fixture
    from apps.plugins.registry import reset_registry

    plugin_fixture.install(monkeypatch, plugin_fixture.sample_plugin())
    yield
    reset_registry()


def _compose(role):
    from apps.coordinator.sage_gateway import _compose_prompt
    return _compose_prompt(role, {"probe": "ctx"})


def test_packs_compose_into_instruction_half():
    from apps.coordinator.sage_gateway import split_prompt

    path, prompt, prompt_hash = _compose(Role.DESIGNER)
    assert path == "prompts/sage/designer.md"
    instructions, context = split_prompt(prompt)
    assert "Domain expertise — widget pack" in instructions
    # packs come after the role's own rules and never inside the fenced context
    assert instructions.index("Your boundaries") < instructions.index("widget pack")
    assert "Domain expertise" not in context
    assert prompt_hash


def test_prompt_hash_covers_pack_content():
    from forge_sage.prompts import build_prompt_template

    from apps.coordinator.sage_gateway import _prompt_file

    role_only = build_prompt_template(
        Role.PLANNER,
        _prompt_file("prompts/sage/planner.md").read_text()).content_hash
    _, _, with_packs = _compose(Role.PLANNER)
    assert with_packs != role_only


def test_disabled_plugin_pack_not_composed(monkeypatch):
    from apps.plugins import registry as plug

    _, prompt_all, full_hash = _compose(Role.DESIGNER)
    assert "widget pack" in prompt_all

    monkeypatch.setenv("FORGE_PLUGINS_DISABLE", "widget")
    plug.reset_registry()
    _, prompt, disabled_hash = _compose(Role.DESIGNER)
    assert "widget pack" not in prompt
    assert disabled_hash != full_hash  # pack set is part of provenance


def test_quorum_seats_share_one_composition():
    a = _compose(Role.SKEPTIC)
    b = _compose(Role.SKEPTIC)
    assert a == b


def test_role_prompts_are_domain_neutral():
    """Domain vocabulary lives in packs now; the role prompts must stay
    clean or the boundary quietly erodes.  'Warp Forge' (the product name)
    is allowed; physics vocabulary is not."""
    domain_terms = ("metric", "matter", "casimir", "energy condition",
                    "mutation", "spacetime", "exotic")
    for md in (REPO / "apps" / "prompts" / "sage").glob("*.md"):
        text = md.read_text().lower()
        for term in domain_terms:
            assert term not in text, f"{md.name} still says {term!r}"


def test_pack_content_reaches_the_prompt_verbatim():
    """Whatever a plugin puts in its pack is what the role sees — the
    platform composes, it does not edit."""
    import plugin_fixture

    _, prompt, _ = _compose(Role.PLANNER)
    assert plugin_fixture.PACK.content.strip() in prompt


def test_pack_name_collision_disables_second_plugin():
    from forge_sdk import PluginManifest, PluginRegistry, SagePack, SimplePlugin

    def _plugin(pid):
        return SimplePlugin(
            PluginManifest(id=pid, display_name=pid, version="1.0.0"),
            register=lambda r: r.add_sage_pack(
                SagePack(name="same-pack", version="1", content="text")))

    reg = PluginRegistry(forge_version="0.4.0")
    assert reg.register_plugin(_plugin("first-plugin")).status == "active"
    second = reg.register_plugin(_plugin("second-plugin"))
    assert second.status == "disabled"
    assert "already contributed" in second.error
