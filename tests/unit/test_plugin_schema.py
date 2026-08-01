"""Plugin schema belongs in the plugin's own migration branch (backlog P-5).

The platform's Alembic chain still creates geometry's and matter's tables.
That is not laziness: migration history is **append-only**, and rewriting
those revisions to move the tables would strand every deployment that has
already run them. They are grandfathered below, by name.

What this test holds is the line going forward — that no *new* domain table
appears in the platform's chain. A plugin that needs a table ships a branch
(``registry.add_migrations``); the platform's chain is for the platform's
own tables and the two domains that predate the split.
"""

from __future__ import annotations

import ast
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MIGRATIONS = REPO / "apps" / "migrations" / "versions"

#: Tables in the platform's chain that a *plugin* owns, created before the
#: domains were extracted. Nothing may be added here — a new plugin table
#: goes in that plugin's own branch. Removing one means rewriting history,
#: which is worse than the inconsistency.
GRANDFATHERED_PLUGIN_TABLES = {
    # geometry
    "experiments", "metrics", "computation_results", "validation_results",
    "candidate_scores",
    # matter
    "matter_configurations", "matter_analyses",
}

#: Tables the platform itself owns.  ``platform_settings`` holds operator
#: choices that belong to the *deployment* rather than to any entity — the
#: active model provider is the first — so it is core by definition: a plugin
#: has no business owning what the platform is configured to run on.
CORE_TABLE_PREFIXES = ("sage_", "fabric_", "auth_", "workers", "alembic_",
                       "platform_settings")


def _created_tables() -> set[str]:
    """Every table name passed to ``op.create_table`` in the core chain."""
    names = set()
    for path in sorted(MIGRATIONS.glob("*.py")):
        for node in ast.walk(ast.parse(path.read_text())):
            if (isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "create_table"
                    and node.args
                    and isinstance(node.args[0], ast.Constant)):
                names.add(node.args[0].value)
    return names


def test_the_core_chain_gains_no_new_plugin_tables():
    created = _created_tables()
    core = {t for t in created
            if t.startswith(CORE_TABLE_PREFIXES) or t in ("workers",)}
    unexplained = created - core - GRANDFATHERED_PLUGIN_TABLES
    assert not unexplained, (
        f"the platform's migration chain creates {sorted(unexplained)}, which "
        f"no core prefix explains. If a plugin owns these, ship them in that "
        f"plugin's own branch (registry.add_migrations) — the platform's "
        f"chain must not carry a domain's schema.")


def test_every_grandfathered_table_is_still_there():
    """A stale exemption is a hole the contract no longer covers."""
    created = _created_tables()
    stale = GRANDFATHERED_PLUGIN_TABLES - created
    assert not stale, (
        f"{sorted(stale)} are exempted but no longer created here — drop them "
        f"from GRANDFATHERED_PLUGIN_TABLES so the contract tightens.")
