"""Shared plumbing for the MCP adapter: tool binding, argument projection,
ledger-first reservation, and error mapping.

Three properties are enforced here, once, for every MCP tool:

1. **Static binding.**  An MCP tool name is bound at import time to exactly
   one ``(registry tool, role)`` pair.  A client never chooses its role, so
   the registry's per-role allowlist keeps its meaning on this surface; a
   binding naming an unknown tool, or a role that tool does not permit, is a
   programming error that fails at import.
2. **Argument projection.**  Only the keys a tool *declares* are forwarded to
   the service layer.  Injected extras (``role``, ``tool_name``,
   ``hypothesis_id``, ``child_id``, …) are dropped before dispatch, so hostile
   arguments cannot widen a call or steer a reserved id.
3. **Reserve-first idempotency.**  A write that creates an artifact reserves
   the id in the existing ledger (``store.record_idempotent``) *before* the
   side effect, exactly as ``apps/api/sage.py`` does — same helper, same
   semantics: duplicates replay, a crashed attempt completes under its
   reserved id.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from apps.coordinator import store
from apps.coordinator.sage_policy import PolicyDenied
from apps.coordinator.sage_tools import ToolExecutionError, call_tool
from forge_domain.entities import new_id
from forge_sage import ResearchProgram, Role
from forge_sage.tools import TOOL_REGISTRY


class McpError(RuntimeError):
    """Base class for every failure this adapter reports to an MCP client.

    ``payload`` carries the structured detail (e.g. the full auditable policy
    decision) so an MCP error is as informative as the REST 403 body.
    """

    def __init__(self, message: str, *, payload: Mapping | None = None) -> None:
        super().__init__(message)
        self.payload: dict = dict(payload or {})


class McpToolError(McpError):
    """A tool call failed: unknown tool, bad arguments, denial, or execution."""


class McpResourceError(McpError):
    """A resource/prompt could not be read."""


#: Reusable JSON-schema fragments for arguments every bound tool shares.
PROGRAM_ID_PROPERTY = {
    "type": "string",
    "description": "Research program id providing the policy and audit context.",
}
IDEMPOTENCY_PROPERTY = {
    "type": "string",
    "description": ("Caller-chosen idempotency key, scoped to the program. "
                    "Reserved in the ledger before any side effect; a repeat "
                    "key replays the original object."),
}


@dataclass(frozen=True)
class Reservation:
    """How a write tool reserves the id of the artifact it is about to create.

    ``argument`` is the ``call_tool`` argument that carries the reserved id
    (the service-layer impls already accept caller-reserved ids); ``loader``
    is the replay lookup used when a duplicate key resolves to a finished
    object.
    """

    argument: str
    object_type: str
    result_key: str
    loader: Callable[[str], dict | None]


@dataclass(frozen=True)
class McpTool:
    """One MCP tool: its declared schema and the single service call behind it."""

    name: str
    title: str
    description: str
    properties: dict
    required: tuple[str, ...]
    handler: Callable[[dict], dict]
    #: The registry tool + role this name is statically bound to.  ``None``
    #: only for the two research-surface operations (program creation, run
    #: step) that have no registry tool and route through the REST handlers.
    tool_name: str | None = None
    role: Role | None = None

    def input_schema(self) -> dict:
        return {
            "type": "object",
            "properties": dict(self.properties),
            "required": list(self.required),
            "additionalProperties": False,
        }

    def describe(self) -> dict:
        return {"name": self.name, "title": self.title,
                "description": self.description,
                "inputSchema": self.input_schema()}


def project(raw: Mapping, declared: Mapping) -> dict:
    """Return only the declared keys of ``raw`` — undeclared input is dropped.

    This is the allowlist that keeps injected arguments inert: a client can
    send anything, but only what the tool declares ever reaches the service
    layer.
    """

    return {k: raw[k] for k in declared if k in raw and raw[k] is not None}


def require_str(raw: Mapping, key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise McpToolError(f"argument {key!r} is required and must be a non-empty string")
    return value


def load_program(raw: Mapping) -> ResearchProgram:
    """Load the program that supplies policy + audit context, or fail loud."""

    program_id = require_str(raw, "program_id")
    payload = store.load_program(program_id)
    if payload is None:
        raise McpToolError(f"unknown research program {program_id!r}")
    return ResearchProgram.model_validate(payload)


def registry_tool(name: str, *, tool_name: str, role: Role, title: str,
                  description: str, arguments: Mapping | None = None,
                  required: tuple[str, ...] = (),
                  reservation: Reservation | None = None) -> McpTool:
    """Bind one MCP tool name to one ``(registry tool, role)`` pair.

    The returned handler does nothing but project arguments, optionally
    reserve an id, and call ``sage_tools.call_tool``.  Policy evaluation,
    the append-only ``sage_tool_calls`` audit row, and the honest
    "not available in this phase" failure for registry tools this phase has
    not implemented all come from that one choke point — identical to REST.
    """

    spec = TOOL_REGISTRY.get(tool_name)
    if spec is None:  # import-time guard: MCP can never invent a tool
        raise RuntimeError(
            f"MCP tool {name!r} binds unknown registry tool {tool_name!r}")
    if role not in spec.allowed_roles:
        raise RuntimeError(
            f"MCP tool {name!r} binds role {role.value!r}, which the registry "
            f"does not allow for {tool_name!r}")

    arguments = dict(arguments or {})
    properties = {"program_id": PROGRAM_ID_PROPERTY, **arguments}
    required_keys = ("program_id", *required)
    if reservation is not None:
        properties["idempotency_key"] = IDEMPOTENCY_PROPERTY
        required_keys = (*required_keys, "idempotency_key")

    def handler(raw: dict) -> dict:
        program = load_program(raw)
        args = project(raw, arguments)
        key: str | None = None

        if reservation is not None:
            key = require_str(raw, "idempotency_key")
            reserved = new_id()
            effective = store.record_idempotent(
                program.id, key, reservation.object_type, reserved)
            if effective != reserved:
                finished = reservation.loader(effective)
                if finished is not None:
                    return {reservation.result_key: effective, "replayed": True}
                # A prior attempt reserved the id but crashed before creating
                # the object; complete it under the same id.
                reserved = effective
            args[reservation.argument] = reserved

        try:
            result = call_tool(program, role, tool_name, args,
                               idempotency_key=key)
        except PolicyDenied as exc:
            raise McpToolError(
                f"policy denied {tool_name!r}: {exc.decision.reason}",
                payload={"policy": exc.decision.to_payload()}) from exc
        except ToolExecutionError as exc:
            raise McpToolError(str(exc), payload={"tool": tool_name}) from exc

        if reservation is not None:
            return {**result, "replayed": False}
        return result

    return McpTool(name=name, title=title, description=description,
                   properties=properties, required=required_keys,
                   handler=handler, tool_name=tool_name, role=role)


def rest_handler_error(exc: Exception) -> McpToolError:
    """Map an ``HTTPException`` raised by a reused REST handler onto MCP.

    Read structurally rather than by importing FastAPI, so this module stays
    importable in the math-only install.
    """

    detail = getattr(exc, "detail", None)
    status = getattr(exc, "status_code", 0)
    payload = detail if isinstance(detail, dict) else {"detail": detail}
    return McpToolError(f"HTTP {status}: {detail}", payload=payload)
