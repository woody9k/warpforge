# CLAUDE.md — working guide for this repository

Onboarding + conventions for AI agents (and humans) working on this codebase.
Read this first. It is self-contained: nothing here depends on machine-local
memory, so it travels with the repo to a new host.

## 1. What this project is

A computational general-relativity platform for defining, validating, and
exploring candidate spacetime metrics — and the physical configurations that
might produce them. It is a **rigorous numerical/symbolic research system**,
not a warp-drive product. Its first job is to reproduce established physics
correctly; only then does it generate or optimize novel candidates.

It has grown in four layers:

| version | name | what it adds |
|---|---|---|
| v0.1 | **Metric Forge** | metric definitions → symbolic tensor pipeline → energy conditions; reproduces Minkowski, Schwarzschild, Alcubierre, Natário |
| v0.2 | **Matter Forge** | physically parameterized configurations → stress-energy → predicted effects (Casimir, classical gravity); mutation + lineage |
| v0.3 | **Worker Fabric** | managed, heterogeneous, secure distributed execution across enrolled worker hosts |
| v0.4 | **SAGE** | governed research orchestration: hypotheses → human-gated approved plans → executed + re-verified evidence → level-1 claims, with skeptic veto, hard budgets, policy outside the model, and a full audit trail. SAGE chooses what to investigate; Warp Forge decides what is valid. Three providers ship (`mock` is the CI spine; `anthropic` and `local` are real and the local one has been driven against a live LM Studio); the active one is chosen on Admin → Providers. See `docs/sage-design.md` |

### Two repositories (as of 2026-07-29)

The platform and its science are now separate systems:

| repo | dist | contains |
|---|---|---|
| `woody9k/warpforge` (this one) | `forge-platform` | Forge Core, SAGE, the plugin SDK, fabric, API/UI shell, CLI, persistence. **No physics.** |
| `woody9k/forge-experiments` | `forge-experiments` | the geometry and matter domains as plugins, a third (`pendulum-lab`) written to the published contract as the worked example, their tests, and `docs/plugin-authoring-guide.md` |

**Each repository has its own CLAUDE.md.** If you are working on a domain,
read `../forge-experiments/CLAUDE.md` — it covers the plugin contract, the
domain gotchas (SymPy performance, the Natário trig trap, YAML 1.1) and the
traps specific to that side. This file stays the authority on shared
conventions, so that one points here rather than duplicating.

They meet only through `forge.plugins` entry points. Installing the
experiments dist beside the platform is what puts metrics, experiments and
matter configurations back on the page; a platform with no plugin still
serves its shell, API, fabric, SAGE and persistence. Anything domain-shaped
you are asked to change almost certainly belongs in the other repository.

### Naming (do not be confused)

- The **git repo / directory** is `WarpForge`; the **remote** is
  `github.com:woody9k/warpforge`.
- The **distribution name** (pyproject) is `forge-platform`. It *was*
  `metric-forge` before the split, and `forge_sdk.registry` still accepts the
  old name as a fallback — but a venv that still has `metric-forge` installed
  is stale and will bite you (see §7: it provides `packages/*` and no `apps`).
  Check with `pip list` before debugging anything cross-repo.
- The **UI header** says "Metric Forge"; the distributed subsystem is the
  "Warp Forge Worker Fabric". These are all the same product. Don't "fix"
  the naming.

## 2. Fresh-host setup

Requires Python 3.12+, Docker (for the full stack), Node (only if you touch
tooling — the UI is dependency-free vanilla JS). On a new machine:

```bash
git clone git@github.com:woody9k/warpforge.git
cd warpforge   # directory may be named WarpForge
python3.12 -m venv .venv
.venv/bin/pip install -e ".[service,dev]"

# The platform alone has no domains. For the full product, install the
# experiment plugins beside it (editable, so plugin edits need no publish):
git clone git@github.com:woody9k/forge-experiments.git ../forge-experiments
.venv/bin/pip install -e ../forge-experiments

.venv/bin/python -m pytest -q                # platform: expect 529 passing
cd ../forge-experiments && pytest -q         # plugins: expect 259 passing
# Run BOTH. No CI runs the second one — see §9.
```

The venv lives at `.venv/` in the repo root; all commands below assume
`.venv/bin/…`. There is no global install.

## 3. Everyday commands

```bash
# platform tests. 529 passing, ~2 min.  The slow symbolic work left
# with the geometry plugin, so `-m "not slow"` now deselects nothing here —
# it is the *plugin* suite (~8 min, or ~3 min with -m "not slow") that
# carries the warp-metric cost.
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest tests/unit tests/validation -q      # faster subset
.venv/bin/python -m pytest tests/integration/test_fabric_api.py -q

# the `postgres`-marked tests need a real server and skip without one (CI
# supplies a service container; there they fail rather than skip).
docker run -d --name pg -e POSTGRES_USER=forge -e POSTGRES_PASSWORD=forge \
  -e POSTGRES_DB=forge -p 55432:5432 postgres:16-alpine
FORGE_TEST_POSTGRES_URL=postgresql+psycopg2://forge:forge@localhost:55432/forge \
  .venv/bin/python -m pytest -m postgres -q

# CI uses a self-hosted runner (no GitHub-hosted Actions minutes). One-time
# setup on a Linux box with Docker + Python 3.12:
#   gh auth login   # or pass --token to the script
#   ./scripts/gh-runner-install.sh --daemon
# Re-run failed workflows from the Actions tab once the runner is online.

# check a plugin against the platform contract (backlog P-2). Reports
# failures (contract broken) and warnings (allowed but probably a mistake):
.venv/bin/python -m forge_sdk.testing --all
.venv/bin/python -m forge_sdk.testing geometry --strict

# run experiments / demos without the service stack.  The experiment
# scripts live with their plugins now (forge-experiments):
#   plugins/geometry/scripts/run_experiment.py schwarzschild -p mass=1.0
#   plugins/matter/scripts/run_matter_demo.py       # §34 Casimir vertical path
.venv/bin/python scripts/run_fabric_demo.py     # §36 heterogeneous fleet
FORGE_EAGER=1 .venv/bin/python scripts/run_sage_demo.py  # SAGE governed loop

# API + UI in eager mode (no Redis/Postgres, synchronous execution)
FORGE_EAGER=1 .venv/bin/uvicorn apps.api.main:app --reload
# then open http://localhost:8000

# full stack (Postgres + Redis + Celery workers + API). Prefer the helpers.
# The image ships no physics, so bundle the plugins first for a stack with
# domains (empty docker/plugins/ = a valid platform-only build):
scripts/forge-plugins.sh ../forge-experiments   # build + stage the wheel
scripts/forge-up.sh --build    # start; --build after code or plugin changes
scripts/forge-down.sh          # stop, keep all data
scripts/forge-clean.sh         # stop and DESTROY all three volumes (prompts)
scripts/forge-status.sh        # containers + health + volume locations
# NOTE: if host port 8000 is taken, use:  FORGE_PORT=8100 scripts/forge-up.sh

# database migrations. Core AND every installed plugin's branch (P-5):
# plain `alembic upgrade head` runs the platform's chain only, so a plugin's
# tables would be missing on any server database.
DATABASE_URL=sqlite:///./dev.db PYTHONPATH=. .venv/bin/python -m apps.coordinator.migrate
DATABASE_URL=sqlite:///./dev.db PYTHONPATH=. .venv/bin/python -m apps.coordinator.migrate --list
# after changing a SQLAlchemy model in apps/coordinator/store.py:
DATABASE_URL=sqlite:///./gen.db PYTHONPATH=. .venv/bin/alembic revision --autogenerate -m "msg"
```

