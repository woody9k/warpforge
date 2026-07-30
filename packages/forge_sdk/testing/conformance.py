"""The conformance checks themselves.

Each check is a small function taking the loaded plugin plus the registry it
was registered into, and returning ``CheckResult``s.  Adding a check is
adding a function to ``_CHECKS`` — they are independent on purpose, so one
failure does not hide the rest.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from importlib import metadata
from pathlib import Path
from typing import Any, Callable, Iterator

from forge_sdk.manifest import PluginManifest
from forge_sdk.registry import (
    PLUGIN_ENTRY_POINT_GROUP,
    PluginRegistry,
    platform_version,
)

PASS, WARN, FAIL = "pass", "warn", "fail"


@dataclass
class CheckResult:
    name: str
    outcome: str
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.outcome != FAIL


@dataclass
class ConformanceReport:
    plugin_id: str
    results: list[CheckResult] = field(default_factory=list)

    @property
    def failures(self) -> list[CheckResult]:
        return [r for r in self.results if r.outcome == FAIL]

    @property
    def warnings(self) -> list[CheckResult]:
        return [r for r in self.results if r.outcome == WARN]

    @property
    def ok(self) -> bool:
        return not self.failures

    def render(self) -> str:
        icon = {PASS: "ok  ", WARN: "warn", FAIL: "FAIL"}
        lines = [f"plugin: {self.plugin_id}"]
        for r in self.results:
            lines.append(f"  [{icon[r.outcome]}] {r.name}"
                         + (f" — {r.detail}" if r.detail else ""))
        verdict = ("conforms" if self.ok else
                   f"{len(self.failures)} failure(s)")
        if self.warnings:
            verdict += f", {len(self.warnings)} warning(s)"
        lines.append(f"  => {verdict}")
        return "\n".join(lines)


# --------------------------------------------------------------------- checks

def _check_manifest(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    manifest = getattr(plugin, "manifest", None)
    if manifest is None:
        yield CheckResult("manifest present", FAIL,
                          "plugin object has no `manifest` attribute")
        return
    if not isinstance(manifest, PluginManifest):
        try:
            PluginManifest.model_validate(manifest)
        except Exception as exc:
            yield CheckResult("manifest validates", FAIL, str(exc))
            return
        yield CheckResult("manifest validates", WARN,
                          "not a PluginManifest instance; validated from a "
                          "mapping — construct the model instead")
        return
    yield CheckResult("manifest validates", PASS,
                      f"{manifest.id} v{manifest.version}")

    if not manifest.compatible_forge:
        yield CheckResult("declares a platform range", WARN,
                          "compatible_forge is empty, so this plugin claims "
                          "to work with every Forge version, forever")
    else:
        current = platform_version()
        outcome = PASS if manifest.is_compatible_with(current) else FAIL
        yield CheckResult("compatible with this platform", outcome,
                          f"{manifest.compatible_forge} vs installed {current}")

    if not manifest.description:
        yield CheckResult("has a description", WARN,
                          "an operator reading the Plugins page sees nothing")
    if not manifest.owner:
        yield CheckResult("names an owner", WARN,
                          "nobody to contact when this plugin misbehaves")


def _check_registration(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    record = {r.plugin_id: r for r in reg.records()}.get(
        getattr(getattr(plugin, "manifest", None), "id", None))
    if record is None:
        yield CheckResult("registers", FAIL, "no record after registration")
        return
    if record.status != "active":
        yield CheckResult("registers", FAIL, record.error or "disabled")
        return
    yield CheckResult("registers", PASS)

    if not record.contributions:
        yield CheckResult("contributes something", WARN,
                          "registered but contributed nothing — the plugin "
                          "adds no capability to the platform")
    else:
        summary = ", ".join(f"{k}={v}" for k, v in
                           sorted(record.contributions.items()))
        yield CheckResult("contributes something", PASS, summary)


def _check_sage_tools(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    tools = reg.sage_tools()
    if not tools:
        return
    problems = []
    for _pid, spec, handler in tools:
        name = getattr(spec, "name", None)
        if not name:
            problems.append("a tool has no name")
            continue
        if getattr(spec, "allowed_roles", None) in (None, frozenset(), set()):
            problems.append(f"{name}: no roles may call it")
        if getattr(spec, "risk", None) is None:
            problems.append(f"{name}: no risk class declared")
        if handler is None:
            # Legal (declared-but-unimplemented) but worth saying out loud.
            problems.append(f"{name}: declared with no handler (will fail "
                            f"loudly if called)")
    if problems:
        # Missing roles/risk are contract failures; a handlerless tool is not.
        hard = [p for p in problems if "no handler" not in p]
        yield CheckResult("sage tools well formed", FAIL if hard else WARN,
                          "; ".join(problems))
    else:
        yield CheckResult("sage tools well formed", PASS,
                          f"{len(tools)} tool(s)")


def _check_selftest_suites(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    suites = reg.selftest_suites()
    if not suites:
        return
    problems = []
    for _pid, suite in suites:
        label = getattr(suite, "name", "<unnamed>")
        if not getattr(suite, "capability", None):
            problems.append(f"{label}: no capability")
        if not getattr(suite, "version", None):
            problems.append(f"{label}: no version")
        runner = getattr(suite, "runner", None)
        if runner is None:
            continue  # defined-but-not-runnable is explicitly allowed
        if not callable(runner):
            problems.append(f"{label}: runner is not callable")
    if problems:
        yield CheckResult("selftest suites well formed", FAIL, "; ".join(problems))
    else:
        yield CheckResult("selftest suites well formed", PASS,
                          f"{len(suites)} suite(s)")


def _check_task_types(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    types = reg.task_types()
    if not types:
        return
    problems = []
    for _pid, tt in types:
        name = getattr(tt, "name", None)
        if not name:
            problems.append("a task type has no wire name")
        elif "." not in name:
            problems.append(f"{name}: wire names should be namespaced "
                            f"(e.g. 'myplugin.run_thing')")
        if not getattr(tt, "queue", None):
            problems.append(f"{name}: no queue")
        if not callable(getattr(tt, "handler", None)):
            problems.append(f"{name}: handler is not callable")
    hard = [p for p in problems if "namespaced" not in p]
    if problems:
        yield CheckResult("queue task types well formed",
                          FAIL if hard else WARN, "; ".join(problems))
    else:
        yield CheckResult("queue task types well formed", PASS,
                          f"{len(types)} task type(s)")


def _check_persistence(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    metadata_list = reg.persistence_metadata()
    if not metadata_list:
        return
    tables: set[str] = set()
    problems = []
    for _pid, md in metadata_list:
        names = set(getattr(md, "tables", {}) or {})
        if not names:
            problems.append("contributed metadata with no tables")
        clash = tables & names
        if clash:
            problems.append(f"tables declared twice: {sorted(clash)}")
        tables |= names
    generic = {"experiments", "results", "runs", "observations", "artifacts"}
    squatting = tables & generic
    if squatting:
        problems.append(
            f"tables {sorted(squatting)} use names the platform may want for "
            f"core concepts; prefix them with your plugin id")
    if problems:
        hard = [p for p in problems if "may want" not in p]
        yield CheckResult("persistence well formed", FAIL if hard else WARN,
                          "; ".join(problems))
    else:
        yield CheckResult("persistence well formed", PASS,
                          f"{len(tables)} table(s)")


def _check_sage_packs(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    packs = reg.sage_packs()
    if not packs:
        return
    problems = [f"{getattr(p, 'name', '<unnamed>')}: empty content"
                for _pid, p in packs if not (getattr(p, "content", "") or "").strip()]
    yield CheckResult("sage packs well formed", FAIL if problems else PASS,
                      "; ".join(problems) or f"{len(packs)} pack(s)")


def _check_ui_modules(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    modules = reg.ui_modules()
    if not modules:
        return
    problems = []
    for _pid, path, name in modules:
        if not str(name).endswith(".js"):
            problems.append(f"{name}: expected a .js module")
        if not Path(str(path)).is_file():
            problems.append(f"{name}: file not found at {path} — is it "
                            f"declared as package data?")
    yield CheckResult("ui modules resolvable", FAIL if problems else PASS,
                      "; ".join(problems) or f"{len(modules)} module(s)")


def _check_experiment_protocol(plugin: Any,
                               reg: PluginRegistry) -> Iterator[CheckResult]:
    """A domain that runs research programs must be drivable by the loop.

    The two failures worth catching before a program does: a ``verify`` the
    evidence layer cannot build a link from, and a ``required_tools`` entry
    naming a tool nobody registered — which denies every plan at the policy
    gate, long after a human approved it.
    """
    protocols = reg.experiment_protocols()
    if not protocols:
        return
    known = {getattr(spec, "name", None) for _pid, spec, _h in reg.sage_tools()}
    problems = []
    for _pid, protocol in protocols:
        domain = getattr(protocol, "domain", "<unnamed>")
        if not (getattr(protocol, "artifact_type", "") or "").strip():
            problems.append(f"{domain}: no artifact_type — evidence links "
                            f"have no source type to re-verify by")
        tools = getattr(protocol, "required_tools", ()) or ()
        if isinstance(tools, str):
            problems.append(f"{domain}: required_tools is a string; it must "
                            f"be a tuple of tool names")
            tools = ()
        for tool in tools:
            if tool not in known:
                problems.append(
                    f"{domain}: required_tools names {tool!r}, which this "
                    f"plugin does not register")
    yield CheckResult("experiment protocol well formed",
                      FAIL if problems else PASS,
                      "; ".join(problems)
                      or f"domain {protocols[0][1].domain!r}")


def _check_withdrawal(plugin: Any, reg: PluginRegistry) -> Iterator[CheckResult]:
    """Disabling a plugin must withdraw everything it contributed.

    Checked on a *separate* registry so the caller's stays intact.
    """
    manifest = getattr(plugin, "manifest", None)
    pid = getattr(manifest, "id", None)
    if pid is None:
        return
    import logging

    probe = PluginRegistry(forge_version=platform_version())
    record = probe.register_plugin(plugin)
    if record.status != "active":
        return  # registration failure is already reported
    # The registry logs a warning whenever a plugin is disabled, which is
    # right in production and pure noise in a deliberate probe.
    registry_log = logging.getLogger("forge.sdk.registry")
    previous = registry_log.level
    registry_log.setLevel(logging.ERROR)
    try:
        probe.disable_plugin(pid, "conformance probe")
    finally:
        registry_log.setLevel(previous)
    leftovers = []
    if probe.api_routers():
        leftovers.append("api routers")
    if probe.sage_tools():
        leftovers.append("sage tools")
    if probe.selftest_suites():
        leftovers.append("selftest suites")
    if probe.task_types():
        leftovers.append("task types")
    if probe.persistence_metadata():
        leftovers.append("persistence metadata")
    if probe.sage_packs():
        leftovers.append("sage packs")
    if probe.ui_modules():
        leftovers.append("ui modules")
    yield CheckResult(
        "withdraws cleanly when disabled", FAIL if leftovers else PASS,
        f"still present: {', '.join(leftovers)}" if leftovers else "")


_CHECKS: tuple[Callable[[Any, PluginRegistry], Iterator[CheckResult]], ...] = (
    _check_manifest,
    _check_registration,
    _check_sage_tools,
    _check_selftest_suites,
    _check_task_types,
    _check_persistence,
    _check_sage_packs,
    _check_ui_modules,
    _check_experiment_protocol,
    _check_withdrawal,
)


# ---------------------------------------------------------------- entry points

def check_plugin(plugin: Any) -> ConformanceReport:
    """Run every conformance check against one already-imported plugin."""
    manifest = getattr(plugin, "manifest", None)
    report = ConformanceReport(
        plugin_id=str(getattr(manifest, "id", None) or "<unknown>"))
    registry = PluginRegistry(forge_version=platform_version())
    registry.register_plugin(plugin)
    registry.finalize()
    for check in _CHECKS:
        try:
            report.results.extend(check(plugin, registry))
        except Exception as exc:  # a broken check must not hide the others
            report.results.append(CheckResult(
                check.__name__.removeprefix("_check_"), FAIL,
                f"check raised {type(exc).__name__}: {exc}"))
    return report


def check_installed(plugin_id: str | None = None) -> list[ConformanceReport]:
    """Check installed ``forge.plugins`` entry points.

    ``plugin_id`` selects one by entry-point name or manifest id; without it
    every installed plugin is checked.  An entry point that cannot even be
    imported yields a report with a single failure, because that is exactly
    what the platform would see.
    """
    reports = []
    for ep in metadata.entry_points(group=PLUGIN_ENTRY_POINT_GROUP):
        try:
            plugin = ep.load()
        except Exception as exc:
            if plugin_id in (None, ep.name):
                report = ConformanceReport(plugin_id=ep.name)
                report.results.append(CheckResult(
                    "entry point loads", FAIL,
                    f"{type(exc).__name__}: {exc}"))
                reports.append(report)
            continue
        mid = getattr(getattr(plugin, "manifest", None), "id", None)
        if plugin_id not in (None, ep.name, mid):
            continue
        reports.append(check_plugin(plugin))
    return reports


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="python -m forge_sdk.testing",
        description="Check installed Forge plugins against the plugin contract.")
    parser.add_argument("plugin", nargs="?",
                        help="entry-point name or manifest id; omit with --all")
    parser.add_argument("--all", action="store_true",
                        help="check every installed plugin")
    parser.add_argument("--strict", action="store_true",
                        help="treat warnings as failures")
    args = parser.parse_args(argv)

    if not args.plugin and not args.all:
        parser.error("name a plugin or pass --all")

    reports = check_installed(None if args.all else args.plugin)
    if not reports:
        target = "any" if args.all else repr(args.plugin)
        print(f"no installed plugin matched {target} in the "
              f"{PLUGIN_ENTRY_POINT_GROUP!r} entry-point group.")
        print("is the plugin installed in this environment "
              "(pip install -e <checkout>)?")
        return 1

    failed = warned = 0
    for report in reports:
        print(report.render())
        failed += len(report.failures)
        warned += len(report.warnings)
    print()
    print(f"{len(reports)} plugin(s) checked · {failed} failure(s) · "
          f"{warned} warning(s)")
    if failed or (args.strict and warned):
        return 1
    return 0


if __name__ == "__main__":  # pragma: no cover — CLI
    raise SystemExit(main())
