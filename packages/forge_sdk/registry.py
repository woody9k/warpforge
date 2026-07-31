"""Plugin discovery and registration.

Straightforward by design (docs/platform-split-plan.md §5.1): plugins are
ordinary installed distributions exposing a ``forge.plugins`` entry point
that resolves to an object with a ``manifest`` attribute and an optional
``register(registry)`` hook.  No dynamic loading cleverness.

Failure isolation is the contract's hard requirement: a faulty or
incompatible plugin must never prevent Forge from starting.  Every per-plugin
step (entry-point load, manifest validation, compatibility check, register
hook) runs inside isolation; a failure disables that plugin, records the
error for /health and the Admin UI, and the platform carries on.
"""

from __future__ import annotations

import logging
import os
import traceback
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any, Protocol, runtime_checkable

from forge_sdk.manifest import PluginManifest

log = logging.getLogger("forge.sdk.registry")

PLUGIN_ENTRY_POINT_GROUP = "forge.plugins"

#: Comma-separated plugin ids the operator wants force-disabled.
DISABLE_ENV = "FORGE_PLUGINS_DISABLE"


#: Distribution name, with the pre-platform-split name accepted as a
#: fallback so an environment still holding the old dist keeps working.
PLATFORM_DISTRIBUTIONS = ("forge-platform", "metric-forge")


def platform_version() -> str:
    """Version plugins are compatibility-checked against."""
    for dist in PLATFORM_DISTRIBUTIONS:
        try:
            return metadata.version(dist)
        except metadata.PackageNotFoundError:
            continue
    return "0.4.0"  # source checkout without an install


@runtime_checkable
class ForgePlugin(Protocol):
    manifest: PluginManifest

    def register(self, registry: "PluginRegistry") -> None: ...


class SimplePlugin:
    """Smallest useful ForgePlugin: a manifest plus an optional register
    callable.  Suits plugins whose contributions are declared inline rather
    than needing a class of their own."""

    def __init__(self, manifest: PluginManifest,
                 register: Any | None = None):
        self.manifest = manifest
        self._register = register

    def register(self, registry: "PluginRegistry") -> None:
        if self._register is not None:
            self._register(registry)


@dataclass
class PluginRecord:
    """What the platform knows about one discovered plugin."""

    plugin_id: str
    manifest: PluginManifest | None
    status: str  # "active" | "disabled"
    error: str | None = None
    contributions: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        """Health/Admin view of one plugin.

        Manifest fields are included so an operator can see *what a plugin
        claims* — its owner, compatible platform range, declared
        capabilities and safety policies — next to what it actually
        contributed and whether it is running.  A plugin disabled before its
        manifest validated has none of them, hence the guards.
        """
        m = self.manifest
        return {
            "id": self.plugin_id,
            "status": self.status,
            "version": m.version if m else None,
            "display_name": m.display_name if m else None,
            "description": m.description if m else "",
            "owner": m.owner if m else "",
            "compatible_forge": m.compatible_forge if m else "",
            "requires": list(m.requires) if m else [],
            "permissions": list(m.permissions) if m else [],
            "capabilities": [c.model_dump() for c in m.capabilities] if m else [],
            "safety_policies": list(m.safety_policies) if m else [],
            "error": self.error,
            "contributions": dict(self.contributions),
        }


@dataclass(frozen=True)
class PluginMigrations:
    """One plugin's Alembic branch, with the version table it owns."""

    plugin_id: str
    script_location: str
    version_table: str