Environment flags worth knowing: `FORGE_EAGER=1` (synchronous in-process
execution — used by tests and no-broker dev), `DATABASE_URL` (defaults to
`sqlite:///./forge.db`; compose uses Postgres), `EXPERIMENTS_DIR` (bundle
output), `FORGE_DATA_DIR` (fabric CA key + artifact secret + staging),
`FORGE_PORT` (compose host port), `FORGE_BIND` (compose bind interface;
defaults to `0.0.0.0` — the stack is reachable off-box with no auth unless
set to `127.0.0.1`), `FORGE_AUTH` (`required` by default — `off`
disables HTTP authentication for local dev; the first start creates an
admin and logs its password once unless `FORGE_ADMIN_USERNAME`/
`FORGE_ADMIN_PASSWORD` are set), `FORGE_BOOTSTRAP_ENROLLMENT_TOKEN=1` (mint a
single-use enrollment token into `FORGE_DATA_DIR` so the compose
`local-agent` service can enrol itself — the F-14 fix; the host still
needs one human approval),
`FORGE_PLUGINS_DISABLE=<id,…>` (disable installed plugins — e.g.
`geometry,matter` runs the bare platform; routes 404, tools/suites/tables/UI
sections withdraw cleanly),
`FORGE_FABRIC_SWEEP_S` (background fabric dispatch interval in seconds,
default 15; set `FORGE_DISABLE_FABRIC_SWEEP=1` to turn it off),
`FORGE_SAGE_PROVIDER` (an **optional pin** on the SAGE model provider —
`mock` (keyless, the CI spine), `anthropic`, or `local`. Normally the active
provider is chosen on Admin → Providers and stored in the database; this
overrides that and locks the screen's control. In compose it is a **bare
pass-through key** for exactly this reason: `${FORGE_SAGE_PROVIDER:-mock}`
would inject a value always, so the stored choice could never win),
`FORGE_SAGE_MODEL` (hosted model id, default
`claude-opus-5`; must be present in `MODEL_PRICES_USD_PER_MTOK`),
`ANTHROPIC_API_KEY` (read by the SDK only, never logged or persisted),
`FORGE_SAGE_LOCAL_BASE_URL` + `FORGE_SAGE_LOCAL_MODEL` (OpenAI-compatible
endpoint including `/v1`, and model id — both **required** for the `local`
provider, no defaults) and optional `FORGE_SAGE_LOCAL_API_KEY`,
`FORGE_SAGE_MOCK_SCRIPT` (JSON file scripting mock responses in tests),
`FORGE_SAGE_CLAIM_LEASE_S` / `FORGE_SAGE_CLAIM_WAIT_S` /
`FORGE_SAGE_CLAIM_POLL_S` (idempotency-claim lease, wait budget, poll
interval — defaults 6750 / 30 / 0.05 s; see `docs/sage-design.md` §7. The
lease default is coupled to `ModelPolicy.request_timeout_s` and must stay
longer than `request_timeout_s * (1 + max_retries)`, or a slow-but-alive
holder is preempted and its model call duplicated).

The `anthropic` provider needs the optional extra: `.venv/bin/pip install
-e ".[llm]"`. It is deliberately not installed in the test environment — the
whole suite must pass with no key and no network. The `local` provider needs
no extra (plain `httpx`) but does need a running OpenAI-compatible server;
its tests use `httpx.MockTransport`, so the suite still passes with no server
running. The `local` provider **has** been driven against a live
OpenAI-compatible server (LM Studio) — the first real HTTP request this
codebase ever made. The `anthropic` one still has not: see
`docs/limitations.md` S1a before trusting it against live wire formats.

## 4. Architecture map

Monorepo, dependencies flow strictly `apps → packages` (never reverse).
Packages are pure (no service/DB imports).

```
packages/
  forge_domain      domain-neutral platform entities + hashing (geometry
                    entities moved to forge_geometry; lazy compat shims remain)
  forge_sdk         plugin SDK: manifest, entry-point registry w/ failure
                    isolation, contribution points, restricted expression
                    parser (expressions.py — the security boundary),
                    selftest + task-type + SAGE-pack contracts
  forge_fabric      worker/job/lease entities + state machines, Ed25519 CA +
                    signed requests, enrollment tokens, scheduler, self-tests,
                    rate limiting  (v0.3)
  forge_sage        research-orchestration domain: programs, hypotheses, plans,
                    claims (1-6 ladder), evidence, budgets, policy, tool
                    allowlist, model-output schemas  (v0.4)
apps/
  api        FastAPI: main.py (experiments) + matter.py + fabric.py (admin) +
             agents.py (certificate-signed agent API) + install.py (installers)
  coordinator  runner.py (experiments), matter_runner.py, fabric_runtime.py
               (CA, local host registration, dispatch, verification), provenance,
               sage_{gateway,policy,tools,evidence,runtime,scheduler,reconciler}.py
  mcp        SAGE MCP adapter (S-5): server.py + tools_{geometry,matter,
             fabric,research}.py + resources.py; optional `mcp` SDK
  agent      apps/agent/main.py (outbound-only worker agent), preflight.py
  worker_symbolic / worker_numerical   generic Celery queue workers running
             plugin-registered task types (differ only by -Q queue)
  plugins    process-wide plugin registry accessor (get_registry) — the one
             view of installed plugins shared by API, MCP, workers, tests
  web/static  vanilla-JS SPA (index.html, app.js, style.css)
scripts/     run_fabric_demo.py, run_sage_demo.py, agent-install.sh,
             agent-install.ps1, forge-*.sh
prompts/     SAGE role prompts — shipped as package data under apps/prompts/
docs/        design docs, specs, threat model, runbook, validation report, backlog
tests/       unit / validation / convergence / integration
```

The single best doc to read next is **`ARCHITECTURE.md`** (whole platform),
then the subsystem design docs in `docs/` (`matter-forge-design.md`,
`worker-fabric-design.md`, `fabric-protocol.md`).

## 5. Non-negotiable principles (these are the point of the project)

Every change must preserve these. They are not style preferences; they are
what makes the platform scientifically credible.

1. **Established results before speculative search.** Known metrics are
   validated against published values before novel candidates are trusted.
