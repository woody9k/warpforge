"""Fabric-side MCP tools (architecture spec §13).

The spec exposes exactly one fabric capability on MCP: reading worker
capability tags.  Nothing that administers the fabric — enrollment approval,
certificate issuance, lifecycle control, job dispatch — is reachable from
here, and no such tool exists in the SAGE registry to bind to.
"""

from __future__ import annotations

from apps.mcp._core import McpTool, registry_tool
from forge_sage import Role

FABRIC_TOOLS: tuple[McpTool, ...] = (
    registry_tool(
        "warp_forge.workers.capabilities",
        tool_name="list_worker_capabilities", role=Role.ANALYST,
        title="List worker capability tags",
        description=("List the capability tags advertised per enrolled worker "
                     "host.  Read-only: worker administration is not on this "
                     "surface."),
    ),
)
