# Worker Fabric operational runbook

Operational procedures for a small-lab Warp Forge fleet. Assumes the
single-host or small-lab deployment profile (docs/worker-fabric-design.md
§14, ARCHITECTURE §12).

## Enrolling a worker (one-liner installer — recommended)

1. In the Admin → Workers view (or via the API below), generate a one-time
   enrollment token. It is shown **once** and stored only as a sha256 hash.
2. On the new host, run the one-liner shown on the Admin → Workers page:
   ```bash
   curl -fsSL http://coordinator:8000/install/agent.sh | bash
   ```
   The installer: checks prerequisites (Python ≥ 3.12, venv, tar) without
   installing system packages; downloads the agent source bundle and
   **verifies its sha256**; creates an isolated venv under
   `~/.warp-forge-agent`; runs the interactive host-eligibility preflight
   (CPU/RAM/scratch/arch/coordinator reachability) and asks to proceed;
   prompts for the token (from `/dev/tty`, so it works piped); enrolls and
   polls while you approve the host; runs capability self-tests; then
   offers to install and start a **systemd service** so the agent survives
   reboots (system unit as root; user unit otherwise, with a
   `loginctl enable-linger` hint). Non-interactive form:
   ```bash
   curl -fsSL http://coordinator:8000/install/agent.sh | \
     bash -s -- --token <token> --yes --daemon
   ```
   Other flags: `--name`, `--prefix`, `--no-daemon`, `--coordinator`.
