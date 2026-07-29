"""Agent installer distribution: script templating, bundle integrity,
bundle contents allowlist, and preflight behavior."""

import hashlib
import io
import sys
import tarfile
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("FORGE_EAGER", "1")
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/forge-test.db")
    monkeypatch.setenv("EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("FORGE_DATA_DIR", str(tmp_path / "data"))
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from fastapi.testclient import TestClient
    from apps.api.main import app
    with TestClient(app) as c:
        yield c


def test_installer_script_served_with_coordinator_url(client):
    r = client.get("/install/agent.sh")
    assert r.status_code == 200
    body = r.text
    assert "__COORDINATOR_URL__" not in body        # placeholder substituted
    assert "http://testserver" in body
    assert "set -euo pipefail" in body
    assert "sha256sum" in body                      # bundle verification present
    assert "systemd" in body


def test_bundle_checksum_matches_and_contents_are_allowlisted(client):
    bundle = client.get("/install/agent-bundle.tar.gz")
    assert bundle.status_code == 200
    digest = client.get("/install/agent-bundle.sha256").text.strip()
    assert hashlib.sha256(bundle.content).hexdigest() == digest
    # byte-determinism: sequential requests must serve identical archives
    # even when the commit is unknown and the bundle rebuilds per request
    again = client.get("/install/agent-bundle.tar.gz")
    assert hashlib.sha256(again.content).hexdigest() == digest

    with tarfile.open(fileobj=io.BytesIO(bundle.content), mode="r:gz") as tf:
        names = tf.getnames()
    # the agent needs these
    assert any(n.startswith("apps/agent") for n in names)
    assert any(n.startswith("packages/forge_fabric") for n in names)
    assert "pyproject.toml" in names
    # ...and no longer carries a domain: the pipelines that execute jobs
    # belong to plugins, which a worker host installs separately (backlog
    # P-3 decides how). A bundle that shipped one would be shipping physics
    # the platform no longer has.
    assert not any(n.startswith("packages/forge_math") for n in names)
    assert not any(n.startswith("metrics/") for n in names)
    assert "docker/requirements-agent.txt" in names
    # the agent must NOT receive service internals or secrets
    assert not any("store.py" in n for n in names)          # no DB layer
    assert not any(n.startswith("apps/api") for n in names)  # no service code
    assert not any(".forge-data" in n or "fabric-ca" in n for n in names)
    assert not any("__pycache__" in n for n in names)


def test_windows_installer_served_with_coordinator_url(client):
    r = client.get("/install/agent.ps1")
    assert r.status_code == 200
    body = r.text
    assert "__COORDINATOR_URL__" not in body
    assert "http://testserver" in body
    assert "Get-FileHash" in body                    # bundle verification
    assert "schtasks" in body                        # scheduled-task daemonization
    assert "winget install Python.Python.3.12" in body  # never installs, instructs


def test_windows_daemonization_verifies_before_reporting_success(client):
    """The first physical-Windows run (2026-07-26) hit a real bug: schtasks
    /Create failed with 'Access is denied', but the installer printed
    "registered ... and started" unconditionally, because it never checked
    whether the task actually exists afterward. The agent was consequently
    never running, and last_heartbeat stayed null forever with no visible
    sign anything was wrong.

    Two things must hold: success is reported only after independently
    verifying the task exists (not by trusting /Create or /Run's own exit
    code, which schtasks can report misleadingly), and the /TR action is a
    single plain quoted path with no nested quoting — building /TR from a
    compound "powershell.exe ... -File \"...\"" string handed to schtasks as
    one argument is the same class of native-argv quoting bug this file
    already documents for .Split() on Windows.
    """
    r = client.get("/install/agent.ps1")
    body = r.text

    # Verification happens by asking schtasks whether the task exists, not
    # by trusting /Create or /Run's own reported exit code.
    assert "schtasks /Query /TN $TaskName 2>&1 | Out-Null" in body
    assert "$registered = $LASTEXITCODE -eq 0" in body
    assert "if ($registered) {" in body
    # A failure must be visibly reported as a failure, with a concrete
    # foreground fallback the operator can run immediately.
    assert "FAILED" in body
    assert "start it yourself for now" in body  # manual-start fallback on failure

    # /TR points schtasks at a single quoted .cmd path — never at $StartCmd,
    # which contains an embedded escaped double-quote and is exactly what
    # broke on real hardware.
    assert "agent-start.cmd" in body
    assert "/TR $TaskAction" in body
    assert "/TR $StartCmd" not in body


def test_windows_architecture_supported():
    from forge_fabric.resources import _normalize_arch
    from apps.agent.preflight import SUPPORTED_ARCHES
    assert _normalize_arch("AMD64") == "windows-x86_64"
    assert "windows-x86_64" in SUPPORTED_ARCHES
    from apps.coordinator.fabric_runtime import NATIVE_PROFILE
    assert "windows-x86_64" in NATIVE_PROFILE.architectures


def test_artifact_paths_are_posix_style():
    """Windows Path.relative_to yields backslashes; the agent must send
    POSIX paths or the allowlist and URL routing break."""
    from pathlib import PureWindowsPath
    p = PureWindowsPath("bundle") / "arrays" / "grid.npz"
    assert p.relative_to("bundle").as_posix() == "arrays/grid.npz"


def test_ui_windows_oneliner_survives_outer_shell_interpolation(client):
    """The Workers-page copy button builds a token-carrying one-liner meant to
    be pasted at an *already open* interactive PowerShell prompt. If that
    outer -c argument is double-quoted, PowerShell treats it as an
    interpolating string and expands $env:WARP_FORGE_ENROLL_TOKEN itself --
    to empty, since it isn't set in that shell yet -- before the child
    process ever runs. What lands in the child's -c argument is a stray
    leading `=`, which errors out while the rest of the line (`irm ... |
    iex`) still executes, silently enrolling with no token. Reproduced live
    against a real PowerShell parser on 2026-07-27; the fix wraps the outer
    argument in single quotes, which never interpolate.

    The SPA has no test runner of its own (dependency-free vanilla JS), so
    this is a static-content regression on the served file rather than a
    functional one — it locks the *shape* of the fix in place.  The Workers
    page moved from the app.js monolith to js/views-core.js in the
    platform-split UI shell split; the served content is what matters.
    """
    body = client.get("/js/views-core.js").text
    assert "function onelinerTextWin" in body
    win_fn = body[body.index("function onelinerTextWin"):]
    win_fn = win_fn[:win_fn.index("\nfunction renderOneliner")]

    # The regression: a double-quoted -c argument containing a bare $env:
    # assignment. `-c "` immediately followed by a template literal that
    # embeds `$env:` unescaped is exactly the pattern that broke.
    assert '-c "$env:WARP_FORGE_ENROLL_TOKEN=' not in win_fn

    # The fix: single-quoted -c argument, with embedded quotes in the token
    # doubled per PowerShell's single-quoted-string escaping rule.
    assert "-c '$env:WARP_FORGE_ENROLL_TOKEN=" in win_fn
    assert "token.replace(/'/g," in win_fn


def test_daemon_stops_on_revocation_but_retries_on_quarantine(monkeypatch):
    """Revocation is terminal; quarantine is not. The loop must tell them apart.

    Making the loop survive transient outages (the test below) introduced a
    regression that only showed up live: a *revoked* worker retried forever.
    Before that change a 403 killed the process, which stopped it by accident;
    afterwards the agent hammered the coordinator every poll interval
    indefinitely, ignoring a definitive server verdict. `WorkerHostState.REVOKED`
    has no outgoing transitions, so retrying can never succeed.

    Quarantine returns the *same* 403 from the same endpoint but can
    transition back to VALIDATING, so it must keep retrying. Both observed
    live on 2026-07-26 against the running coordinator.
    """
    from apps.agent.main import AgentError, AgentRevoked, run_daemon
    from forge_fabric.entities import WorkerHostState

    # --- revoked: stop, cleanly, without exhausting the loop -------------
    class RevokedAgent:
        def heartbeat(self):
            raise AgentRevoked(
                'POST /api/v1/agents/heartbeat → 403: '
                '{"detail": "worker is revoked"}')

        def poll_and_execute_once(self):  # pragma: no cover - never reached
            raise AssertionError("must not poll after revocation")

    # The stub must *escape* the loop rather than sleep silently: if the
    # terminal-revocation handling regresses, AgentRevoked falls through to
    # the generic retry branch and this loops forever. Without a bail-out the
    # test would hang instead of failing — verified by reverting the handler,
    # which timed out rather than reporting. Fail fast and say why.
    slept = []

    def bail_out(seconds):
        slept.append(seconds)
        raise AssertionError(
            "a revoked agent must stop immediately, but the loop slept and "
            "retried — terminal revocation is being treated as transient")

    monkeypatch.setattr("apps.agent.main.time.sleep", bail_out)
    run_daemon(RevokedAgent(), poll_interval=5.0)  # returns; does not raise
    assert slept == []

    # --- quarantined: keep retrying --------------------------------------
    calls = []

    class QuarantinedAgent:
        def heartbeat(self):
            calls.append("heartbeat")
            raise AgentError(
                'POST /api/v1/agents/heartbeat → 403: '
                '{"detail": "worker is quarantined"}')

        def poll_and_execute_once(self):  # pragma: no cover - never reached
            raise AssertionError("unreachable while heartbeat fails")

    q_slept = []

    def fake_sleep(seconds):
        q_slept.append(seconds)
        if len(q_slept) >= 3:
            raise SystemExit("test done")

    monkeypatch.setattr("apps.agent.main.time.sleep", fake_sleep)
    with pytest.raises(SystemExit):
        run_daemon(QuarantinedAgent(), poll_interval=5.0)
    assert len(calls) == 3, "a quarantined agent must keep retrying"

    # --- lock the server-wording coupling --------------------------------
    # _call classifies on the state *value*, so if the API's 403 message ever
    # stops containing it, this fails here rather than silently turning a
    # terminal condition back into an infinite retry.
    assert WorkerHostState.REVOKED.value == "revoked"
    assert WorkerHostState.QUARANTINED.value == "quarantined"


def test_daemon_loop_survives_a_transient_coordinator_outage(monkeypatch):
    """Observed live on 2026-07-26: rebuilding the coordinator's container
    (a routine redeploy, ~90s of downtime) silently killed two already-
    enrolled Windows agents. heartbeat() propagated an unhandled connection
    error straight out of the persistent while-loop, so the whole daemon
    process died -- and because it was Scheduled-Task-triggered on logon, not
    on a crash, nothing brought it back. A daemon that dies the first time
    its server takes a normal restart defeats the entire purpose of
    daemonizing it.
    """
    from apps.agent.main import run_daemon

    calls = []

    class FlakyAgent:
        def heartbeat(self):
            calls.append("heartbeat")
            if len(calls) == 1:
                raise ConnectionError("coordinator unreachable (simulated outage)")

        def poll_and_execute_once(self):
            calls.append("poll")
            return None

    sleeps = []

    def fake_sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) >= 3:
            raise SystemExit("test done")  # the only way out of an infinite loop

    monkeypatch.setattr("apps.agent.main.time.sleep", fake_sleep)

    with pytest.raises(SystemExit):
        run_daemon(FlakyAgent(), poll_interval=5.0)

    # The failed first heartbeat must not have stopped the loop: a second
    # iteration ran (heartbeat again, then poll), proving the exception was
    # caught and the daemon kept going rather than dying silently.
    assert calls == ["heartbeat", "heartbeat", "poll", "heartbeat", "poll"]
    assert sleeps == [5.0, 5.0, 5.0]


def test_preflight_reports_eligibility(client):
    from apps.agent.preflight import run_preflight
    eligible, checks = run_preflight("http://testserver-nonexistent:1")
    names = {c["name"]: c for c in checks}
    assert names["python_version"]["ok"]
    assert not names["coordinator"]["ok"]           # unreachable → hard fail
    assert eligible is False
    eligible2, checks2 = run_preflight(None)
    assert eligible2 is False                       # no coordinator URL → not eligible
