"""The SAGE MCP server (backlog S-5).

Run it over stdio with::

    pip install 'forge-platform[mcp]'
    DATABASE_URL=... python -m apps.mcp.server

The MCP SDK is an **optional** dependency, imported lazily inside
:func:`build_server` in the same shape the model gateway's ``AnthropicProvider``
established: this module imports cleanly without it, and starting the server
without it fails loud with an install hint rather than degrading to something
that half works.

Everything above the SDK boundary — the tool table, dispatch, resource reads,
prompt rendering — is plain Python and is exercised directly by the test
suite, which runs with no API key, no network, and no MCP SDK installed.

Trust posture (see also ``apps/mcp/__init__.py``):

* Every tool is statically bound to one ``(registry tool, role)`` pair; the
  client never picks a role, and prompt content can never add a tool.
* Writes route through ``sage_tools.call_tool``, so policy denials, the
  append-only audit, and the honest "not available in this phase" failure are
  identical to REST.
* **No admin action exists on this surface.**  ``apps/api/sage_admin.py`` is
  not imported anywhere in this package, and there is no tool for approve,
  reject, activate, resume, stop, hypothesis review, or reconcile.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping

from apps.mcp._core import McpError, McpTool, McpToolError
from apps.mcp.resources import (
    get_prompt,
    list_prompts_payload,
    list_resources_payload,
    read_resource,
)
from apps.mcp.tools_fabric import FABRIC_TOOLS
from apps.mcp.tools_research import RESEARCH_TOOLS

SERVER_NAME = "warpforge-sage"

#: The tool names architecture spec §13 describes for a *fully installed*
#: deployment — the platform's own tools plus the geometry and matter
#: plugins'.  It is documentation of the reference surface, not a permission
#: list: it enumerates plugin tool names because those domains lived in this
#: repository when it was written, so gating on it meant **no plugin written
#: afterwards could ever contribute an MCP tool**, and one that tried killed
#: the whole surface rather than being skipped.  What is actually enforced is
#: below: the platform owns exactly PLATFORM_TOOL_NAMES, and a plugin may
#: extend beyond that but never shadow it.
SPEC_TOOL_NAMES: frozenset[str] = frozenset({
    "warp_forge.metrics.list",
    "warp_forge.metrics.get",
    "warp_forge.experiments.create",
    "warp_forge.experiments.get",
    "warp_forge.experiments.results",
    "warp_forge.experiments.validations",
    "warp_forge.experiments.compare",
    "warp_forge.matter.configurations.create",
    "warp_forge.matter.configurations.mutate",
    "warp_forge.matter.configurations.simulate",
    "warp_forge.workers.capabilities",
    "warp_forge.research.programs.create",
    "warp_forge.research.hypotheses.create",
    "warp_forge.research.plans.create",
    "warp_forge.research.claims.create",
    "warp_forge.research.critiques.create",
    "warp_forge.research.run.step",
    "warp_forge.research.run.pause",
})

#: Platform tools, always present.  Domain tools arrive from installed
#: plugins (registry.add_mcp_tools), so the served surface depends on what
#: is installed — spec §13's full list needs the geometry and matter
#: plugins, which build_tools() checks for when they are present.
CORE_TOOLS: dict[str, McpTool] = {
    tool.name: tool for tool in (*FABRIC_TOOLS, *RESEARCH_TOOLS)
}


#: What the *platform* serves on its own, with no plugin installed. This is
#: the contract worth pinning at import: a rename or omission here is a
#: change to the platform's own surface.
PLATFORM_TOOL_NAMES: frozenset[str] = frozenset(CORE_TOOLS)


def build_tools() -> dict[str, McpTool]:
    """Platform tools, extended by every active plugin's contributions.

    The surface grows with what is installed — that is the point of the
    plugin architecture, and the MCP adapter is not an exception to it. Two
    invariants hold regardless of what is installed:

    * **A plugin cannot shadow a platform tool.** Rebinding
      ``warp_forge.research.run.step`` to a plugin's handler would let an
      installed domain redefine how the governed loop is driven; the
      platform's binding wins and the plugin's is refused.
    * **Nothing invents a tool at runtime.** Every tool is constructed by
      ``registry_tool()``, which refuses an unknown registry tool or a role
      the registry does not allow for it. That is what makes prompt content
      unable to add a tool — not a list of permitted names.

    A plugin whose tools fail to resolve is disabled and skipped by the
    registry rather than taking the surface down with it.
    """
    from apps.plugins.registry import get_registry

    tools = dict(CORE_TOOLS)
    for tool in get_registry().mcp_tools():
        if tool.name in PLATFORM_TOOL_NAMES:
            raise RuntimeError(
                f"a plugin tried to redefine the platform MCP tool "
                f"{tool.name!r}; platform bindings are not overridable")
        tools[tool.name] = tool
    return tools


def __getattr__(name):
    """``server.TOOLS`` stays available but is resolved lazily.

    Building it at import time forced the plugin registry — and through it
    the database engine — into existence before a caller had configured its
    environment.  Callers that want a snapshot use build_tools()."""
    if name == "TOOLS":
        return build_tools()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


class McpSdkUnavailable(RuntimeError):
    """The optional ``mcp`` SDK is not installed."""


# ------------------------------------------------------------------- dispatch

def list_tools_payload() -> list[dict]:
    """The MCP ``tools/list`` payload, in a stable order."""

    tools = build_tools()
    return [tools[name].describe() for name in sorted(tools)]


def dispatch_tool(name: str, arguments: Mapping | None = None) -> dict:
    """Execute one MCP tool call and return its JSON-safe result.

    Unknown names, malformed arguments, missing required arguments, policy
    denials, and unimplemented registry tools all raise
    :class:`~apps.mcp._core.McpToolError`; nothing is coerced or guessed.
    """

    tool = build_tools().get(name)
    if tool is None:
        raise McpToolError(
            f"unknown MCP tool {name!r}; this server exposes only "
            f"{sorted(build_tools())}")
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, Mapping):
        raise McpToolError(
            f"arguments for {name!r} must be an object, got "
            f"{type(arguments).__name__}")
    missing = [key for key in tool.required if key not in arguments]
    if missing:
        raise McpToolError(f"{name!r} is missing required arguments: {missing}")
    # The declared schema says additionalProperties: false, so say so out loud
    # rather than quietly ignoring injected keys.  The handler *also* projects
    # arguments down to what it declared, so an undeclared key is inert even if
    # a handler is called directly — belt and braces on the same boundary.
    undeclared = sorted(set(arguments) - set(tool.properties))
    if undeclared:
        raise McpToolError(
            f"{name!r} received undeclared arguments: {undeclared}; this "
            f"server accepts only {sorted(tool.properties)}")
    return tool.handler(dict(arguments))


def _json(payload: object) -> str:
    return json.dumps(payload, indent=2, sort_keys=True, default=str)


def _error_text(exc: McpError) -> str:
    body: dict = {"error": str(exc)}
    if exc.payload:
        body["detail"] = exc.payload
    return _json(body)


# ---------------------------------------------------------------- SDK binding

def _load_sdk():
    """Import the optional MCP SDK, or fail loud with an install hint."""

    try:
        import mcp.types as types  # noqa: PLC0415 — optional dep, lazy
        from mcp.server import Server  # noqa: PLC0415
    except ModuleNotFoundError as exc:
        raise McpSdkUnavailable(
            "the SAGE MCP server requires the optional 'mcp' SDK; install it "
            "with: pip install 'forge-platform[mcp]'") from exc
    return types, Server


def build_server():
    """Construct the MCP ``Server`` with every handler wired to this module.

    The handlers are thin: they translate MCP's transport types to and from
    the plain functions above, which hold all the behaviour.
    """

    types, Server = _load_sdk()
    server = Server(SERVER_NAME)

    @server.list_tools()
    async def _list_tools() -> list:
        return [types.Tool(name=t["name"], description=t["description"],
                           inputSchema=t["inputSchema"])
                for t in list_tools_payload()]

    @server.call_tool()
    async def _call_tool(name: str, arguments: dict | None) -> list:
        try:
            result = dispatch_tool(name, arguments)
        except McpError as exc:
            # Fail loud and visibly: the client sees the reason (including the
            # full auditable policy decision) rather than an empty result.
            raise ValueError(_error_text(exc)) from exc
        return [types.TextContent(type="text", text=_json(result))]

    @server.list_resource_templates()
    async def _list_resource_templates() -> list:
        return [types.ResourceTemplate(
            uriTemplate=r["uriTemplate"], name=r["name"],
            description=r["description"], mimeType=r["mimeType"])
            for r in list_resources_payload()]

    @server.list_resources()
    async def _list_resources() -> list:
        # Every SAGE resource is parameterized by an id, so the concrete list
        # is empty by construction; the templates above are the real surface.
        return []

    @server.read_resource()
    async def _read_resource(uri) -> str:
        try:
            return _json(read_resource(str(uri)))
        except McpError as exc:
            raise ValueError(_error_text(exc)) from exc

    @server.list_prompts()
    async def _list_prompts() -> list:
        return [types.Prompt(
            name=p["name"], description=p["description"],
            arguments=[types.PromptArgument(**a) for a in p["arguments"]])
            for p in list_prompts_payload()]

    @server.get_prompt()
    async def _get_prompt(name: str, arguments: dict | None):
        try:
            rendered = get_prompt(name, arguments)
        except McpError as exc:
            raise ValueError(_error_text(exc)) from exc
        return types.GetPromptResult(
            description=rendered["description"],
            messages=[types.PromptMessage(
                role=m["role"],
                content=types.TextContent(type="text", text=m["content"]["text"]))
                for m in rendered["messages"]])

    return server


async def serve() -> None:
    """Serve MCP over stdio until the client disconnects."""

    server = build_server()  # raises McpSdkUnavailable with an install hint

    from mcp.server.stdio import stdio_server  # noqa: PLC0415 — optional dep

    async with stdio_server() as (read_stream, write_stream):
        await server.run(read_stream, write_stream,
                         server.create_initialization_options())


def main() -> None:
    asyncio.run(serve())


if __name__ == "__main__":  # pragma: no cover — process entry point
    main()