3. Approve the pending host in the Admin → Workers view (verify the certificate
   fingerprint out-of-band for hosts you don't physically control):
   ```bash
   curl -sX POST http://coordinator:8000/api/v1/workers/<id>/approve \
     -H 'content-type: application/json' -d '{"note": "lab bench 3"}'
   ```
4. The agent picks up its certificate, pushes inventory, self-tests, and
   becomes `ready`. The token is permanently consumed. The unit file is
   always written to `<prefix>/warp-forge-agent.service` even with
   `--no-daemon`, so you can install it later.

**Trust note:** `curl | bash` is trust-on-first-use of the coordinator
origin. On anything beyond a trusted LAN, front the coordinator with TLS
before using the installer, or download and inspect the script first — it
is short, and it only ever writes inside its prefix plus (with your
approval) one systemd unit. The bundle checksum protects transfer
integrity within that trust decision.

## Enrolling a Windows worker

Windows hosts are first-class CPU workers (the agent is pure Python with an
outbound-only HTTP client; all dependencies ship Windows wheels). From
PowerShell on the new host:

```powershell
powershell -ExecutionPolicy Bypass -c "irm http://coordinator:8000/install/agent.ps1 | iex"
```

Same flow as Linux: prerequisite checks (Python ≥ 3.12 — if missing the
installer prints `winget install Python.Python.3.12` and stops rather than
installing anything), bundle download with `Get-FileHash` sha256
verification, isolated venv under `%USERPROFILE%\.warp-forge-agent`,
interactive preflight, token prompt, enroll → approve → self-tests.
Because `iex` cannot take arguments, options are environment variables:
`WARP_FORGE_ENROLL_TOKEN`, `WARP_FORGE_AGENT_NAME`, `WARP_FORGE_AGENT_HOME`,
`WARP_FORGE_YES=1`, `WARP_FORGE_DAEMON=1|0` (the Admin → Workers page emits the
token-prefixed form for you).

**Daemonization** uses a Windows Scheduled Task named `WarpForgeAgent`
running `<prefix>\agent-start.ps1`: from an elevated PowerShell it registers
at **system startup** (runs as SYSTEM with nobody logged in); unelevated it
registers at **your logon**. Manage it with:

```powershell
schtasks /Query /TN WarpForgeAgent      # status
schtasks /End /TN WarpForgeAgent        # stop
schtasks /Delete /TN WarpForgeAgent /F  # remove
```

Windows workers report `windows-x86_64`, which means they also satisfy
`different_architecture` verification placement against your Linux fleet.
Note: the PowerShell installer's cmdlet flow and syntax are verified in CI
against real PowerShell; the full end-to-end path awaits a first run on
real Windows hardware — please report anything it gets wrong.

## Enrolling a worker (manual)

Install Python ≥ 3.12 deps from `docker/requirements-agent.txt`, fetch the
source, then:
```bash
python -m apps.agent.main --coordinator https://coordinator:8000 \
  --enroll-token <token> --name forge-cpu-20 --state-dir ~/.forge-agent
```
The agent generates its Ed25519 keypair locally (the private key never
leaves the host), enrolls, waits in `pending_approval`, and continues as
above once approved.

## Capability self-tests

A capability is never schedulable on detection alone. The agent runs its
suite (`symbolic-cpu-v1`, `numerical-cpu-v1`, …) and submits evidence; the
coordinator re-checks assertions and residuals before flipping the
capability to `ready`. Re-run on demand:
`POST /api/v1/workers/<id>/validate` (F-6) or restart the agent.
Validation carries a TTL — expired capabilities are filtered out of
scheduling until re-validated.

## Day-to-day management

| goal | action |
|---|---|
| stop sending new work, finish current | `POST /workers/{id}/drain` |
| temporarily hold | `POST /workers/{id}/pause` → `/resume` |
| suspected compromise / bad results | `POST /workers/{id}/quarantine` (blocks auth immediately) |
| retire a host | `POST /workers/{id}/revoke` (terminal; certificate rejected henceforth). A running agent sees the 403, logs it and **stops on its own** — revocation is terminal in the state machine, so it does not retry |
| clear a retired host from the fleet view | `DELETE /workers/{id}`. Refused (`409`) only while the host is still serving or holds open leases — revoke it first. Jobs it ran are unaffected: each attempt keeps a snapshot of its execution environment and its results were pushed to the coordinator and re-verified there, so deleting the host costs its inventory and event history, not evidence |
| clear out accumulated test/decommissioned hosts | `POST /workers/prune` (or *Prune revoked workers* in the Admin → Workers view). Defaults to `revoked` hosts only and reports every host it skipped, with the reason |
| run a scheduling pass | `POST /scheduler/dispatch` — also runs automatically on every `POST /jobs` and on a background interval in the API process (`FORGE_FABRIC_SWEEP_S`, default 15 s). The Admin → Workers *dispatch* button remains for an on-demand sweep |
| inspect a worker | `GET /workers/{id}` (inventory, capabilities, leases, events) |
| trace a job | `GET /jobs/{id}` (full attempt tree) |

## Worker loss

Missed heartbeats (3 × 15 s) move a host to `suspect` (no new offers). After
the grace period its active leases expire, the attempt is recorded
`lease_expired` (never overwritten), partial artifacts are quarantined, and
the job is retried on a different host per its retry policy. A returning host
must re-heartbeat and re-validate expired capabilities before it is
schedulable again. Agent restart is idempotent — it reloads its identity and
reconciles active leases with the coordinator.

## Certificate authority

The fabric CA root key lives at `$FORGE_DATA_DIR/fabric-ca.key` (mode 0600).
Back it up with the same care as the database. Rotation (planned procedure):
issue a new root, cross-sign, re-issue worker certificates on next renewal,
retire the old root after all certificates roll over. For a home lab the
single-file root is an accepted risk (design risk #6); an HSM/offline root is
out of scope.

## Clock discipline

Request signatures and leases depend on a ±120 s clock window. Run NTP on
every host. Persistent `clock_skew_estimate_s` warnings in heartbeats
indicate drift; large skew will cause `timestamp outside window` auth
failures.

## Deployment profiles

* **Single-host**: API + coordinator + DB + Redis + the two Celery workers
  + a `local-agent` service (`docker-compose.yml`'s default). The local
  agent is an ordinary worker agent — same binary and same enrollment API as
  a remote host — that takes its enrollment token from a single-use file the
  coordinator writes into `FORGE_DATA_DIR`. **On first boot it arrives
  `pending_approval`: approve it once on Admin → Workers**, after which it
  self-tests, reaches `ready`, and `POST /api/v1/jobs` has somewhere to
  land. Until you approve it the fleet is empty by design.
  `/api/v1/experiments` is unaffected either way, since it always dispatches
  to the Celery workers regardless of Fabric fleet state.

  (Before 2026-07-30 the coordinator self-registered a host that nothing
  ever self-tested, so it sat at `validating` forever and the default stack
  had no schedulable Fabric capacity at all — F-14, now fixed.)
* **Small lab**: coordinator host + enrolled workers over the outbound-only
  agent API. Put a reverse proxy in front terminating mutual TLS (design
  F-U1); the app-level signatures remain as defense in depth.
* **Storage node** (F-8): object storage + bundle verification, no compute
  role.
* **Verification host**: independent backend/architecture, restricted
  scheduling (design F-U5 decides whether it also screens when idle).

## What is NOT in v0.3.0

No container runtime adapters yet (native adapter only — F-5), no package-
installing provisioners (validation-only plans — F-7), no MinIO data plane
(staging endpoint — F-8), no signed agent updates (F-11), no ARM agents in
production (documented path, untested hardware — F-9). Windows agents are
confirmed on physical hardware (F-10 closed 2026-07-26). Campaign-scale fabric
scheduling for Matter Forge search is gated with the other B-22 prerequisites.
The full limitation list is in docs/limitations.md.
