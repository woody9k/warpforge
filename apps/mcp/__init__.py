"""SAGE MCP adapter (backlog S-5).

MCP is an *adapter*, not a second source of truth (architecture spec §5.4).
Every tool here routes through the same service-layer choke points the native
REST surface uses — ``apps.coordinator.sage_tools.call_tool`` for anything in
the closed tool registry, and the very same handler functions
``apps/api/sage.py`` exposes for the two research operations that have no
registry tool.  There is no MCP-private policy, evidence, promotion, or
idempotency path to weaken.

**MCP identity is research identity, never admin identity.**  Nothing in this
package imports or reaches ``apps/api/sage_admin.py``: no approve, no reject,
no activate/pause/resume/stop of a program, no hypothesis review, no
reconcile.  A model driving MCP cannot approve its own work.
"""
