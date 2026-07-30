"""The worker-side plugin contract (backlog P-3).

A fabric agent runs where there is no database and no coordinator, so it
cannot build the plugin registry.  It reads a second, tiny entry point
instead.  These tests pin what that contract promises: suites and executors
are discovered from installed distributions, one broken plugin cannot stop
an agent from doing everything else, and a job type nobody owns fails with a
message that says what to install.

Before this contract the agent named ``forge_geometry`` in two literal
strings — so a new plugin's suites were invisible and *every* fabric job was
assumed to be a geometry experiment.
"""

from __future__ import annotations

import sys
import types

import pytest

from forge_sdk.worker import (
    JobResult,
    WORKER_ENTRY_POINT_GROUP,
    discover_worker_contributions,
)


class _EP:
    """A stand-in for an installed distribution's entry point."""

    def __init__(self, name, value):
        self.name, self.value, self.group = name, value, WORKER_ENTRY_POINT_GROUP


@pytest.fixture()
def worker_plugins(monkeypatch):
    """Install fake ``forge.worker`` entry points for one test."""
    registered: list[_EP] = []

    def _install(name: str, module: types.ModuleType | None, *, value=None):
        value = value or f"_fake_worker_{name}"
        if module is not None:
            monkeypatch.setitem(sys.modules, value, module)
        registered.append(_EP(name, value))

    monkeypatch.setattr("forge_sdk.worker.entry_points",
                        lambda group: list(registered))
    return _install


def _module(**attrs) -> types.ModuleType:
    m = types.ModuleType("fake")
    for k, v in attrs.items():
        setattr(m, k, v)
    return m


class _Suite:
    def __init__(self, name):
        self.name, self.capability, self.runner = name, name, lambda: {}


def test_suites_and_executors_come_from_installed_plugins(worker_plugins):
    worker_plugins("widget", _module(
        SUITES=[_Suite("widget-cpu-v1")],
        JOB_EXECUTORS={"widget_run": lambda payload, workdir: JobResult(
            bundle_dir=workdir, entity_id="w1")},
        VERSION="1.2.3"))

    [c] = discover_worker_contributions()
    assert c.plugin_id == "widget"
    assert c.version == "1.2.3"
    assert [s.name for s in c.suites] == ["widget-cpu-v1"]
    assert sorted(c.job_executors) == ["widget_run"]
    assert c.error == ""


def test_a_plugin_that_cannot_import_is_isolated_not_fatal(worker_plugins):
    """A worker host is usually unattended: one broken plugin must not stop
    the agent validating and running everything else — but it must be
    visible, or an operator debugging a placement failure has nothing."""
    worker_plugins("broken", None, value="_missing_module_entirely")
    worker_plugins("widget", _module(SUITES=[_Suite("widget-cpu-v1")]))

    broken, widget = discover_worker_contributions()
    assert "ModuleNotFoundError" in broken.error
    assert broken.suites == ()
    assert [s.name for s in widget.suites] == ["widget-cpu-v1"]


def test_non_callable_executors_are_dropped_with_a_reason(worker_plugins):
    worker_plugins("sloppy", _module(JOB_EXECUTORS={"a": "not a function",
                                                    "b": lambda p, w: None}))
    [c] = discover_worker_contributions()
    assert sorted(c.job_executors) == ["b"]
    assert "['a']" in c.error


def test_a_plugin_contributing_nothing_is_harmless(worker_plugins):
    worker_plugins("empty", _module())
    [c] = discover_worker_contributions()
    assert c.suites == () and c.job_executors == {} and c.error == ""


def test_the_agent_offers_the_baseline_suite_with_no_plugins(monkeypatch):
    """An agent with nothing installed still validates and takes core work."""
    monkeypatch.setattr("forge_sdk.worker.entry_points", lambda group: [])
    import importlib

    import apps.agent.suites as suites
    suites = importlib.reload(suites)
    assert [s.capability for s in suites.AGENT_SUITES] == ["baseline_execution"]
    assert suites.JOB_EXECUTORS == {}
    assert suites.plugin_report() == []


def test_an_unownable_job_type_fails_with_what_to_install(tmp_path, monkeypatch):
    """The honest failure: name the job type, list what this host can run,
    and say the fix is installing a distribution — not retrying."""
    import apps.agent.main as agent_main

    monkeypatch.setattr(agent_main, "JOB_EXECUTORS", {"widget_run": lambda p, w: None})

    class _Transport:
        def request(self, *a, **k):
            raise AssertionError("must fail before touching the coordinator")

    a = agent_main.WorkerAgent.__new__(agent_main.WorkerAgent)
    a._call = lambda *args, **kwargs: {}
    a.emit_event = lambda *args, **kwargs: None
    a.scratch = tmp_path

    with pytest.raises(RuntimeError) as exc:
        a._execute_attempt("attempt-1", {"job_type": "geometry_experiment",
                                         "payload": {}})
    message = str(exc.value)
    assert "geometry_experiment" in message
    assert "widget_run" in message          # what this host *can* run
    assert "Install the plugin" in message