2. **Fail loudly.** Never silently coerce invalid metrics, singular matrices,
   non-convergent results, or NaN/Inf into plausible output. NaN on a grid is
   flagged with the offending fraction, never masked or interpolated.
3. **Explicit uncertainty.** Every result carries its epistemic status —
   `ResultQuality` for metrics, `ConfidenceLevel` C0–C6 for matter results.
   The platform can never self-assign C6 (experimental) and needs an
   independent solver for C4.
4. **Reproducibility + provenance.** Every experiment/analysis/attempt writes
   a self-contained, checksummed bundle with source commit, dependency
   versions, hashes, and seeds. Same spec ⇒ byte-identical symbolic artifacts
   (tested).
5. **Untrusted input.** Metric/config files are hostile input: they go through
   the restricted parser (`forge_sdk.expressions`) — a token-level allowlist
   that runs before SymPy sees the string. Never `eval`, never `yaml.load`
   (use `safe_load`).
6. **Worker results are evidence, not verdict.** The coordinator re-verifies
   checksums and re-runs known-answer validation before an attempt completes.
   A worker cannot declare its own result valid or approve itself.
7. **No hidden fallback / no aggregate-only scores.** Score vectors are stored
   in full; Pareto, not a single fitness number.

## 6. Deliberate gates — DO NOT open these without the prerequisites

Two capabilities are intentionally disabled and return explicit errors. This
is a safety/rigor decision, not an oversight. Do not wire them up casually.

- **Matter Forge campaign execution** (`POST /api/v1/matter/campaigns`) returns
  **501**, gated behind backlog items **B-2** (independent solver
  verification — the *geometry* path shipped in v0.4 as `forge_verify`; the
  matter path is still open), **B-5** (geodesic/tidal diagnostics), **B-7**
  (quarantine/promotion workflow), **B-13** (worker capability enforcement),
  **B-18** (proper energy accounting). See `docs/matter-forge-design.md` §9.
- **Autonomous search generally.** Candidate generation stays separate from
  validation; generated candidates never enter trusted storage without the
  promotion path.

If asked to "turn on the search" or "make it find a warp drive," push back and
point at the gating list. That framing is explicitly out of scope.

## 7. Hard-won gotchas (I hit every one of these)

**Math / physics** — these live in the geometry plugin now
(forge-experiments); kept here because they are expensive lessons and the
plugin's docs inherit them.

- SymPy's `Matrix.inv()` (Gaussian elimination) takes **minutes to hours** on
  warp metrics. Use adjugate + per-entry `cancel` (already in
  `forge_math/pipeline.py`). This is why `SIMPLIFY_OP_BUDGET=40` in
  `apps/coordinator/runner.py` — larger metrics run unsimplified.
- Natário zero-expansion proof requires abstracting `sin`/`cos(theta)` as free
  symbols, else `cancel` divides by `sin(theta)` and produces spurious
  `Piecewise` on the polar axis. Same trap bites anything that simplifies a
  quotient near a coordinate-degenerate locus — `forge_verify` handles it in
  two places: `reduce_expr` discards a `simplify` result that *introduced*
  `Piecewise`, and the equivalence ladder tries the trig-abstracted rung
  before plain `simplify`.
- `sqrt(x**2)` evaluates to `Abs(x)` in SymPy, and `Abs` derivatives drag
  `sign()` through everything downstream until simplification diverges. The
  tetrad builder strips it (positive branch = frame orientation choice) —
  this was the difference between a 0.4 s Schwarzschild and a hang.
- YAML 1.1: `1.0e10` parses as a **string**; write `1.0e+10` (signed exponent).

**Persistence / service**
- **PostgreSQL JSON columns reject NaN/Inf.** Keep non-finite floats out of
  persisted Pydantic models (use `None` + a C0/failure label). `store.py` has a
  `_finite_json` transport guard — the real fix is upstream in the data model.
- FastAPI startup: use `app.router.lifespan_context`, not the deprecated
  `@app.on_event`.
- Docker: named volumes inherit ownership from the image path — the Dockerfile
  `chown`s `/data` for the non-root `forge` user. Bundle/CA writes fail
  otherwise.
- **Anything the app writes outside a named volume is lost on rebuild, and some
  of it is unrecoverable.** `FORGE_DATA_DIR=/data/fabric` went unmounted for a
  while: a rebuild regenerated the fabric CA (invalidating every enrolled
  worker) *and* the SAGE provider master key, which orphans stored credentials
  for good — the ciphertext is in Postgres, the key was on the container layer.
  It is on the `forgedata` volume now. When you add state, add the volume.
- **Compose env vars that point at moved directories rot silently.**
  `METRICS_DIR: /app/metrics` survived the cutover in docker-compose.yml,
  so the API (which reads the metric library from plugin package data)
  listed all four metrics while the *workers* failed every run with
  "unknown metric" — the override pointed at a directory that left with the
  domain. Caught only by running an experiment in a live stack.
- **New runtime data directories must be added to `docker/app.Dockerfile`'s
  COPY list.** `prompts/` was missing for several merges, so SAGE raised
  `FileNotFoundError: /app/prompts/sage/planner.md` on the first hypothesize
  step — in Docker only. The test suite never caught it because it runs from a
  source checkout where the path exists.
- `docker/requirements.txt` is a hand-maintained parallel to `pyproject.toml`.
  Optional extras are *not* installed unless listed there; `anthropic` is (the
  in-app credential screen needs it), `voyageai` and `mcp` deliberately are not.
- **Do not leave `mcp` installed in `.venv`.** `test_sage_mcp.py` asserts the
  no-SDK posture (the suite must pass with no key, no network and no MCP SDK),
  so installing the extra to try the server out turns that test red. Install
  it, use it, then `pip uninstall -y mcp`.
- **In compose, a bare `VAR:` is not the same as `VAR: ${VAR:-}`.** The second
  always injects an *empty string*, and empty is not unset: an empty
  `FORGE_SAGE_EMBEDDER` raises `EmbedderUnavailable`, and an empty
  `FORGE_SAGE_CLAIM_*_S` raises "is not a number". Pass-through vars are bare
  keys so compose omits them entirely when the host has not set them.

  A **second, worse failure mode** of the same line showed up in #91:
  `FORGE_SAGE_PROVIDER: ${FORGE_SAGE_PROVIDER:-mock}` injects a *valid*
  value always, so the environment pin was permanently set, the stored
  provider choice could never win, and the new Providers control would have
  rendered locked forever. Nothing raises — the feature ships, its tests
  pass, and it does nothing in the only deployment anyone runs. Whenever a
  setting gains a non-environment source, check compose is not still forcing
  the environment one.
