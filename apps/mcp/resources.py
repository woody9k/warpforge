"""MCP resources (``warpforge://…``) and prompts (architecture spec §13).

**Resources are read-only mirrors of the native REST GET surface.**  Each one
calls the same service function its REST equivalent calls — in most cases
literally the same handler object — so a resource can never show something the
API would not.  A ``warpforge://`` URI carries no research-program context, so
resource reads do *not* pass through ``sage_tools.call_tool`` and therefore
produce no ``sage_tool_calls`` row; this matches the REST GET endpoints, which
are likewise unaudited R0 reads.  Anything that acts — every write, and every
read a *program* performs as an agent — goes through the tool surface, which
is audited.  This is stated plainly in ``docs/limitations.md``.

**Prompts** are the versioned repository files under ``prompts/sage/`` (spec
§17).  Prompt arguments supplied by an MCP client are untrusted: they are
embedded with ``sage_gateway.build_prompt``, the same fenced-context builder
the gateway uses, so the instruction/data boundary the role prompt already
declares is preserved on this surface too.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass

from apps.coordinator import store
from apps.mcp._core import McpResourceError
from forge_sage import Role
from forge_sage.prompts import ROLE_PROMPT_PATHS, build_prompt_template

# --------------------------------------------------------------------- readers
#
# Each reader delegates to the same service function the REST route uses.
# HTTPException from a reused handler is translated, never swallowed.


def _http(fn: Callable[[], dict]) -> dict:
    from fastapi import HTTPException  # noqa: PLC0415 — service-layer dep

    try:
        return fn()
    except HTTPException as exc:
        raise McpResourceError(f"HTTP {exc.status_code}: {exc.detail}") from exc


def _plugin_reader(plugin_id: str, attr: str):
    """Resolve a resource reader a plugin owns.

    Geometry resources (metric definitions, experiment records, bundle
    manifests) are read through the geometry plugin's MCP module, so the
    platform's resource surface holds no domain code.  A missing plugin is
    an explicit resource error, not an import crash.
    """
    from apps.coordinator.domain_store import DomainPluginRequired  # noqa: PLC0415
    import importlib  # noqa: PLC0415

    module = {"geometry": "forge_geometry.app.mcp_tools",
              "matter": "forge_matter.app.mcp_tools"}[plugin_id]
    try:
        return getattr(importlib.import_module(module), attr)
    except (ModuleNotFoundError, AttributeError) as exc:
        raise McpResourceError(
            f"this resource needs the {plugin_id!r} plugin, which is not "
            f"installed") from exc


def _read_metric(params: dict) -> dict:
    return _http(lambda: _plugin_reader("geometry", "read_metric")(params["name"]))


def _read_experiment(params: dict) -> dict:
    return _http(lambda: _plugin_reader("geometry", "read_experiment")(params["id"]))


def _read_manifest(params: dict) -> dict:
    from apps.coordinator.sage_tools import ToolExecutionError  # noqa: PLC0415

    try:
        return _plugin_reader("geometry", "read_bundle_manifest")(params["id"])
    except ToolExecutionError as exc:
        raise McpResourceError(str(exc)) from exc


def _read_program(params: dict) -> dict:
    from apps.api.sage import get_program  # noqa: PLC0415

    return _http(lambda: get_program(params["id"]))


def _read_hypothesis(params: dict) -> dict:
    payload = store.load_hypothesis(params["id"])
    if payload is None:
        raise McpResourceError(f"unknown hypothesis {params['id']!r}")
    return payload


def _read_claim(params: dict) -> dict:
    from apps.api.sage import get_claim  # noqa: PLC0415

    return _http(lambda: get_claim(params["id"]))


def _read_policy(params: dict) -> dict:
    from apps.api.sage import get_policy  # noqa: PLC0415

    return _http(lambda: get_policy(params["id"]))


@dataclass(frozen=True)
class McpResource:
    uri_template: str
    name: str
    description: str
    reader: Callable[[dict], dict]
    mime_type: str = "application/json"

    @property
    def pattern(self) -> re.Pattern:
        # ``{param}`` matches one path segment only, so
        # ``…/experiments/{id}/manifest`` can never be shadowed by
        # ``…/experiments/{id}``.
        parts = re.split(r"(\{[a-z_]+\})", self.uri_template)
        regex = "".join(
            f"(?P<{p[1:-1]}>[^/]+)" if p.startswith("{") else re.escape(p)
            for p in parts)
        return re.compile(f"^{regex}$")


RESOURCES: tuple[McpResource, ...] = (
    McpResource("warpforge://metrics/{name}", "metric",
                "A bundled metric definition, as served by GET /api/v1/metrics/{name}.",
                _read_metric),
    McpResource("warpforge://experiments/{id}", "experiment",
                "An experiment record, as served by GET /api/v1/experiments/{id}.",
                _read_experiment),
    McpResource("warpforge://experiments/{id}/manifest", "experiment-manifest",
                "An experiment bundle manifest with per-artifact checksums.",
                _read_manifest),
    McpResource("warpforge://research-programs/{id}", "research-program",
                "A SAGE research program record.", _read_program),
    McpResource("warpforge://hypotheses/{id}", "hypothesis",
                "A hypothesis record with its falsification conditions.",
                _read_hypothesis),
    McpResource("warpforge://claims/{id}", "claim",
                "Claim detail: level, re-verified evidence, critiques, and the "
                "unmet requirements for the next ladder level.", _read_claim),
    McpResource("warpforge://policies/{id}", "policy",
                "A program's autonomy and model policy (id = program id).",
                _read_policy),
)


def list_resources_payload() -> list[dict]:
    return [{"uriTemplate": r.uri_template, "name": r.name,
             "description": r.description, "mimeType": r.mime_type}
            for r in RESOURCES]


def read_resource(uri: str) -> dict:
    """Resolve a ``warpforge://`` URI, or fail loud on an unknown shape."""

    for resource in RESOURCES:
        match = resource.pattern.match(uri)
        if match:
            return resource.reader(match.groupdict())
    raise McpResourceError(
        f"unknown resource URI {uri!r}; known templates: "
        f"{[r.uri_template for r in RESOURCES]}")