class PluginRegistry:
    def __init__(self, forge_version: str | None = None):
        self.forge_version = forge_version or platform_version()
        self._records: dict[str, PluginRecord] = {}
        self._routers: list[tuple[str, Any]] = []
        self._sage_tools: list[tuple[str, Any, Any]] = []
        self._selftest_suites: list[tuple[str, Any]] = []
        self._task_types: list[tuple[str, Any]] = []
        self._persistence_metadata: list[tuple[str, Any]] = []
        self._migrations: list[tuple[str, PluginMigrations]] = []
        self._sage_packs: list[tuple[str, Any]] = []
        self._mcp_tools: list[tuple[str, Any]] = []
        self._ui_modules: list[tuple[str, Any, str]] = []
        self._experiment_protocols: list[tuple[str, Any]] = []
        self._registering: str | None = None

    # ------------------------------------------------------------ discovery

    def discover(self, entry_points: list[Any] | None = None) -> None:
        """Load and register every ``forge.plugins`` entry point, isolating
        failures per plugin, then resolve inter-plugin requirements."""
        if entry_points is None:
            entry_points = list(metadata.entry_points(group=PLUGIN_ENTRY_POINT_GROUP))
        for ep in entry_points:
            try:
                plugin = ep.load()
            except Exception as exc:
                self._disable(ep.name, None, f"entry point failed to load: {exc}")
                continue
            self.register_plugin(plugin, fallback_id=ep.name)
        self.finalize()

    # --------------------------------------------------------- registration

    def register_plugin(self, plugin: Any, fallback_id: str = "unknown-plugin") -> PluginRecord:
        try:
            manifest = plugin.manifest
            if not isinstance(manifest, PluginManifest):
                manifest = PluginManifest.model_validate(manifest)
        except Exception as exc:
            return self._disable(fallback_id, None, f"invalid manifest: {exc}")

        pid = manifest.id
        if pid in self._records:
            return self._disable(pid, manifest,
                                 f"duplicate plugin id {pid!r} — already registered")

        if pid in _disabled_by_operator():
            return self._disable(pid, manifest, f"disabled via {DISABLE_ENV}")

        if not manifest.is_compatible_with(self.forge_version):
            return self._disable(
                pid, manifest,
                f"requires Forge {manifest.compatible_forge}, "
                f"platform is {self.forge_version}")

        record = PluginRecord(plugin_id=pid, manifest=manifest, status="active")
        self._records[pid] = record
        hook = getattr(plugin, "register", None)
        if hook is not None:
            self._registering = pid
            try:
                hook(self)
            except Exception as exc:
                log.exception("plugin %s register() failed", pid)
                record.status = "disabled"
                record.error = (f"register() raised {type(exc).__name__}: {exc}\n"
                                + traceback.format_exc(limit=3))
                self._drop_contributions(pid)
            finally:
                self._registering = None
        return record

    def finalize(self) -> None:
        """Disable plugins whose required plugins are missing or disabled.
        Iterates to a fixpoint so requirement chains cascade."""
        changed = True
        while changed:
            changed = False
            for record in self._records.values():
                if record.status != "active" or record.manifest is None:
                    continue
                for req in record.manifest.requires:
                    dep = self._records.get(req)
                    if dep is None or dep.status != "active":
                        record.status = "disabled"
                        record.error = f"required plugin {req!r} is not active"
                        self._drop_contributions(record.plugin_id)
                        changed = True
                        break

    # -------------------------------------------------- contribution points
    # Called from a plugin's register() hook.  New extension categories
    # (SAGE tools, selftest suites, pipeline stages, UI views) add their
    # add_* method here as the consuming subsystem gains registry support.

    def add_api_router(self, router: Any) -> None:
        pid = self._require_registering("add_api_router")
        self._routers.append((pid, router))
        self._bump(pid, "api_routers")

    def api_routers(self) -> list[Any]:
        active = self._active_ids()
        return [router for pid, router in self._routers if pid in active]

    def add_sage_tool(self, spec: Any, handler: Any | None = None) -> None:
        """Contribute a SAGE tool: an opaque spec (validated by the SAGE
        policy layer at sync time — the SDK deliberately does not import
        forge_sage) plus an optional handler.  A spec with no handler is a
        declared-but-unavailable tool: authorization works, execution fails
        loud.  Tool names must be unique across plugins."""
        pid = self._require_registering("add_sage_tool")
        name = getattr(spec, "name", None)
        if not name:
            raise ValueError("sage tool spec has no name")
        for _pid, existing, _h in self._sage_tools:
            if getattr(existing, "name", None) == name:
                raise ValueError(
                    f"sage tool {name!r} already contributed by plugin {_pid!r}")
        self._sage_tools.append((pid, spec, handler))
        self._bump(pid, "sage_tools")

    def sage_tools(self) -> list[tuple[str, Any, Any]]:
        """Active plugins' (plugin_id, spec, handler) contributions."""
        active = self._active_ids()
        return [(pid, spec, handler) for pid, spec, handler in self._sage_tools
                if pid in active]

    def sage_tool_handlers(self) -> dict[str, Any]:
        return {getattr(spec, "name"): handler
                for _pid, spec, handler in self.sage_tools()
                if handler is not None}

    def add_task_type(self, task_type: Any) -> None:
        """Contribute a queue task type (forge_sdk.pipelines.QueueTaskType).
        Wire names must be unique across plugins."""
        pid = self._require_registering("add_task_type")
        name = getattr(task_type, "name", None)
        if not name or getattr(task_type, "handler", None) is None:
            raise ValueError("task type needs a name and a handler")
        for _pid, existing in self._task_types:
            if getattr(existing, "name", None) == name:
                raise ValueError(
                    f"task type {name!r} already contributed by plugin {_pid!r}")
        self._task_types.append((pid, task_type))
        self._bump(pid, "task_types")

    def task_types(self) -> list[tuple[str, Any]]:
        active = self._active_ids()
        return [(pid, tt) for pid, tt in self._task_types if pid in active]

    def add_persistence_metadata(self, metadata: Any) -> None:
        """Contribute a SQLAlchemy MetaData whose tables the plugin owns.
        Table names must not collide with another plugin's contribution."""
        pid = self._require_registering("add_persistence_metadata")
        tables = set(getattr(metadata, "tables", {}) or {})
        if not tables:
            raise ValueError("persistence metadata has no tables")
        for _pid, existing in self._persistence_metadata:
            overlap = tables & set(getattr(existing, "tables", {}) or {})
            if overlap:
                raise ValueError(
                    f"tables {sorted(overlap)} already contributed by "
                    f"plugin {_pid!r}")
        self._persistence_metadata.append((pid, metadata))
        self._bump(pid, "persistence_metadata")

    def add_migrations(self, script_location: str,
                       version_table: str | None = None) -> None:
        """Contribute an Alembic migration branch this plugin owns.

        Plugin tables used to be created only by ``create_all`` on the SQLite
        dev path, or by revisions sitting in the *platform's* migration chain
        because the domain happened to live there before the split.  So a
        plugin the platform had never heard of had no schema at all on a
        PostgreSQL deployment — verified live: ``relation "pendulum_runs"
        does not exist`` (backlog P-5).

        A plugin ships its own ``versions/`` directory and gets its own
        version table, defaulting to ``alembic_version_<plugin id>``.  Its
        branch advances independently of the platform's: upgrading Forge
        never runs a plugin's migrations, and upgrading a plugin never
        touches core schema.

        ``script_location`` must be an absolute path — resolve it from the
        plugin's own package (``importlib.resources`` or
        ``Path(__file__).parent``), never from the working directory, or it
        will not survive being installed as a wheel.
        """
        pid = self._require_registering("add_migrations")
        if not script_location:
            raise ValueError("migrations need a script_location")
        for _pid, existing in self._migrations:
            if _pid == pid:
                raise ValueError(
                    f"plugin {pid!r} already contributed migrations; a "
                    f"plugin owns at most one branch")
            if existing.version_table == (version_table
                                          or f"alembic_version_{pid}"):
                raise ValueError(
                    f"version table {existing.version_table!r} already used "
                    f"by plugin {_pid!r}")
        self._migrations.append(
            (pid, PluginMigrations(plugin_id=pid,
                                   script_location=str(script_location),
                                   version_table=(version_table
                                                  or f"alembic_version_{pid}"))))
        self._bump(pid, "migrations")

    def migrations(self) -> list[tuple[str, "PluginMigrations"]]:
        active = self._active_ids()
        return [(pid, m) for pid, m in self._migrations if pid in active]

    def persistence_metadata(self) -> list[tuple[str, Any]]:
        active = self._active_ids()
        return [(pid, m) for pid, m in self._persistence_metadata
                if pid in active]

    def add_sage_pack(self, pack: Any) -> None:
        """Contribute a SAGE domain pack (forge_sdk.sage_packs.SagePack).
        Pack names must be unique across plugins."""
        pid = self._require_registering("add_sage_pack")
        name = getattr(pack, "name", None)
        if not name or not getattr(pack, "content", None):
            raise ValueError("sage pack needs a name and content")
        for _pid, existing in self._sage_packs:
            if getattr(existing, "name", None) == name:
                raise ValueError(
                    f"sage pack {name!r} already contributed by plugin {_pid!r}")
        self._sage_packs.append((pid, pack))
        self._bump(pid, "sage_packs")

    def sage_packs(self) -> list[tuple[str, Any]]:
        active = self._active_ids()
        return [(pid, p) for pid, p in self._sage_packs if pid in active]

    def add_mcp_tools(self, tools: Any) -> None:
        """Contribute MCP tool descriptors (opaque to the SDK; the MCP
        adapter validates them).

        Accepts a zero-argument callable as well as a sequence, and prefers
        it: MCP tools typically bind SAGE tool *names*, which are not in the
        allowlist until every plugin has registered and the sync has run.
        Resolving lazily lets a plugin contribute them from its register
        hook without depending on registration order.
        """
        pid = self._require_registering("add_mcp_tools")
        self._mcp_tools.append((pid, tools))
        self._bump(pid, "mcp_tools")

    def mcp_tools(self) -> list[Any]:
        active = self._active_ids()
        out: list[Any] = []
        seen: dict[str, str] = {}
        for pid, tools in self._mcp_tools:
            if pid not in active:
                continue
            try:
                resolved = tools() if callable(tools) else tools
            except Exception as exc:      # noqa: BLE001 — isolate per plugin
                # A lazy contribution is only resolved here, so a plugin can
                # register cleanly and fail at *this* moment — which is how a
                # plugin whose MCP tools were written against a signature that
                # does not exist took down the entire MCP surface for everyone
                # else. One plugin's mistake withdraws that plugin's tools.
                self.disable_plugin(
                    pid, f"mcp_tools failed to resolve: "
                         f"{type(exc).__name__}: {exc}")
                continue
            for tool in resolved:
                name = getattr(tool, "name", None)
                if not name:
                    raise ValueError(f"plugin {pid!r} contributed a nameless MCP tool")
                if name in seen and seen[name] != pid:
                    raise ValueError(
                        f"MCP tool {name!r} contributed by both {seen[name]!r} "
                        f"and {pid!r}")
                seen[name] = pid
                out.append(tool)
        return out

    def add_ui_module(self, path: Any, url_name: str | None = None) -> None:
        """Contribute a browser JavaScript module registering this plugin's
        UI sections.  The API serves it and the shell loads it at boot, so
        plugin views need no edits to the platform's static files."""
        pid = self._require_registering("add_ui_module")
        name = url_name or f"{pid}.js"
        for _pid, _path, existing in self._ui_modules:
            if existing == name:
                raise ValueError(
                    f"UI module {name!r} already contributed by plugin {_pid!r}")
        self._ui_modules.append((pid, path, name))
        self._bump(pid, "ui_modules")

    def ui_modules(self) -> list[tuple[str, Any, str]]:
        active = self._active_ids()
        return [(pid, path, name) for pid, path, name in self._ui_modules
                if pid in active]

    def add_experiment_protocol(self, protocol: Any) -> None:
        """Contribute the domain's experiment protocol (backlog P-4).

        One per plugin: the protocol *is* how this domain runs a comparative
        experiment, so a second one would mean the plugin cannot say what it
        does.  Domains must not collide, since plans select by domain name.
        """
        pid = self._require_registering("add_experiment_protocol")
        domain = getattr(protocol, "domain", None)
        if not domain:
            raise ValueError("experiment protocol needs a domain")
        for op in ("submit", "exists", "verify", "compare"):
            if not callable(getattr(protocol, op, None)):
                raise ValueError(f"experiment protocol {domain!r} has no "
                                 f"callable {op!r}")
        for _pid, existing in self._experiment_protocols:
            if _pid == pid:
                raise ValueError(
                    f"plugin {pid!r} already contributed an experiment "
                    f"protocol; a plugin declares at most one")
            if getattr(existing, "domain", None) == domain:
                raise ValueError(
                    f"experiment protocol domain {domain!r} already "
                    f"contributed by plugin {_pid!r}")
        self._experiment_protocols.append((pid, protocol))
        self._bump(pid, "experiment_protocols")

    def experiment_protocols(self) -> list[tuple[str, Any]]:
        active = self._active_ids()
        return [(pid, p) for pid, p in self._experiment_protocols
                if pid in active]

    def experiment_protocol(self, domain: str | None = None) -> Any | None:
        """Resolve a protocol by domain.

        ``domain=None`` returns the only registered protocol when there is
        exactly one — convenient for a single-domain deployment, and
        deliberately ambiguous (so: None) when there are several, because
        guessing which domain an experiment belongs to is not the
        platform's call to make.
        """
        protocols = self.experiment_protocols()
        if domain is None:
            return protocols[0][1] if len(protocols) == 1 else None
        for _pid, protocol in protocols:
            if getattr(protocol, "domain", None) == domain:
                return protocol
        return None

    def add_selftest_suite(self, suite: Any) -> None:
        """Contribute a worker selftest suite (forge_sdk.instruments
        .SelftestSuite).  Suite names and capabilities must be unique across
        plugins; fabric enforces core protection at sync time."""
        pid = self._require_registering("add_selftest_suite")
        name = getattr(suite, "name", None)
        capability = getattr(suite, "capability", None)
        if not name or not capability:
            raise ValueError("selftest suite needs a name and a capability")
        for _pid, existing in self._selftest_suites:
            if getattr(existing, "name", None) == name or \
                    getattr(existing, "capability", None) == capability:
                raise ValueError(
                    f"selftest suite {name!r} (capability {capability!r}) "
                    f"conflicts with a suite from plugin {_pid!r}")
        self._selftest_suites.append((pid, suite))
        self._bump(pid, "selftest_suites")

    def selftest_suites(self) -> list[tuple[str, Any]]:
        active = self._active_ids()
        return [(pid, suite) for pid, suite in self._selftest_suites
                if pid in active]

    def disable_plugin(self, plugin_id: str, error: str) -> None:
        """Disable an already-registered plugin after the fact (e.g. a
        sync-time contribution was refused) and withdraw its contributions."""
        record = self._records.get(plugin_id)
        if record is None:
            raise KeyError(f"unknown plugin {plugin_id!r}")
        log.warning("plugin %s disabled: %s", plugin_id, error)
        record.status = "disabled"
        record.error = error
        self._drop_contributions(plugin_id)

    # -------------------------------------------------------------- reports

    def records(self) -> list[PluginRecord]:
        return list(self._records.values())

    def report(self) -> list[dict]:
        """Health/Admin summary: every discovered plugin with status+error."""
        return [r.as_dict() for r in self._records.values()]

    # -------------------------------------------------------------- helpers

    def _require_registering(self, method: str) -> str:
        if self._registering is None:
            raise RuntimeError(
                f"{method} may only be called from a plugin's register() hook")
        return self._registering

    def _bump(self, pid: str, kind: str) -> None:
        rec = self._records[pid]
        rec.contributions[kind] = rec.contributions.get(kind, 0) + 1

    def _active_ids(self) -> set[str]:
        return {pid for pid, r in self._records.items() if r.status == "active"}

    def _drop_contributions(self, pid: str) -> None:
        self._routers = [(p, r) for p, r in self._routers if p != pid]
        self._sage_tools = [(p, s, h) for p, s, h in self._sage_tools if p != pid]
        self._selftest_suites = [(p, s) for p, s in self._selftest_suites
                                 if p != pid]
        self._task_types = [(p, t) for p, t in self._task_types if p != pid]
        self._persistence_metadata = [(p, m) for p, m in self._persistence_metadata
                                      if p != pid]
        self._sage_packs = [(p, k) for p, k in self._sage_packs if p != pid]
        self._mcp_tools = [(p, t) for p, t in self._mcp_tools if p != pid]
        self._ui_modules = [(p, path, n) for p, path, n in self._ui_modules
                            if p != pid]
        self._experiment_protocols = [(p, x) for p, x in
                                      self._experiment_protocols if p != pid]
        self._migrations = [(p, m) for p, m in self._migrations if p != pid]

    def _disable(self, pid: str, manifest: PluginManifest | None,
                 error: str) -> PluginRecord:
        log.warning("plugin %s disabled: %s", pid, error)
        record = PluginRecord(plugin_id=pid, manifest=manifest,
                              status="disabled", error=error)
        self._records[pid] = record
        return record


def _disabled_by_operator() -> set[str]:
    raw = os.environ.get(DISABLE_ENV, "")
    return {p.strip() for p in raw.split(",") if p.strip()}