- **When a value becomes storable, grep for every place that reads it from
  the environment.** #91 moved the active SAGE provider into the database;
  `/api/v1/health` kept doing `os.environ.get("FORGE_SAGE_PROVIDER", "mock")`
  and so reported `mock` on a stack demonstrably running `local` (#92). Two
  endpoints, two answers, and the wrong one was the reassuring one. The suite
  had no assertion on that field at all — it was found by curling the live
  stack. The generalisable move is a `git grep` for the variable name the
  moment the source of truth changes, not after.
- `docker compose up` has no `--build-arg`; build args go in the compose
  file's `build.args`. `FORGE_SOURCE_COMMIT` is wired that way and stamped by
  `forge-up.sh` — left at its `unknown` default it is still *truthy*, so
  `provenance.source_commit()` short-circuits before its git fallback and
  every bundle records `source_commit: unknown`.
- Scripts that source `forge-common.sh` must set `set -euo pipefail` and
  resolve `SCRIPT_PATH` with `readlink -f` **before** the source line, or a
  failed source runs on unguarded in whatever directory the caller was in.
- Never hardcode the compose project name. `COMPOSE_PROJECT_NAME` overrides
  the file's `name:`, and a hardcoded guess made `forge-clean` tell an
  operator to hand-delete an unrelated stack's volumes — including its CA key
  and provider master key.
- Verify Docker changes against Postgres, not just the SQLite test path. The
  suite runs on SQLite, so Postgres-only faults (JSON NaN rejection, migration
  ordering, schema ownership) are invisible to it. The tests marked `postgres`
  exist for this and need a server:
  `FORGE_TEST_POSTGRES_URL=postgresql+psycopg2://… pytest -m postgres`. They
  skip locally without it and **fail** rather than skip when `CI` is set.
- **Alembic owns the schema of every server database; `create_all` is the
  SQLite dev path only.** `store.engine()` raises `UnmanagedSchemaError` on a
  Postgres database with no `alembic_version`. Do not "helpfully" restore the
  unconditional `create_all`: it writes no version row, so any table it makes
  is one Alembic can never manage. Two ways that used to bite (both now
  covered in `tests/integration/test_schema_ownership.py`) — an unmigrated
  database opened by an app process first, and, subtler, a database stamped at
  an *older* revision where `create_all` materialises exactly the tables the
  next migration was going to add. The second is what actually produced
  `relation "sage_approvals" already exists` at `afd4a495a7c7`.

- **A git worktree tests the main checkout's `packages/` unless you pin
  PYTHONPATH.** The venv's editable install resolves `forge_*` from the main
  checkout path while `apps/` resolves from cwd — a worktree run can
  green-light stale package code. Run
  `PYTHONPATH="$PWD/packages" .venv/bin/python -m pytest …` from the
  worktree and verify with `python -c "import forge_domain; print(forge_domain.__file__)"`.
- **Stacked PRs merge into their base *branch*, not main, unless retargeted.**
  Merging a stack whose PRs are based on each other (without branch
  auto-delete) landed only the bottom PR on main; the rest sat merged into
  stale branches and needed a cherry-pick recovery (#51). Retarget each PR's
  base to main right after its predecessor merges, and verify main's *tree*
  after merging — not the PR state.
- **The plugin registry is process-wide and memoized**
  (`apps/plugins/registry.get_registry()`); `sage_policy.authorize`,
  fabric verification, and the store bootstrap all ensure it lazily, so any
  entry path sees synced tool specs/suites/metadata. Tests that change
  `FORGE_PLUGINS_DISABLE` must `reset_registry()` (the app-module purge
  pattern does this implicitly); forge_sage/fabric registries re-sync from
  core-only on every rebuild, so disabled plugins leave no stale entries.
- **LM Studio rejects `response_format={"type":"json_object"}`** — it
  answers `'response_format.type' must be 'json_schema' or 'text'`. The local
  provider led with `json_object` on the reasoning that `json_schema` support
  is inconsistent, which meant every call against the one server this
  codebase has ever used ran **unconstrained**. It now walks a ladder
  (`json_schema` → `json_object` → unconstrained), demoting once per
  rejection and recording it.
- **Send local servers the *full* pydantic schema, not `to_api_schema()`.**
  That reduction exists for the hosted API's subset and strips `minItems`
  among others. Sent to a constrained local decoder it produced schema-valid
  output with **empty required lists**, which then failed post-validation:
  the model obeyed the schema it was given, and the constraint it violated
  had been removed on the way out.
- **`loaded_context_length` is not `max_context_length`.** A model card
  saying 262144 means nothing if LM Studio loaded it at 8192; that cap
  covers prompt + reasoning + answer together and silently overrides
  `max_output_tokens`. Reasoning models then return `finish_reason='length'`
  with empty content. Check `GET /api/v0/models` on the server, not the card.
- **Mock-provider behavior keys off *context*, not prompt text** — composing
  SAGE domain packs into role prompts changed every prompt hash and zero
  mock-script goldens, by design. Prompt-text edits are cheap; context-shape
  edits are the ones that break the §21 loop.

- **A multi-root `[tool.setuptools.packages.find] where = [...]` silently
  breaks editable installs.** Two source roots pushed setuptools into a
  copy-based editable install that omitted subpackages *and* package data,
  so the plugin registered and then failed on first use. Use an explicit
  `package-dir` map; it also keeps editable installs pointing at the source
  tree, which is what makes plugin development a no-publish loop.
  This bit **forge-experiments** (two plugin roots). The platform's own
  `where = ["packages", "."]` is fine and was verified 2026-08-01 — wheel
  and editable install both carry all 67 `apps` modules plus the SPA,
  prompts and migrations. Don't "fix" it on the strength of the paragraph
  above; check first.
- **A stale editable install shadows the repo and only fails from another
  directory.** This venv still held `metric-forge` (the pre-split dist name)
  after the rename to `forge-platform`. That install exposed `packages/*`
  but **no `apps`**, which is invisible from a WarpForge checkout — cwd
  supplies `apps` — and fatal from anywhere else: the forge-experiments
  suite failed 52 tests with `ModuleNotFoundError: No module named 'apps'`
  raised from a fixture that had just purged `sys.modules`, which reads like
  a test-isolation bug and is not one. If the cross-repo suite errors *en
  masse* on imports, check `pip list` for the old dist name and reinstall
  (`pip uninstall metric-forge && pip install -e ".[service,dev]"`) before
  debugging anything. Verify with an import from `/tmp`, never from the
  checkout.
- **Non-module files must be declared as package data or the wheel ships
  without them, silently.** The SPA was missing from every platform wheel
  until `web/static/*` was added to `[tool.setuptools.package-data]`: the
  static mount is guarded by `os.path.isdir`, so a missing directory means
  no mount, no error, an API that answers perfectly, and a browser that
  gets a 404. Found by driving the *installed* platform in a browser, not
  by any test.
- **The migration chain is package data too.** `migrations/` sat at the repo
  root, so the platform wheel shipped none of it and an installed platform
  could not migrate its own database — the Docker image only worked because
  the Dockerfile `COPY`d the directory. It lives under `apps/migrations/`
  now. A plugin's own branch (backlog P-5) is package data of *that* plugin
  for the same reason; declare `migrations/*.py`, `migrations/*.mako` and
  `migrations/versions/*.py` or the wheel ships a plugin with no schema.
- **Anything a plugin needs at runtime must be package data, not a
  repo-root directory.** The SAGE prompts were read from the repo root, so
  an installed platform could not run its own governed loop until they
  moved under `apps/prompts/` and resolved through `importlib.resources`.
  The recorded `prompt_path` stayed the same string — it is provenance on
  every ModelRun.
- **The `del sys.modules["apps.*"]` fresh-environment pattern must purge
  plugin modules too.** Plugin modules bind platform services (store
  session, bundle paths) at import; dropping only `apps.*` leaves them
  pointing at the previous test's engine — silent cross-test contamination,
  not an error. Same trap for a test that does `import x.store as s` at
  module level: resolve per call instead.
- **A test suite that stops where the plugins begin will bless a broken
  platform.** After the split, nothing in this repository drove SAGE past
  `validate` — the loop's later states were only ever exercised by the
  matter slice, which lives in forge-experiments. So three domain-shaped
  remnants (a `_SOURCES` table of hardcoded verifiers, a policy gate
  authorizing `submit_matter_analysis` by name, a repeat path iterating
  `(baseline, mutation)`) sat behind a green 456-test suite, and one of them
  was a plain `KeyError` in *every* domain. The fix is not more mocking: it
  is `tests/plugin_fixture.py`, a synthetic domain complete enough to drive
  the real machinery end to end. When platform behavior can only be reached
  through a plugin, make the fixture reach it.
- **`alembic revision --autogenerate` will propose dropping every plugin
  table.** `all_metadata()` only sees *installed* plugins, so running it in a
  platform-only venv emitted seven `op.drop_table` calls for geometry and
  matter alongside the tables actually wanted. Read what autogenerate writes;
  on this codebase it can only ever be a starting point, and a plugin's own
  schema belongs in that plugin's branch anyway (P-5).
- **A DOM assertion is not a rendering assertion.** The login gate's
  `.login-gate { display: flex }` sat *after* `.hidden { display: none }` with
  equal specificity, so source order won: hiding the gate changed its class
  list and nothing on screen. Every DOM check passed; only a screenshot
  showed it. When a change is visual, look at the pixels — capture with CDP
  `Page.captureScreenshot` **and `fromSurface: false`**, because the surface
  capture returns a stale frame after scripted interaction.
- **`hashlib.scrypt` needs an explicit `maxmem`.** OpenSSL refuses above
  32 MB by default and the usual "strong" parameters (n=2**15) need ~33, so
  it raises `memory limit exceeded` rather than quietly producing a weaker
  hash. Pass `maxmem` whenever you touch the work factors.
- **The test suite runs with `FORGE_AUTH=off`,** set once in
  `tests/conftest.py`, so the several hundred tests written before
  authentication keep testing what they were written to test. Anything that
  exercises the gate carries the `auth` marker and sets the variable itself.
  If you add a route, it is protected by default — the exemption list is in
  `apps/api/auth.py` and `test_auth.py` asserts it in full.
- **Verify a boundary by installing across it.** Every real bug in the
  cutover (unpackaged prompts, geometry capability names hardcoded in
  fabric, the agent bundle shipping a domain, the packaging fault above)
  was invisible to a green in-repo suite and obvious within minutes of
  `pip install`-ing the platform wheel next to the plugins.

**Fabric / agent**
- Enrollment tokens are **hex**, not `token_urlsafe` — a leading `-` was parsed
  as an argparse flag when passed on the CLI.
- Artifact upload paths must be `.as_posix()` — Windows `Path.relative_to`
  yields backslashes that break both the URL and the path allowlist.
- The agent source **bundle must be byte-deterministic** (gzip `mtime=0`,
  zeroed tar entry mtimes). A timestamped gzip header made the `.sha256`
  endpoint disagree with the archive it described when the bundle rebuilt
  per request.
- PowerShell array ranges run backwards; never slice a maybe-single-element
  `.Split()`. Validate `.ps1` changes with the official container (`$e` must
  be pre-declared — `[ref]$e` on an undeclared variable raises
  `InvalidOperation` in this image regardless of the script being parsed):
  `docker run --rm -v $PWD/scripts:/s:ro mcr.microsoft.com/powershell pwsh -c
  '$e=$null; [System.Management.Automation.Language.Parser]::ParseFile("/s/agent-install.ps1",[ref]$null,[ref]$e); if ($e) { $e } else { "NO PARSE ERRORS" }'`
  This only catches *parse* errors, not runtime failures — it would not have
  caught the schtasks quoting bug below, which only surfaced on the first
  physical Windows run.
- **`schtasks /Create`'s `/TR` value should never itself contain embedded
  quotes.** Building `/TR` from a string like
  `powershell.exe -File "<path>"` and handing it to `schtasks` as one
  argument hit the same class of PowerShell native-argv quoting bug already
  noted above for `.Split()` — `/Create` failed with `Access is denied`, and
  because `| Out-Null` only silences a native command's *stdout* (schtasks
  writes its own errors straight to stderr), the failure printed as loose
  `ERROR:` lines while the script's own message claimed success anyway,
  regardless of the real exit code. Point `/TR` at a plain `.cmd` wrapper
  file instead — one quoted path, no nested quoting — and verify success by
  querying for the task afterward rather than trusting `/Create`/`/Run`'s
  exit codes.
- **A one-liner pasted at an interactive PowerShell prompt is evaluated by
  *that* shell first.** The Workers-page enrollment command wrapped its `-c`
  argument in double quotes, so the outer shell expanded
  `$env:WARP_FORGE_ENROLL_TOKEN` itself — to empty, since it is not set there
  yet — and the child received a stray leading `=`, which errored while the
  rest of the line still ran, silently enrolling with no token. Single-quote
  the outer argument; single quotes never interpolate.
- **The agent loop distinguishes terminal from transient failures.** It
  retries forever through coordinator restarts, network blips and
  *quarantine* (recoverable), but stops on **revocation** — `REVOKED` has no
  outgoing transitions, so retrying can never succeed. It exits **0** there
  on purpose: the systemd unit is `Restart=on-failure`, so a non-zero exit
  would relaunch it every `RestartSec` forever.
- **An execution attempt carries a provenance *snapshot*, not a pointer.**
  Architecture, CPU model, agent version, runtime profile hash, solver
  versions, precision and the validation summary are written into the
  attempt; results are pushed to the coordinator and re-verified there; and
  nothing joins an attempt back to the host row to interpret it. So deleting
  a worker host does **not** break experiment provenance — it costs that
  host's inventory and event history only. I initially blocked deletion on
  this and was wrong; don't re-add that guard.

**Web UI**
- **The SPA's statics need `Cache-Control`.** Starlette's `StaticFiles` sends
  `ETag`/`Last-Modified` but no `Cache-Control`, so browsers heuristically
  cache and serve a stale `app.js` on an ordinary reload — a shipped UI
  change can be served correctly by the API and still be invisible. The mount
  is subclassed to add `no-cache` (revalidate, *not* "do not store": the
  conditional request still 304s off the ETag).
- **`location.hash` is the router's source of truth.** Clicking a nav button
  or tab only *sets* the hash; a `hashchange` handler does the switching. It
  used to only be *read* at load and never written, so every refresh fell
  back to the dashboard. Since the v0.4 four-tab reorganization routes are
  hierarchical (`#experiments/spacetime-geometry/new-run`, `#admin/jobs`)
  and the old one-segment hashes (`#builder`, `#workers`, …) are rewritten
  in place by `LEGACY_ROUTES` — keep that map when adding or renaming views.
- **`loadSage()` refreshes the tables it owns, not the open program card.**
  Any action that changes what the card shows (gate decisions, claim
  promotions) must also call `sgDetail(sgSelected)` or the card keeps
  offering buttons for a state that no longer exists — approving a
  hypothesis looked like a no-op until both handlers repainted the card.
- **Old-headless `chromium --screenshot` paints blank after a scripted
  scroll.** The DOM is correct (`--dump-dom` proves it) but the composited
  capture is empty. Screenshots of scrolled/interacted pages must go through
  CDP `Page.captureScreenshot` (plain `WebSocket` + `Target.createTarget` in
  a small Node script — no dependencies needed; see the CDP scripts pattern
  from the 2026-07 UI overhaul session).

## 8. Conventions

- **Tests must pass before committing.** Add tests for new behavior; the
  validation/security suites are the safety net, keep them green.
- **Verify against reality, not just unit tests.** Physics changes → check a
  known published value. Fabric/installer changes → exercise against the live
  Docker stack (and real `pwsh` for Windows). This session caught multiple
  real bugs only in live runs.
- **Commit style:** imperative subject, body explains *why*; end with the
  `Co-Authored-By: Claude …` trailer. Branch off `main`; only push when asked.
- **Docs travel with code.** When a feature lands, update the matching design
  doc, `ARCHITECTURE.md` if structural, `docs/limitations.md` (honestly),
  `docs/backlog.md`, `docs/validation-report.md` if it adds validated
  behavior, and this file if a gotcha or command changes.
- **Screenshots** live in `docs/screenshots/` (headless chromium against the
  running UI; capture via CDP `Page.captureScreenshot`, not `--screenshot` —
  see the Web UI gotcha above). Sample bundles in `experiments/sample-*`.

## 9. Current state (as of v0.4, last updated 2026-08-02)

Done and validated: the four layers above. **The platform is 529 tests
(~2 min); with `FORGE_TEST_POSTGRES_URL` pointing at a PostgreSQL, six
more `postgres`-marked tests run instead of skipping. `forge-experiments`
adds 259 (~8 min; ~3 min with `-m "not slow"`) against an installed platform** — verified together on
2026-08-01, which is worth stating because they had **not** been run together
since authentication landed, and the plugin suite was 32-red the whole time
(see §7's CI gotcha and limitations P11). The full stack runs in Docker; the agent installer works end-to-end on Linux (verified
live) and, as of 2026-07-26, on physical Windows hardware too (F-10 closed):
the first run found the Scheduled Task daemonization step silently failing
and misreporting success, and after the fix a second run on the same host
confirmed correct enrollment plus a persistently daemonized agent sending
steady heartbeats. SAGE v0.1 runs its full governed loop
(the §21 vertical slice) in CI on the deterministic mock model — human-gated,
matter-path only, level-1 claims only. **Geometry joined it on 2026-08-01**
(P-9), and on 2026-08-02 a geometry program was driven against a **live**
LM Studio: see "The first live model run" below for the four faults that
found and where it still stops.

The web UI was reorganized on 2026-07-27 (PRs #35–#42) from eight subsystem
tabs into four task-oriented views — Home | Experiments | SAGE | Admin
(Workers · Jobs · Providers) — with hierarchical deep-linkable
hashes and legacy-hash rewrites, a run-from-library → submit → auto-follow →
polling golden path, first-run onboarding on Home, a plain-language verdict
banner over the evidence tables, and an instrumented heatmap (axes, colorbar,
hover readout). `docs/screenshots/` was regenerated to match. All UI changes
were verified as real click-throughs over CDP against the running eager
stack, including driving the full SAGE §21 loop through the browser.

**Experiments became one page per experiment on 2026-08-01 (#89 +
forge-experiments #15).** The four top-level views are unchanged, but
**Experiments is now a menu built from the installed plugins** — pick one and
you get that experiment's page and nothing else, each with its own tab strip
below the main nav. Installing a plugin adds a menu entry with no UI change;
`FORGE_PLUGINS_DISABLE` removes it. A bare `#experiments` rewrites itself to
name a specific experiment, so refreshes and pasted links land where they
should, and only the visible section refreshes (all three used to). The menu
uses a **delegated** click handler and its hidden state is written to beat
`display:block` explicitly — both are direct lessons from the two UI bugs in
§7 below, applied rather than rediscovered. `tests/unit/test_spa_contracts.py`
asserts no domain name appears anywhere in shell code.

**The first live model run (2026-08-02, #99 + forge-experiments #23).** A
geometry research program was driven against a live LM Studio serving
`qwen/qwen3.5-9b`. It reached planner → hypothesis → human gate → designer →
a well-formed four-arm plan (correct metric hash, correct parameter names,
grids on every arm) → skeptic. Getting that far found **four faults, every
one of which had been letting the model take the blame**:

1. **The local provider never actually constrained its output.** It sent
   `response_format={"type":"json_object"}` only — the one mode LM Studio
   always refuses. Now a `json_schema` → `json_object` → unconstrained
   ladder.
2. **The schema it sent was missing the constraint that was failing.**
   `to_api_schema()` is the *hosted* API's reduction and strips `minItems`;
   the local decoder then emitted valid JSON with empty required lists.
3. **`allowed_metric_hashes` never reached the roles** — the model context
   named matter's two allowlists and nothing else, so the designer refused
   rather than invent a hash it was never shown. Now enumerated from the
   policy.
4. **A hash is not a vocabulary.** Given hashes alone the designer invented
   parameter names; geometry's SAGE pack now generates a metric catalogue
   from the library.

Two behaviours worth *not* mistaking for failures: `validate_arm` rejected
the bad-parameter plan at design time, and the **skeptic vetoed** the next
one for carrying no grid — quoting the domain pack's own rule. Both fired
before a human was asked to approve anything.

Where it stops is the deployment, not the platform (limitations **S1g**):
the model was loaded at `loaded_context_length` 8192 against a
`max_context_length` of 262144, and reasoning tokens count against that same
budget, so the skeptic returns `finish_reason='length'` with empty content.
`request_timeout_s` defaulted to 120 s against designer calls that took
577 s. **Both defaults were raised on 2026-08-02** (16384 tokens, 900 s) and
are now settable per program via `model_policy` on `POST /api/v1/sage/programs`. **No local model has yet produced a level-1 claim end to end.**

**The model provider is chosen in the UI as of 2026-08-01 (#91, #92).**
Admin → Providers has an *activate* control and a banner saying which
provider SAGE is running **and where that decision came from** —
`environment` (pinned, control locked), `stored` (chosen here, survives
restarts, effective on the next role call) or `default` (nobody chose, so
the deterministic mock). `FORGE_SAGE_PROVIDER` is now an *optional pin*
rather than the only way in. Three things worth not undoing:

- the provider is **constructed before it is stored**, so an unbuildable
  choice fails that one request instead of every later role call;
- a failure to *read* the stored choice **raises**. It must never resolve to
  `mock` by accident — canned text that reads like reasoning is the one
  output this subsystem cannot be allowed to produce silently. Only a
  missing table survives, because that genuinely is the pre-migration state;
- the audit records the **proven principal**, never the literal `"admin"`.

**B-16 part 1 shipped, and U-4 is decided (forge-experiments #17, #93).**
Energy integrals report **coordinate, proper and ADM side by side, never
aggregated** — they disagree, and `chart_sensitivity()` (the proper/coordinate
ratio) measures how much of an answer is the chart rather than the physics,
which is exactly what a warp metric exploits. Two refusals in
`forge_math/energy.py` are load-bearing: a **2-D slice integral is energy per
unit length**, never promoted to an energy (most runs sample a plane, and the
promoted number would look entirely reasonable beside a published figure),
and **ADM is gated rather than approximated** — availability is checked, the
surface integral is not implemented, and unavailable is always `None`, never
`0.0`.

**Part 2 shipped 2026-08-01 (forge-experiments #20), and it started by
deleting the blocker.** This file and the backlog both said the remaining
work was gated on persisting `g_μν` on the sampled grid. **That was never
true** — `run_numerical_phase` has always written `metric` and
`inverse_metric` into `arrays/grid.npz`, and the proper integral computes
from a stored Alcubierre bundle in one call. The claim most likely came from
reading the *database*, where the `grid:` result rows name the stress energy
and the density and nothing names the metric, so the array looks missing
while sitting in the file those rows already point at. Cost: four days of a
false blocker at the top of the "what's next" list. **Load the artifact
before believing a claim about it** — including one written here.

What was genuinely missing was a consumer: `forge_math/energy.py` was
imported by nothing but its own unit test. Now every gridded run writes
`energy_integrals.json`, checksums it into the manifest, adds a
`grid:energy_integrals` result row, and tabulates it in `summary.md`. The
first real numbers say something: **Alcubierre's chart sensitivity is exactly
1.0** (its spatial 3-metric is flat — all the distortion is in lapse and
shift, so the chart costs nothing) while **Natário's is not** (spherical
chart, `det ³g = r²` over the sampled `(r, θ)` plane). That contrast is the
regression guard in `test_energy_integrals_in_bundle.py`: if the two ever
agree, the volume element is not being applied. Full ordered remainder in
`docs/backlog.md` B-16.

Same session closed two SAGE/experiment footguns on main: the mock designer now
adopts the program allowlist (#44), and bundled metrics ship per-metric default
grids from YAML (#43).

**Platform split COMPLETE (Phase 3, 2026-07-29, PRs #62–#66 +
forge-experiments #1–#2).** The domains are gone from this repository:
`git grep metric` finds contracts and comments, not physics. The platform
runs standalone (no plugin installed); with `forge-experiments` installed
beside it, the plugin + integration suite passes including the full §21
governed loop, with plugins discovered purely through `forge.plugins`
entry points.

- **CI only covers half the product.** This repository's workflow is green on
  its own tests; **nothing automatic ever runs the plugin repository's
  suite** — the self-hosted runner is registered to `woody9k/warpforge` alone
  and `woody9k` is a user, not an org, so there is no shared runner. A
  platform change is therefore unverified against the plugins until a human
  runs `pytest` in the forge-experiments checkout. This is not theoretical:
  authentication (#82) required a `FORGE_AUTH=off` default that the platform
  gave *its own* conftest and not the other repository's, so 32 plugin tests
  returned `401` for two days while both READMEs claimed the cross-repo suite
  passed. Run both suites before believing either. (Backlog P-11.)

**P-4 closed the loop's last domain assumptions (2026-07-30, PRs #76–#77 +
forge-experiments #5).** The governed loop drives a plugin-supplied
`ExperimentProtocol`; evidence verification, the execution policy gate and
the level-2 repeat path go through it too, and `domain_store.py` is gone.
`tests/integration/test_governed_loop.py` now drives the whole loop against
the synthetic widget plugin — before that, nothing in this repository ran
SAGE past `validate`, which is exactly how three domain-shaped remnants
survived a green suite (limitations P2 records each one). Doing the install for real is what found the last four bugs —
unpackaged SAGE prompts, geometry capability names hardcoded in fabric, a
domain shipped in the agent bundle, and a packaging fault that omitted
subpackages (all fixed; see §7).

Consequences to know: the Docker image ships **platform-only**, so a
compose stack has no domains until plugin installation into the image is
decided; and installing plugins is an operator act (`pip install`) — doing
it from the UI is designed but unbuilt, gated on authentication, in
`docs/plugin-installation-design.md`.

**Platform split, Phase 2 (2026-07-27, PRs #47–#60).** The
platform/plugin boundary from `docs/platform-split-plan.md` is in place and
CI-enforced: geometry and matter are plugins contributing routers, SAGE
tools, selftest suites, queue task types, persistence metadata, SAGE domain
packs, and UI sections through `forge_sdk`; the platform runs with zero
plugins (API, fabric baseline selftests, UI shell, store bootstrap, SAGE
prompts all verified); dependency direction is law in
`tests/unit/test_dependency_contracts.py` with a TRACKED_DEBT ledger for the
two remaining core→matter edges (the v0.1 matter-path loop handlers). Suite:
**590 pass not-slow** (595 with a PostgreSQL for the postgres-marked tests) —
that is the count *at the time*, when both halves were still one suite; see
§9's opening for what the two suites run today.
Golden-hash tests pin that the forge_domain split changed no provenance
hashes — `tests/unit/test_content_hash_stability.py` here and
`test_metric_hash_stability.py` in the geometry plugin. **That claim was
false for four days**: the tests were written for the split, lived on the
split branch, and never landed on main, so nothing guarded provenance in
either repository while this file said otherwise. Found on 2026-08-01 while
pruning merged branches — the branch was the only copy. All goldens still
held when restored, so the split genuinely changed no hashes; only the proof
had gone missing. Phase 3 then extracted the domains (above).

**Plugin ecosystem (2026-07-29).** Beyond the split itself: the platform
serves a read-only Admin → Plugins page (`/api/v1/plugins`); the image
bundles plugin wheels dropped in `docker/plugins/`
(`scripts/forge-plugins.sh <checkout>` stages one); and
`python -m forge_sdk.testing --all` checks installed plugins against the
contract. forge-experiments carries a third plugin, **pendulum-lab**, written
to the published contract rather than extracted from here — it is the worked
example for that repo's `docs/plugin-authoring-guide.md` and passes
conformance with zero warnings. Plugin installation *from the UI* remains
deliberately unbuilt (`docs/plugin-installation-design.md`): it is code
execution as the Forge process, and the default deployment has no
authentication.

**P-series burn-down + authentication (2026-07-30, PRs #78–#82 +
forge-experiments #6–#7).** Every remaining separation item turned out to be
a live bug rather than tidying:

- **P-3** — the agent named `forge_geometry` in two literal strings, so a new
  plugin's self-test suites were invisible and **every fabric job was assumed
  to be a geometry experiment**. Plugins declare a `forge.worker` entry point
  (`SUITES`, `JOB_EXECUTORS`) that must import with no database; the agent
  dispatches on `job_type`. Plugin *distribution* stays an operator act
  (`agent-install.sh --plugin`).
- **P-5** — a plugin whose tables were in no migration had **no schema at all**
  on PostgreSQL (`relation "pendulum_runs" does not exist`; SQLite hid it via
  `create_all`). Plugins ship their own Alembic branch and version table;
  `python -m apps.coordinator.migrate` runs core then each branch.
- **F-14** — `register_local_host()` deleted; compose runs a real
  `local-agent` that enrols over the ordinary API and needs one human approval.
- **P-6** — closed unbuilt, as premature. No consumer.
- **Authentication (#82)** — required by default; see §4.1 of the admin guide.

Still open by choice: **P-7** (UI plugin installation — auth unblocked it, but
source allowlisting, signature verification and schema-arrival semantics have
no answers yet). **P-9 closed 2026-08-01**: geometry has an
`ExperimentProtocol`, and the physics decision it was parked on — what
`compare` should say about two spacetimes — is answered by B-16's three
measures plus chart sensitivity.

**Known open threads, as of 2026-08-02** — read these before assuming
something is broken:

- **Run both test suites before believing either.** Nothing automatic runs
  the plugin repository's. This is first in the list because it is the one
  that has actually burned us (§9, limitations P11, backlog P-11).
- **A local model reaches the skeptic and stops.** Not a platform fault —
  check the *served* context (`GET /api/v0/models` on LM Studio) before
  anything else, since `loaded_context_length` silently overrides
  `max_output_tokens` and reasoning tokens come out of the same budget.
  Full diagnosis in limitations S1g. A level-1 claim produced end to end by
  a local model is still unproven.
- **P-9 closed 2026-08-01** — geometry has an `ExperimentProtocol` and runs
  the governed loop end to end. `compare`'s verdict is the three energy
  measures plus chart sensitivity; its two dimensional refusals (no delta
  across different integration dimensions, no delta across different charts)
  are correct behaviour and not gaps to close. See §9 and backlog P-9.
- **The Alcubierre exotic-energy scaling law is now a known answer**
  (forge-experiments #22). On the `t = 0, z = 0` slice, in the proper
  measure and **per unit length of `z`**, geometrized units:

      |E_neg| = v² · R · σ / 96

  Reproduced to **6 significant figures wherever `σR ≥ 6`** and 0.13% at
  `σR = 4` (the thin-wall approximation's own `O(1/σR)` error, and it
  shrinks monotonically — asserted). Independently derived by integrating
  eq. 19 over the plane, so the numerics and the analysis agree on the same
  `1/96`. Pinned by `tests/validation/test_energy_scaling_law.py`, which
  carries the derivation so the "known answer" is re-derivable rather than a
  golden file. **It is not a total energy** — 2-D slice, per unit length.
- **A fixed sampling window silently under-reports energy, and
  `negative_fraction` does not detect it.** At `R = 2` the old fixed
  `[-2, 2]²` window loses **12.4%** of the integral (−3.65e−2 against the
  converged −4.1667e−2). Fixed by `default_grid.scale_with` (per-axis: a
  radius scales, an angle must not), verified before/after in
  `test_a_window_that_does_not_follow_the_bubble_under_reports_the_energy`.
  **Correction to what this file said on 2026-08-01:** a
  `negative_fraction` of 1.00 is *not* by itself evidence of truncation —
  it means the density is negative everywhere sampled, which for a thick
  wall is true while the integral is already fully converged (checked: the
  σ=4 value is stable to 8 significant figures as the window widens from
  2 to 6). The real truncation diagnostic is **window-width sensitivity of
  the integral**, not the fraction. Reading the fraction as truncation would
  have condemned correct runs.
- **Resolution must follow the wall, not just the window.** Alcubierre's
  wall thickness goes like `1/σ`, so a fixed sample count under-resolves
  exactly the thin-wall runs a wall-steepness study is about: a window of
  width `4R` at `N` points needs `N >> 4Rσ`. `run_scaling_sweep.py` sets
  `N` per run from `--points-per-wall` and reports a two-resolution
  convergence check, because an exponent that moves when you look harder is
  not a result yet.
- **`CandidateScore` makes `aggregate` mandatory**, which contradicts
  principle 7. Nothing writes rows against it yet; decide before something
  does, because a storage contract is expensive to change afterwards.
- **`FORGE_PLUGINS_DISABLE` does not reach worker-side contributions**
  (backlog P-10), so a disabled plugin is still advertised and executed by
  every agent. Small fix, real behaviour.

- **The default stack needs one human approval before it can run a fabric
  job.** The compose `local-agent` enrols itself but arrives
  `pending_approval` like any other host; approve it once on Admin → Workers.
  Until then the fleet is honestly empty. (This replaced F-14, where the
  coordinator self-registered a host nothing ever validated and the stack had
  no schedulable capacity at all while appearing to have some.)
- **B-25: `create_all` can hand Alembic an unstamped schema.** Observed once
  and not reproduced; compose ordering protects the supported path. See
  limitations #11.
- **The MCP server is not part of the stack.** It is a stdio process, not a
  network service — no compose entry, and `mcp` is deliberately absent from
  the image. Someone wanting it runs `python -m apps.mcp.server` locally and
  points their own MCP client at it.

What's next lives in **`docs/backlog.md`**: the B-series (platform: numerical
Gate 3, EM path, independent solver B-2 for the *matter* path (the geometry
path shipped as `forge_verify`), then the campaign engine B-22 behind
its gates, and **B-16 scoring — parts 1 and 2 shipped; what remains is the
Compare Runs UI, the curvilinear "per unit length" labelling question, and
the other score components**), the F-series (fabric: container runtime adapters
F-5, MinIO data plane F-8, cross-arch verification F-9, signed agent updates
F-11), and the S-series (SAGE: routing/quorum S-6, semantic memory S-7, UI
S-8, versioned-entity history S-9 — "real model providers" is done; what is
unexercised is the *hosted* one, S1a). Unresolved questions are catalogued
there too (U-, US-, UE-, F-U-) — **U-4 is now answered**, see B-16.

Read `docs/limitations.md` for the honest list of what each layer does *not*
yet do — it is deliberately candid and should stay that way.
