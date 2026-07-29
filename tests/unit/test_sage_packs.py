"""SAGE domain packs (platform-split Phase 2, risk R6).

Packs are plugin-contributed expertise composed into the role prompt's
instruction half. Under test: composition order (role rules first, packs
before the untrusted-context fence), role filtering, hash provenance
covering pack content, disabled plugins contributing nothing, and the role
prompts themselves staying free of domain vocabulary now that it lives in
the packs.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from forge_sage import Role

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _clean_registry():
    from apps.plugins.registry import reset_registry
    reset_registry()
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
    assert "Domain expertise — geometry pack" in instructions
    assert "Domain expertise — matter pack" in instructions
    # packs come after the role's own rules and never inside the fenced context
    assert instructions.index("Your boundaries") < instructions.index("geometry pack")
    assert "Domain expertise" not in context
    assert prompt_hash


def test_prompt_hash_covers_pack_content():
    from forge_sage.prompts import build_prompt_template

    role_only = build_prompt_template(
        Role.PLANNER, (REPO / "prompts/sage/planner.md").read_text()).content_hash
    _, _, with_packs = _compose(Role.PLANNER)
    assert with_packs != role_only


def test_disabled_plugin_pack_not_composed(monkeypatch):
    from apps.plugins import registry as plug

    monkeypatch.setenv("FORGE_PLUGINS_DISABLE", "matter")
    plug.reset_registry()
    _, prompt, disabled_hash = _compose(Role.DESIGNER)
    assert "matter pack" not in prompt
    assert "geometry pack" in prompt

    monkeypatch.delenv("FORGE_PLUGINS_DISABLE")
    plug.reset_registry()
    _, prompt_all, full_hash = _compose(Role.DESIGNER)
    assert "matter pack" in prompt_all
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
    for md in (REPO / "prompts" / "sage").glob("*.md"):
        text = md.read_text().lower()
        for term in domain_terms:
            assert term not in text, f"{md.name} still says {term!r}"


def test_pack_files_carry_the_domain_vocabulary():
    geometry = (REPO / "prompts/sage/packs/geometry.md").read_text().lower()
    matter = (REPO / "prompts/sage/packs/matter.md").read_text().lower()
    assert "metric" in geometry and "energy condition" in geometry
    assert "mutation" in matter and "casimir" in matter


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
