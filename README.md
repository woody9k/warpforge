# Forge

A platform for structured scientific investigation, and the computational
general-relativity domain it was built around.

**As of 2026-07-29 this repository is the platform** (`forge-platform`):
Forge Core, SAGE (governed research orchestration), the plugin SDK, the
Worker Fabric, the API and UI shell. It contains no physics. The spacetime
geometry and matter domains — the original Metric Forge and Matter Forge —
are plugins in
[woody9k/forge-experiments](https://github.com/woody9k/forge-experiments),
installed beside the platform and discovered through entry points. A
platform with no plugin still runs; installing the plugins is what puts
metrics, experiments and matter configurations on the page.

The description below is of the whole product, platform plus domains.

Metric Forge is **not a warp drive**. It is a numerical and symbolic research
system whose first responsibility is to reproduce established results
correctly. The v0.1 acceptance criterion: automatically reproduce validated
results for known warp-metric families, with a reproducible report showing
agreement within declared tolerances.

## What the metric pipeline (v0.1) does

* Defines metrics in a restricted, schema-validated YAML format
  (no code execution — see [docs/threat-model.md](docs/threat-model.md)).
* Computes the full tensor chain symbolically: inverse metric, determinant,
  Christoffel symbols, Riemann, Ricci, Ricci scalar, Einstein tensor, implied
  stress-energy tensor `T_μν = G_μν/8π` (geometrized), Kretschmann scalar.
* Evaluates NEC / WEC / SEC / DEC over Eulerian and sampled observers, with
  the honest four-way outcome: confirmed violation / no violation detected /
  inconclusive / failed.
* Reproduces published results for four metric families
  (see [docs/validation-report.md](docs/validation-report.md)):
  * **Minkowski** — all curvature tensors identically zero (exact).
  * **Schwarzschild** — vacuum identities exact; Kretschmann ≡ 48 M²/r⁶.
  * **Alcubierre (1994)** — Eulerian energy density matches eq. 19 to
    ~1e-13 relative; known NEC/WEC violations confirmed on the grid.
  * **Natário (2002)** — zero-expansion property proven symbolically;
    known WEC violation confirmed.
* Stores every experiment with complete provenance (metric content hash,
  spec hash, source commit, image digest, dependency versions, seeds,
  artifact checksums) in a self-contained, exportable bundle.
* Runs parameter studies through symbolic and numerical workers on a queue.
* Serves a restrained browser UI (Home | Experiments ▾ | SAGE | Admin):
  metric library, experiment builder, and a results view with a
  plain-language verdict, a glossary of what each status means, an
  instrumented energy-density heatmap, and a Compare Runs view that fits a
  scaling law across a parameter sweep. **Experiments ▾ is a menu built from
  the installed plugins** — each experiment gets its own page and its own tab
  strip, and installing a plugin adds an entry with no UI change.

## Matter Forge (v0.2)

The first major enhancement: physically parameterized configurations —
matter, rotation, and quantum-vacuum boundaries — compiled into
stress-energy contributions and evaluated through a staged solver funnel.
v0.2.0 ships the parallel-plate Casimir vertical path end to end
(literature-benchmarked: 13.0 Pa attraction at 100 nm) and the rotating
classical-matter validation case (shell theorem exact, Lense–Thirring frame
dragging with r⁻³ falloff and counter-rotation cancellation), plus
versioned mutations with full lineage. Every result carries a C0–C6
confidence label and a five-part energy account — locally negative vacuum
energy is never shown without the positive total-system context. Search
campaigns validate but do not execute yet; execution is explicitly gated
(see [docs/matter-forge-design.md](docs/matter-forge-design.md) §9).

```bash
# ships with the matter plugin, in the forge-experiments repository
python ../forge-experiments/plugins/matter/scripts/run_matter_demo.py
```

## Worker Fabric (v0.3)

Warp Forge runs as a managed, heterogeneous compute fleet: the coordinator
host auto-registers as a local worker (with control-plane reserves, and it
must pass self-tests before it is schedulable), and remote hosts enroll with
one-time tokens and per-host Ed25519 certificates over an outbound-only,
signed agent protocol. The resource-aware scheduler leases jobs to eligible
workers by capability, architecture, and capacity; **worker-reported success
is evidence, not verdict** — the coordinator verifies checksums and re-runs
known-answer validation before any attempt completes. Verification
anti-affinity (`different_host`/`_backend`/`_architecture`) is a hard
scheduling filter, attempts are append-only, and no arbitrary remote shell
exists. Existing single-host use is unchanged. Design:
[docs/worker-fabric-design.md](docs/worker-fabric-design.md); protocol:
[docs/fabric-protocol.md](docs/fabric-protocol.md); operations:
[docs/fabric-runbook.md](docs/fabric-runbook.md).

**Adding a worker host** is a one-liner served by the coordinator (shown on
the Admin → Workers page with a freshly generated token). Linux / macOS:

```bash
curl -fsSL http://<coordinator>:8000/install/agent.sh | bash
```

Windows (PowerShell — native CPU worker, no WSL required):

```powershell
powershell -ExecutionPolicy Bypass -c "irm http://<coordinator>:8000/install/agent.ps1 | iex"
```

The installer runs an eligibility preflight, verifies a checksummed source
bundle, creates an isolated venv, enrolls, waits for your approval, runs
capability self-tests, and offers to daemonize (systemd on Linux, launchd
hint on macOS, a Scheduled Task on Windows) so the agent survives reboots.

```bash
python scripts/run_fabric_demo.py   # §36 heterogeneous small-lab demonstration
```

## SAGE (v0.4)

SAGE (Scientific Agentic Guidance and Experimentation) is a bounded,
auditable AI research orchestrator layered on top: it proposes falsifiable
hypotheses, designs baseline-plus-mutation experiment plans, and interprets
validated results — while Warp Forge remains the sole authority on validity.
Every iteration passes two human gates (hypothesis review, hash-bound plan
approval), every model call and tool attempt is audited, claims are enforced
against a 6-level evidence ladder in code, and evidence is re-verified
artifact-by-artifact before a claim can cite it. It defaults to a
deterministic mock model provider (no keys, CI-runnable); behind the same
interface sit a hosted Anthropic provider (`FORGE_SAGE_PROVIDER=anthropic`,
`pip install -e ".[llm]"`) and a local OpenAI-compatible one
(`FORGE_SAGE_PROVIDER=local` against Ollama/LM Studio/llama.cpp/vLLM — zero
marginal cost, fully offline), neither of which has yet been exercised against
a live endpoint. Its loop produces level-1 observations; a
director-triggered repeat re-runs the plan and, if the observables reproduce
within a declared tolerance (checked arithmetically, not by a model), promotes
the claim one rung to level 2. Levels 3+ need a convergence study and
independent reproduction, and stay unreachable.

SAGE is **not** an autonomous physicist or a discovery engine, and it cannot
open the campaign-search gates. See
[docs/sage-design.md](docs/sage-design.md) and the honest S-entries in
[docs/limitations.md](docs/limitations.md).

```bash
FORGE_EAGER=1 python scripts/run_sage_demo.py   # the full governed loop, narrated
```

## Quick start (Docker)

Docker is the portable path: it brings up Postgres, Redis, the API/UI, both
Celery workers and a worker agent, and runs the migrations for you (core
chain plus each installed plugin's own branch).

Docker is the only host requirement — no Python, no pip. The platform image
ships **no physics**, so clone the experiments repo beside it and stage its
plugins into the image:

```bash
git clone git@github.com:woody9k/warpforge.git
git clone git@github.com:woody9k/forge-experiments.git
cd warpforge
scripts/forge-plugins.sh ../forge-experiments   # builds + stages the plugin wheel
scripts/forge-up.sh --build
```

`forge-plugins.sh` builds the wheel in a throwaway container when the host has
no Python with pip, and never writes into your checkout.

**Sign in.** Authentication is required by default. The first start creates one
administrator and logs its password **once**:

```bash
docker compose logs api | grep 'first administrator'
```

Set `FORGE_ADMIN_USERNAME` and `FORGE_ADMIN_PASSWORD` before the first start to
choose them yourself and keep the password out of the log entirely.

**Approve the local worker.** The stack runs a real worker agent, which enrolls
over the ordinary API and waits for a human like any other host. Open
Admin → Workers and approve `forge-local` once; it then self-tests and becomes
schedulable. Until you do, the fleet is honestly empty.

Then open <http://localhost:8000>. Select a metric, configure parameters and
a 2-D grid slice, submit, and watch it run through the symbolic and numerical
workers. Export the reproducible bundle from Experiments → Spacetime Geometry → Runs & Results.

| script | what it does |
|---|---|
| `scripts/forge-up.sh` | start the stack; waits for health and prints the URLs. `--build` after code changes |
| `scripts/forge-down.sh` | stop it. **Keeps** the database, bundles, keys and stored credentials |
| `scripts/forge-clean.sh` | stop it and **destroy** all three volumes. Prompts first; irreversible |
| `scripts/forge-status.sh` | container states, API health, and where the volumes live |

`FORGE_PORT=8100 scripts/forge-up.sh` moves the stack off port 8000.

**Signing in.** Authentication is required by default (`FORGE_AUTH`). On the
first start the API creates one administrator and logs its password **once**
— watch `docker compose logs api`, or set `FORGE_ADMIN_USERNAME` and
`FORGE_ADMIN_PASSWORD` to choose them and keep the password out of the logs.
Scripts use a bearer token minted from the UI. Roles are `admin`, `member`
and `viewer`; see `docs/admin-guide.md` §4.1.

The stack publishes on **every interface** by default, so it is reachable from
other machines at `http://<this-host>:8000` — convenient on an isolated lab
network. Authentication now costs an attacker a credential rather than
nothing, but **it is not TLS**: sessions and tokens travel in the clear. Set
`FORGE_BIND=127.0.0.1` to restrict it to the host and reach it over an SSH
tunnel, or front it with a TLS-terminating proxy. `forge-up.sh` prints which
of the two bindings you have.

Three named volumes hold everything that must outlive a container: `pgdata`
(the database), `experiments` (bundles), and `forgedata` (the fabric CA key,
per-agent keys, the artifact-upload secret and the SAGE provider master key).
Destroying `forgedata` makes every credential stored through the SAGE admin
screen permanently undecryptable — the ciphertext lives in Postgres, the key
lives here, and you need both. See `docs/admin-guide.md` for backup guidance.

By default SAGE runs on the deterministic mock provider, so the stack comes up
with no API key and no network egress. Select a real provider with
`FORGE_SAGE_PROVIDER`, or store a key on the SAGE admin screen. The image
ships the `anthropic` SDK so a stored key has a client to use — but note that
neither HTTP provider has yet been exercised against a live endpoint
(`docs/limitations.md` S1a/S1c), and the built-in provider test only
*constructs* the provider, it does not call the API.

## Quick start (local, no Docker)

```bash
python3.12 -m venv .venv && . .venv/bin/activate
pip install -e ".[service,dev]"

# the domains are plugins; install them beside the platform for the full product
git clone git@github.com:woody9k/forge-experiments.git ../forge-experiments
pip install -e ../forge-experiments

# run the validation suite (states its tolerances in the output records)
pytest

# run an experiment from the CLI — the script ships with the geometry plugin
GEO=../forge-experiments/plugins/geometry/scripts/run_experiment.py
python $GEO schwarzschild -p mass=1.0
python $GEO alcubierre -p velocity=0.5 \
    --bounds x=-2:2 y=-2:2 --resolution 32 --slice t=0 z=0

# or run the API + UI in eager mode (no Redis/Postgres needed)
FORGE_EAGER=1 uvicorn apps.api.main:app --reload
```

## What it looks like

The Runs & Results view with the reproduced Alcubierre negative-energy ring
(plain-language verdict, validations with residuals and tolerances,
energy-condition report, instrumented heatmap with axes and colorbar):

![Runs & Results](docs/screenshots/results.png)

More: [sign in](docs/screenshots/sign-in.png) ·
[home](docs/screenshots/home.png) ·
[metric library](docs/screenshots/library.png) ·
[experiment builder](docs/screenshots/builder.png) ·
[matter configurations](docs/screenshots/matter.png) ·
[Admin → Workers](docs/screenshots/admin-workers.png) ·
[SAGE research graph](docs/screenshots/sage-graph.png) ·
[SAGE timeline](docs/screenshots/sage-timeline.png)

The views other than *sign in* were captured before authentication shipped,
so they predate the identity strip now in the header; what they show inside
each view is unchanged.

## Repository map

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full design.

**Start here, depending on who you are:**

* [docs/user-guide.md](docs/user-guide.md) — **using** the platform: walkthroughs, and how to read a result (`ResultQuality`, C0–C6 confidence, the 1–6 claim ladder) and how much to trust it
* [docs/admin-guide.md](docs/admin-guide.md) — **operating** it: deployment topology, every `FORGE_*` variable, the state that must survive a restart, backups, security posture, troubleshooting
* [docs/api.md](docs/api.md) — the HTTP API, audited endpoint-by-endpoint against the routers

Reference:

* [docs/metric-definition-spec.md](docs/metric-definition-spec.md) — metric file format
* [docs/matter-forge-design.md](docs/matter-forge-design.md) — Matter Forge subsystem design (genome/phenotype, Casimir scope, solver funnel, search gating)
* [docs/matter-configuration-spec.md](docs/matter-configuration-spec.md) — matter configuration file format
* [docs/worker-fabric-design.md](docs/worker-fabric-design.md) — Worker Fabric subsystem design (identity, scheduler, protocols, integrity)
* [docs/fabric-protocol.md](docs/fabric-protocol.md) — agent wire protocol
* [docs/fabric-runbook.md](docs/fabric-runbook.md) — fleet operations runbook
* [docs/validation-report.md](docs/validation-report.md) — scientific validation report
* [docs/threat-model.md](docs/threat-model.md) — security analysis
* [docs/backlog.md](docs/backlog.md) — v0.2 backlog and open questions
* [docs/limitations.md](docs/limitations.md) — known limitations, honestly stated

## Principles

Scientific rigor; solver independence; AI is not the authority; explicit
uncertainty (every result carries a quality label); **fail loudly** — no
silent coercion of invalid metrics, singular matrices, or NaN grids.

## License

MIT.
