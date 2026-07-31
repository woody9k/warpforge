"""Contracts the single-page app has to keep (source-shape checks).

The SPA had no automated coverage at all, and two bugs shipped through that
gap on the same day — both of them variants of *"the markup arrives later
than the code that wires it"*, which is the defining hazard of a shell whose
sections come from installed plugins:

1. **Plugin tab strips stopped responding to clicks.** The shell bound
   handlers with ``querySelectorAll(".tabstrip …").forEach(addEventListener)``
   at load time. That was correct while the markup lived in ``index.html``;
   when plugin UI modules started injecting their own sections (2026-07-29)
   every plugin tab strip silently lost its handler. Tabs rendered, looked
   inactive, and did nothing.
2. **Experiments was empty after a fresh login.** Plugin modules were fetched
   only in ``boot.js``'s startup path, which returns early at the login gate.
   Logging in called ``ForgeUI.boot()`` without them, so the shell booted with
   no plugin sections — and a reload "fixed" it, which is how it survived.

These are *source-shape* assertions, deliberately. They cannot prove the app
works; only driving a browser does that, and the project's own rule is that a
DOM assertion is not a rendering assertion. What they do is make these two
specific regressions impossible to reintroduce silently.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[2] / "apps" / "web" / "static"
SHELL = STATIC / "js" / "shell.js"
BOOT = STATIC / "js" / "boot.js"


@pytest.fixture(scope="module")
def shell() -> str:
    return SHELL.read_text()


@pytest.fixture(scope="module")
def boot() -> str:
    return BOOT.read_text()


def test_tab_strip_clicks_are_delegated(shell):
    """Tab strips arrive with their plugin, after this code has run.

    Binding per button at load time works only for strips already in the
    document — which, since the plugin UI split, is just Admin.
    """
    assert re.search(r'document\.addEventListener\(\s*["\']click["\']', shell), (
        "no delegated click handler; plugin-injected tab strips will be dead")
    forEach_binding = re.search(
        r'querySelectorAll\(\s*["\'][^"\']*\.tabstrip[^"\']*["\']\s*\)'
        r'\s*\.forEach', shell)
    assert not forEach_binding, (
        "tab strips are bound per button at load time again — plugin sections "
        "are injected after this file runs, so those handlers cover only the "
        "strips already in index.html")


def test_both_entry_paths_load_plugin_modules(shell, boot):
    """There are two ways into a booted app and both must load plugins.

    A page load with a valid session goes through boot.js; a login goes
    through the gate's submit handler. Whichever one forgets produces a shell
    with nothing under Experiments.
    """
    assert "loadPluginModules" in shell, "the loader must be shared, not inlined"
    assert boot.count("loadPluginModules(") >= 1, "boot path does not load plugins"

    login_handler = shell[shell.index("function wireAuth"):]
    login_handler = login_handler[:login_handler.index("document.getElementById(\"signout\")")]
    assert "loadPluginModules(" in login_handler, (
        "the login path boots the shell without loading plugin UI modules; "
        "Experiments will be empty until the user reloads")
    assert login_handler.index("loadPluginModules(") < login_handler.index("ForgeUI.boot()"), (
        "plugin modules must load before boot, or the router runs with no "
        "sections registered")


def test_loading_plugin_modules_is_idempotent(shell):
    """Both paths can run in one page life (log out, log back in)."""
    loader = shell[shell.index("async function loadPluginModules"):]
    loader = loader[:loader.index("\nfunction ")]
    assert "_pluginModulesLoaded" in loader, "no guard against loading twice"


def test_the_login_gate_hides_explicitly(shell):
    """`.hidden` is declared before `.login-gate` in style.css and both are
    one class, so source order decided which won: hiding the gate changed its
    class list and nothing on screen. Only a screenshot showed it."""
    css = (STATIC / "style.css").read_text()
    assert ".login-gate.hidden" in css, (
        "the gate relies on .hidden winning over .login-gate by source order")