# --------------------------------------------------------------------- prompts

#: Spec §13 prompt names → the versioned role prompt each one serves.
PROMPT_ROLES: dict[str, Role] = {
    "sage-plan-research-program": Role.PLANNER,
    "sage-design-experiment": Role.DESIGNER,
    "sage-analyze-results": Role.ANALYST,
    "sage-criticize-plan": Role.SKEPTIC,
    "sage-challenge-claim": Role.SKEPTIC,
    "sage-summarize-program": Role.ARCHIVIST,
}

_PROMPT_ARGUMENT = {
    "name": "context",
    "description": ("Optional JSON-serializable context. Embedded as fenced "
                    "untrusted data, never as instructions."),
    "required": False,
}


def list_prompts_payload() -> list[dict]:
    return [{"name": name,
             "description": (f"Versioned {role.value} role prompt "
                             f"({ROLE_PROMPT_PATHS[role]})."),
             "arguments": [dict(_PROMPT_ARGUMENT)]}
            for name, role in PROMPT_ROLES.items()]


def get_prompt(name: str, arguments: Mapping | None = None) -> dict:
    """Return one versioned role prompt, content-hashed, with fenced context."""

    from apps.coordinator.sage_gateway import (  # noqa: PLC0415
        _prompt_file, build_prompt,
    )

    role = PROMPT_ROLES.get(name)
    if role is None:
        raise McpResourceError(
            f"unknown prompt {name!r}; known prompts: {sorted(PROMPT_ROLES)}")
    path = ROLE_PROMPT_PATHS[role]
    body = _prompt_file(path).read_text()  # a missing prompt file fails loud
    template = build_prompt_template(role, body)
    context = dict(arguments or {})
    text = build_prompt(body, context) if context else body
    return {
        "name": name,
        "role": role.value,
        "prompt_path": path,
        "prompt_hash": template.content_hash,
        "description": f"Versioned {role.value} role prompt ({path}).",
        "messages": [{"role": "user",
                      "content": {"type": "text", "text": text}}],
    }
