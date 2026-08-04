# Administrator guide

For the person who **deploys and operates** the platform: what runs, what
configures it, what must be backed up, what the security posture actually is,
and what to do when something looks wrong.

This is the layer *above* the two subsystem runbooks. It orients you and links
down; it deliberately does not repeat them.

| you want | read |
|---|---|
| to *use* the platform (metrics, experiments, matter configs, SAGE as a researcher) | `docs/user-guide.md` |
| the whole-system design | `ARCHITECTURE.md` |
| worker enrollment, worker loss, CA rotation, deployment profiles | `docs/fabric-runbook.md` |
| SAGE providers, model routing, the director workflow, disabling SAGE | `docs/sage-runbook.md` |
| the wire contract for agents | `docs/fabric-protocol.md` |
| the HTTP surface | `docs/api.md` |
| what the platform does *not* do | `docs/limitations.md` |
| adversaries and mitigations | `docs/threat-model.md` |

**Version note.** Everything below describes v0.4 as it is in this repository.
Where a statement is about intent rather than shipped behaviour it says so.

---

## 0. Standing it up from nothing

A Linux host with Docker and access to the two repositories needs nothing
else — no Python, no pip. Verified end to end from clean clones on
2026-07-31.

```bash
git clone git@github.com:woody9k/warpforge.git
git clone git@github.com:woody9k/forge-experiments.git
cd warpforge

# 1. Stage the domains. The platform image ships no physics; this builds the
#    plugin wheel into docker/plugins/, in a container if the host has no pip.
scripts/forge-plugins.sh ../forge-experiments

# 2. Build and start. --build is required the first time and after any change
#    to code or staged plugins.
scripts/forge-up.sh --build

# 3. Get the administrator password. Logged exactly once, on first start.
docker compose logs api | grep 'first administrator'
```

Then, in the UI at `http://localhost:8000`:

1. **Sign in** as that administrator (change the password afterwards:
   your account → change password, which ends every session).
2. **Admin → Workers → approve `forge-local`.** The stack runs a real worker
   agent; it enrols itself over the ordinary API but arrives
   `pending_approval` like any other host. Approve it once and it self-tests
   to `ready`. Until then `POST /api/v1/jobs` has nowhere to land — the
   `/api/v1/experiments` path is unaffected, since it goes to the Celery
   workers.

Check what you got:

```bash
curl -s localhost:8000/api/v1/health | jq '{auth, plugins: [.plugins[].id]}'
# {"auth": {"mode": "required", "users": 1},
#  "plugins": ["geometry", "matter", "pendulum"]}
```

Before exposing it to anything but a trusted network, read §4.1: sign-in is
required, but the transport is plain HTTP.

## 1. Deployment topology

### 1.1 Services

The `docker compose` stack is one image (`docker/app.Dockerfile`) run under
four different commands, plus two infrastructure containers:

| service | what it is | how it is reached |
|---|---|---|
| `postgres` | PostgreSQL 16, the system of record | internal only |
| `redis` | Celery broker **and** result backend | internal only |
| `migrate` | one-shot `python -m apps.coordinator.migrate` — the platform's Alembic chain, then each installed plugin's own branch (P-5); every other app service waits for it to complete successfully | — |
| `api` | FastAPI (`apps.api.main:app`) under uvicorn — the HTTP surface *and* the coordinator logic *and* the static SPA at `/` | published on `${FORGE_PORT:-8000}` |
| `worker-symbolic` | Celery worker on queue `symbolic` (exact tensor algebra, concurrency 1, 4 GB limit) | pulls from Redis |
| `worker-numerical` | Celery worker on queue `numerical` (grid evaluation, concurrency 2, 4 GB limit) | pulls from Redis |

There is no separate "coordinator" process. The coordinator is a set of modules
(`apps/coordinator/*`) imported by the API process: it owns the fabric CA,
dispatch, result verification, the SAGE runtime, and bundle provenance.

### 1.2 The two execution paths

They are independent, and both are live:

* **Celery queue path** (v0.1). `POST /api/v1/experiments` enqueues
  `forge.run_experiment_symbolic` on the `symbolic` queue; the worker executes
  and writes a bundle. `GET /api/v1/queue-workers` lists these workers — the
  row is written when a worker executes a task, not on a timer, so an idle
  worker that has never run one is absent. With `FORGE_EAGER=1` the API runs
  the experiment in-process
  instead and Redis is not needed at all — an explicit mode, never a silent
  fallback.
* **Worker Fabric path** (v0.3). Enrolled *agents* on other hosts poll the
  coordinator over an outbound-only, certificate-signed API and execute fabric
  *jobs*. `GET /api/v1/workers` is this fleet. Nothing pushes to an agent; the
  agent always dials out.

```
                    ┌──────────────── enrolled worker hosts ─────────────┐
                    │  apps/agent/main.py — outbound HTTPS only          │
                    │  Ed25519 key on host, per-host certificate         │
                    └───────────▲───────────────────────────────────────┘
                                │ poll /api/v1/agents/*  (signed)
┌───────────┐   HTTP    ┌───────┴────────────────────────┐
│ browser / │──────────▶│ api  (FastAPI + coordinator)   │
│ curl / UI │           │  /api/v1/…  + static SPA at /  │
└───────────┘           └───┬──────────────┬─────────────┘
                            │              │ Celery tasks
                   ┌────────▼───┐    ┌─────▼──────┐   ┌────────────────────┐
                   │ postgres   │    │  redis     │──▶│ worker-symbolic    │
                   │ (state)    │    │  (broker)  │──▶│ worker-numerical   │
                   └────────────┘    └────────────┘   └────────────────────┘
                            ▲
                            │ files
              ┌─────────────┴──────────────┐
              │ EXPERIMENTS_DIR (bundles)  │
              │ FORGE_DATA_DIR  (secrets)  │
              └────────────────────────────┘
```

### 1.3 The coordinator host is also a worker — via a real agent

The compose stack runs a `local-agent` service: an ordinary worker agent,
the same binary a remote host runs, pointed at `http://api:8000`. It enrolls
over the ordinary agent API, waits for **your approval**, runs its capability
self-tests, and then heartbeats and takes leases like any other host. Because
it is built from the same image as the API it has exactly the same plugins
installed, so it can run the same domain jobs.

It gets its enrollment token from a single-use file the coordinator writes
into `FORGE_DATA_DIR` at startup when `FORGE_BOOTSTRAP_ENROLLMENT_TOKEN=1`
(the compose default). That directory already holds the fabric CA *private
key*, so anything that can read the token could already mint certificates —
it adds no exposure there. Unset the variable and the stack has no local
capacity, which is a legitimate choice for a coordinator you want to keep
purely control-plane.

**On first boot the host appears on Admin → Workers as `pending_approval`.
Approve it once.** Until you do, the fleet is empty and
`POST /api/v1/jobs` has nowhere to land — deliberately: a human approves what
joins the fleet, this host included.

Before 2026-07-30 the API self-registered its own host instead, with a
self-issued certificate. Nothing ever ran that host's self-tests, so it sat
at `validating` forever and the default stack had no schedulable capacity at
all while appearing to have some (F-14). A real agent process is what the
fabric design meant by "the coordinator host is normalized into the same
model, not special-cased"; `FORGE_DISABLE_LOCAL_WORKER` is gone with the
self-registration it disabled. An old deployment's leftover
`coordinator_host` row is inert — delete it from Admin → Workers.

### 1.4 Deployment profiles

Single-host (the default compose stack), small lab (coordinator + enrolled
workers behind a TLS-terminating reverse proxy), storage node, verification
host — described in `docs/fabric-runbook.md` § *Deployment profiles*.

### 1.5 Lifecycle helpers

Four scripts wrap the compose lifecycle. Prefer them over raw `docker compose`:
they derive the compose project name rather than assuming it, so they cannot
describe or act on another stack's volumes.

| command | effect |
|---|---|
| `scripts/forge-up.sh` | start; waits until the API reports `status: "ok"` (not merely HTTP 200 — see §6) and prints the URLs. `--build` rebuilds and stamps the image with the current commit |
| `scripts/forge-down.sh` | stop. Containers and the network go; **all three volumes stay** |
| `scripts/forge-clean.sh` | stop and **destroy the volumes**. Requires typing `destroy`; `--yes` for automation, `--images` also removes built images |
| `scripts/forge-status.sh` | container states, the health body, and each volume's location on disk |

`FORGE_PORT` moves the published port; `forge-up.sh` refuses to start if that
port is held by something that is not this stack. `FORGE_BIND` selects the
interface — it defaults to every interface, so the stack is reachable off-box
unless you set `FORGE_BIND=127.0.0.1`. It requires a login either way
(§4.1), but the traffic is plain HTTP.
`forge-up.sh` prints which you got.

Build the image through `forge-up.sh --build` rather than `docker compose
build` where you can: the helper passes the current commit as the
`FORGE_SOURCE_COMMIT` build arg. Without it the image keeps the Dockerfile's
`unknown` default, and because that value is truthy `provenance.source_commit()`
never reaches its git fallback — so every bundle the stack writes records
`source_commit: unknown`, which is exactly the provenance those bundles exist
to carry.

---

## 2. Configuration reference

Every environment variable read by application code, gathered from the source
(`os.environ` in `apps/` and `packages/`). Variables with no default and no
"required" note are simply absent unless you set them.

### 2.1 Core

| variable | default | read by | what happens if unset / wrong |
|---|---|---|---|
| `DATABASE_URL` | `sqlite:///./forge.db` | `apps/coordinator/store.py` | dev SQLite in the working directory. Correctness is identical on SQLite and PostgreSQL, but SQLite serializes writers on the whole file and surfaces `database is locked` (loudly) under multi-process write pressure — run PostgreSQL for anything with more than one API/worker process (limitations #10, S1d) |
| `REDIS_URL` | `redis://localhost:6379/0` | `apps/queue_app.py` | Celery broker **and** result backend. Unreachable ⇒ `POST /api/v1/experiments` fails at enqueue time unless `FORGE_EAGER=1` |
| `EXPERIMENTS_DIR` | `<repo>/experiments` | `apps/coordinator/runner.py` | where reproducible bundles are written; created on demand. If the path exists but is not a directory, `GET /api/v1/health` reports `experiments_dir: false`; if it cannot be created at all, the OS error propagates and health returns 500 rather than a soothing `degraded` |
| `METRICS_DIR` | `<repo>/metrics` | `apps/coordinator/runner.py` | the trusted metric library used **when executing** an experiment. Note the API's library listing (`GET /api/v1/metrics`) resolves `metrics/` relative to the installed package and ignores this variable — pointing it somewhere else makes listing and execution disagree, so leave it alone unless you know why you are moving it |
| `FORGE_DATA_DIR` | `<repo>/.forge-data` | `fabric_runtime.py`, `sage_secrets.py` | the secret/state directory: fabric CA key, artifact-upload secret, SAGE provider master key, agent bundle cache, artifact staging. See §3 — losing it is the most expensive failure on this page |
| `FORGE_EAGER` | unset | `apps/api/main.py` | `1` executes experiments synchronously in the API process (tests, no-broker dev). Anything else queues via Celery |
| `FORGE_BOOTSTRAP_ENROLLMENT_TOKEN` | unset (`1` in compose) | `apps/api/main.py` | `1` mints a single-use enrollment token into `FORGE_DATA_DIR/bootstrap-enrollment-token` so an agent sharing that directory can enrol itself (§1.3). Idempotent; the host still needs human approval |
| `FORGE_SCRATCH` | `/tmp` | `fabric_runtime.py` | path whose free space is measured when the coordinator host reports its inventory |
| `FORGE_CROSS_VERIFY` | unset (decided per metric by op count) | `apps/coordinator/runner.py` | forces the independent Cartan backend on (`1`/`true`/…) or off (`0`/`false`/empty) for **every** metric. Left unset, it runs only for metrics the coordinate pipeline also fully simplifies; warp metrics cost tens of seconds and stay opt-in |
| `FORGE_SOURCE_COMMIT` | git rev of the checkout, else `unknown` | `apps/coordinator/provenance.py` | the commit stamped into every bundle. The Dockerfile sets it at build time from `--build-arg`; if you build without it, bundle provenance says `unknown` |
| `FORGE_IMAGE_DIGEST` | `not-containerized` | `apps/coordinator/provenance.py` | image digest recorded in bundle provenance |
| `FORGE_TASK_TIME_LIMIT` | `1800` (seconds) | `apps/queue_app.py` | Celery hard task time limit — one of the CPU-bomb mitigations in the threat model |
| `FORGE_TASK_SOFT_TIME_LIMIT` | `1500` (seconds) | `apps/queue_app.py` | Celery soft time limit |
| `FORGE_WORKER_MAX_KB` | `4194304` (4 GiB) | `apps/queue_app.py` | Celery `worker_max_memory_per_child` |
| `FORGE_PORT` | `8000` | `docker-compose.yml` only | host port the `api` service publishes. Not read by application code |
| `FORGE_BIND` | `0.0.0.0` | `docker-compose.yml` only | host interface the `api` port binds to. The default is every interface; authentication is required by default (§4.1) but the transport is plain HTTP. `127.0.0.1` restricts it to the host |
| `FORGE_AUTH` | `required` | `apps/coordinator/auth.py` | `off` disables HTTP authentication entirely (local development). Any other value fails closed with a 500 rather than serving unauthenticated |
| `FORGE_ADMIN_USERNAME` / `FORGE_ADMIN_PASSWORD` | `admin` / generated | `apps/api/main.py` | the first administrator, created only when the database has no accounts. Without the password variable one is generated and logged **once** |

### 2.2 SAGE — provider and routing

Full operational detail in `docs/sage-runbook.md`. SAGE is always mounted and
does nothing until a program exists; the default configuration needs no
credentials.

| variable | default | what happens if unset / wrong |
|---|---|---|
| `FORGE_SAGE_PROVIDER` | unset | **an optional pin.** Normally the active provider is chosen on Admin → Providers and stored in the database; setting this overrides that choice and locks the screen's control, which the screen says plainly. Unset, the stored choice wins, and `mock` (deterministic, keyless) applies only when nobody has chosen. Also the fallback for both routing tiers. An unknown name fails loud at first use — the gateway never falls back to the mock, and a *failure to read* the stored choice raises rather than quietly running the mock |
| `FORGE_SAGE_MODEL` | `claude-opus-5` for the `anthropic` provider | model id. A model with no entry in `MODEL_PRICES_USD_PER_MTOK` fails loud, because a budget cannot charge an unpriced model |
| `ANTHROPIC_API_KEY` | none | credential for the `anthropic` provider, resolved by the SDK. **The environment wins**: when it is set, a credential stored via the admin screen is ignored |
| `ANTHROPIC_AUTH_TOKEN` | none | listed as a credential variable so its value is scrubbed from anything that leaves a provider |
| `FORGE_SAGE_LOCAL_PROVIDER` | `FORGE_SAGE_PROVIDER` | provider spec (`<provider>[:<model>]`) backing the **local** routing tier |
| `FORGE_SAGE_FRONTIER_PROVIDER` | `FORGE_SAGE_PROVIDER` | provider spec backing the **frontier** tier |
| `FORGE_SAGE_QUORUM_PROVIDERS` | **no default** | comma-separated provider specs, one per quorum seat. A program routing a role to the quorum tier with this unset fails loud; fewer than two distinct seats is refused |
| `FORGE_SAGE_LOCAL_BASE_URL` | **required** for provider `local` | base URL of an OpenAI-compatible server *including* the API prefix (`http://localhost:11434/v1`). No default on purpose — a guessed port fails minutes later as a connection error instead of immediately as the configuration error it is |
| `FORGE_SAGE_LOCAL_MODEL` | **required** for provider `local` | model id; server-specific, so any default would be silently wrong |
| `FORGE_SAGE_LOCAL_API_KEY` | none | optional bearer token for that server. The only credential the coordinator itself holds; scrubbed from error text (a token shorter than 8 characters, e.g. `ollama`, is deliberately not scrubbed) |
| `FORGE_SAGE_MOCK_SCRIPT` | none | JSON file scripting mock responses (tests and `scripts/run_sage_demo.py`) |

### 2.3 SAGE — memory and idempotency

| variable | default | what happens if unset / wrong |
|---|---|---|
| `FORGE_SAGE_EMBEDDER` | `local` | research-memory embedder. `local` is keyless, offline and **lexical, not semantic** (limitations S4). `voyage` is opt-in |
| `FORGE_SAGE_EMBED_MODEL` | **required** for `voyage`, no default | embedding model id |
| `VOYAGE_API_KEY` | none | credential for `voyage`, read by the SDK |
| `FORGE_SAGE_CLAIM_LEASE_S` | `6750` | how long a crashed idempotency-key holder blocks its key before takeover. Raise it if one held operation can legitimately run longer — an eager geometry experiment on a warp metric can |
| `FORGE_SAGE_CLAIM_WAIT_S` | `30` | how long a duplicate write waits for an in-flight one before failing with 409 |
| `FORGE_SAGE_CLAIM_POLL_S` | `0.05` | poll interval while waiting |

---

## 3. State that must survive a restart

Three things. Everything else is derived and can be rebuilt.

### 3.1 The database (`DATABASE_URL`)

Experiments, results, validations, matter configurations and lineage, the whole
fabric fleet (hosts, capabilities, certificates, jobs, attempts, leases,
events), and every SAGE record — programs, hypotheses, plans, claims, evidence,
decisions, tool calls, model runs, approvals, the append-only version history,
and the idempotency ledger.

*Losing it* loses the scientific record. Bundles on disk survive, but nothing
indexes or verifies them any more, and every enrolled worker becomes unknown
(its certificate no longer matches any host row) and must re-enroll.

In compose this is the `pgdata` named volume. Back it up with `pg_dump`; treat
the dump as **secret-bearing** — stored provider credentials live in it,
encrypted, and the encryption is only as good as §3.3.

### 3.2 The bundles directory (`EXPERIMENTS_DIR`)

Every experiment, analysis, and repeat writes a self-contained, checksummed
bundle here: manifest, artifacts, provenance (source commit, dependency
versions, hashes, seeds).

*Losing it* is not recoverable by re-running: a rerun produces a *new* bundle
with a new id. More sharply — SAGE claims cite evidence by bundle, and evidence
is re-verified from disk before a claim can rest on it. Delete the directory
and existing claims stop verifying. `GET /api/v1/experiments/{id}/visualizations`
and `/export` return 404 for anything whose bundle is gone.

In compose this is the `experiments` named volume.

### 3.3 `FORGE_DATA_DIR` — the secrets directory

| file | what it is | consequence of losing it |
|---|---|---|
| `fabric-ca.key` (mode 0600) | the fabric certificate-authority root | **every enrolled worker must re-enroll.** A new CA cannot verify certificates issued by the old one, so every agent fails authentication. There is no recovery path and no rotation tooling yet — rotation is a described procedure, not a command (`docs/fabric-runbook.md` § *Certificate authority*) |
| `artifact-secret` (mode 0600) | HMAC key scoping artifact-upload tokens to (attempt, path, digest, TTL) | in-flight upload tokens become invalid; agents re-request authorization. Cheap to lose — the least valuable file here |
| `provider-secret-key` (mode 0600) | Fernet master key for credentials stored via the SAGE admin screen | **stored credentials are permanently undecryptable.** They are re-enterable by hand, but the code will *not* regenerate the key: a fresh key would orphan every stored credential while the service looked healthy, so it fails loud instead |
| `agent-bundle-<commit>.tar.gz` | cached, byte-deterministic agent source bundle | derived; rebuilt on the next installer request |

The CA key and the provider master key are the two files whose loss cannot be
undone by re-running anything.

### 3.4 Backups

Minimum viable backup, per deployment:

```bash
# 1. database
pg_dump -U forge forge | gzip > forge-$(date +%F).sql.gz          # compose
sqlite3 forge.db ".backup 'forge-$(date +%F).db'"                 # dev

# 2. bundles (large, mostly append-only — rsync/snapshot is fine)
rsync -a "$EXPERIMENTS_DIR/" /backup/experiments/

# 3. secrets — small, and the only irreplaceable part
tar -czf forge-data-$(date +%F).tar.gz -C "$FORGE_DATA_DIR" \
    fabric-ca.key artifact-secret provider-secret-key
```

Rules that matter more than the commands:

* **Store the secrets archive separately from the database dump.** Together
  they are plaintext credentials; apart, the dump alone is not.
* **Encrypt the secrets archive at rest** and restrict it to the operator. It
  is the fabric's entire trust root.
* **Restore all three together.** A database restored next to a *different*
  `FORGE_DATA_DIR` gives you a fleet of hosts whose certificates no longer
  verify and stored credentials that no longer decrypt.
* **Test a restore.** After restoring, `GET /api/v1/health` should report
  `status: ok`, `GET /api/v1/workers` should show your hosts, and
  `POST /api/v1/sage-admin/providers/{provider}/test` should still succeed for
  any provider whose credential was stored rather than env-supplied.

> **This used to be a live data-loss bug, fixed in #20.** Compose mounted only
> `pgdata` and `experiments`, leaving `FORGE_DATA_DIR` (`/data/fabric`) on the
> image's writable layer — so any container recreation destroyed the fabric CA
> key and the SAGE provider master key, and because the credential ciphertext
> lives in Postgres and *survived*, stored keys became permanently
> undecryptable. There is now a third named volume, `forgedata`, and the
> round-trip is verified: a credential stored, every container destroyed, and
> the same value decrypted afterwards.
>
> The consequence still matters for *your* backups: `forgedata` is the volume
> whose loss cannot be recovered from, because nothing else holds that key.

---

## 4. Security posture

Stated plainly, because operating this safely depends on knowing it.

### 4.1 HTTP authentication

**Required by default since 2026-07-30.** `FORGE_AUTH` is `required` unless
you explicitly set it to `off`, so a deployment that upgrades into having
authentication gets it rather than silently continuing without.

Until then there was none — no API keys, no sessions, no users — and the
compose stack published on every interface (`FORGE_BIND` defaults to
`0.0.0.0`). Anyone who could reach the port could approve a SAGE plan, revoke
a worker, mint enrollment tokens, or write provider credentials, and the audit
trail recorded whatever name they typed into `decided_by`.

**First start.** With no accounts in the database the API creates one
administrator and logs its password **once**:

```
created the first administrator: username 'admin', password 'p6Yq…' —
this is shown once. Change it after signing in.
```

Set `FORGE_ADMIN_USERNAME` / `FORGE_ADMIN_PASSWORD` to choose them yourself
and keep the password out of the logs entirely. `GET /api/v1/health` reports
`auth.mode` and the account count, so "is this stack actually protected?" is
answerable without reading configuration.

**Sign-in.** The web UI shows a login gate before it fetches anything.
Scripts and CI use a bearer token minted at Admin → your account, or:

```bash
curl -X POST localhost:8000/api/v1/auth/tokens \
  -b session.txt -d '{"name":"ci"}' -H 'content-type: application/json'
curl localhost:8000/api/v1/sage/programs -H "Authorization: Bearer forge_pat_…"
```

**Roles.** Three, deliberately — more would be a policy engine, and the
platform already has one for what SAGE may do.

| role | may |
|---|---|
| `admin` | everything, including the SAGE gates, the fleet, provider credentials and accounts |
| `member` | read everything; create and run work |
| `viewer` | read only — every non-`GET` is refused |

**What is *not* behind it, and why.** `/api/v1/health` (a load balancer
cannot log in), `/api/v1/auth/login` and `/api/v1/auth/me` (the way in, and
the question "must I log in?"), `/api/v1/agents/*` (worker agents
authenticate with certificate-signed requests — stronger than a password, and
a session check in front of them would break every enrolled host), and
`/install/*` (installer scripts fetched by a host that has no account yet;
enrollment still needs an operator-issued token). The list lives in
`apps/api/auth.py` and a test asserts it in full.

**This is not TLS.** Sessions and tokens travel in the clear over plain HTTP.
Bind to localhost and use an SSH tunnel, or put a TLS-terminating reverse
proxy in front:

| you want | set |
|---|---|
| localhost only, reach it over an SSH tunnel (`ssh -L 8000:localhost:8000 host`) | `FORGE_BIND=127.0.0.1` |
| one specific interface | `FORGE_BIND=10.0.0.5` |
| every interface (default) | leave unset |

`scripts/forge-up.sh` prints which of these you got, and the LAN address when
it is reachable off-box.

**Turning it off.** `FORGE_AUTH=off` restores the old behaviour, for
single-user local development. Health reports it. On a stack that binds every
interface it means exactly what §4.1 used to describe.

Storage: passwords are hashed with `scrypt` (parameters recorded per hash, so
they can be raised later); sessions and API tokens are stored as SHA-256
digests, so a database dump hands nobody a working credential. Sessions are
rows rather than signed cookies specifically so that disabling an account ends
them *now* — a signed cookie cannot be revoked before it expires.

SAGE's `decided_by` is still recorded, but the *actor* on every version row is
now the identity that was proven, written as `<username> via <action>`. The
self-declared field is provenance about intent; the actor is authentication.


### 4.2 What credential encryption does and does not protect

Credentials stored through the SAGE admin screen are encrypted with Fernet
before they reach the database; the master key lives in `FORGE_DATA_DIR` mode
0600 and never in the database; no endpoint returns a stored secret (reads
expose last-4 and a fingerprint); decryption happens in exactly one function;
the credential scrubber that guards ModelRuns and error text covers stored
credentials as well as environment ones.

That protects **the artifact** — the database file, a backup, a `pg_dump`.

It does **not** protect the endpoint beyond requiring an administrator
(§4.1). Anyone who can reach
the admin port can write a credential, cause it to be used, and delete one
(limitations S1f). The `GET /api/v1/sage-admin/providers` response says so in a
`warning` field, on purpose.

Storing credentials at all is a deliberate, documented weakening of the
original "credentials only ever come from the environment" stance. The
environment still wins, so an env-configured deployment is unaffected.

### 4.3 The two-surface split

This is a **structural** security property, not an organisational one:

| surface | prefix | who may reach it |
|---|---|---|
| research | `/api/v1/sage` | the model-driven loop, the MCP adapter, researchers |
| admin | `/api/v1/sage-admin` | the human research director only |

Approval, activation, pause/resume/stop, hypothesis review, reconcile, and all
credential management live on the **admin** router. No entry in the SAGE tool
registry maps to it, so no model output can approve its own work or read the
keys it runs on. The same split exists in the fabric: the admin API
(`/api/v1/workers`, `/api/v1/jobs`) is a different router from the
certificate-signed agent API (`/api/v1/agents/*`), and a worker certificate
carries no admin authority — a worker cannot approve itself.

Note what the split does *not* do: both routers are equally
reachable by anything that can open a socket. The guarantee is "a model cannot
reach admin", not "a person cannot".

### 4.4 Untrusted input

Metric definitions and matter configurations are hostile input by assumption.
They pass a token-level allowlist parser before SymPy sees the string; YAML is
`safe_load` only; sizes and structure are schema-capped; Celery time and memory
limits bound CPU bombs. Uploaded definitions can be validated
(`POST /api/v1/metrics/validate`) but never enter the trusted library through
the API — human review plus a git commit is the only way in. Full analysis in
`docs/threat-model.md`.

### 4.5 Deliberately disabled capabilities

Matter Forge campaign execution returns **501** and autonomous search is not
wired. These are gates (B-2, B-5, B-7, B-13, B-18), not oversights. Do not
open them; see `CLAUDE.md` §6 and `docs/matter-forge-design.md` §9.

---

## 5. Operating tasks

### 5.1 Migrations

Alembic is authoritative; head is **`c5e8a72b4f10`** (`sage_provider_config`).

Each installed plugin owns a **separate** branch with its own version table
(`alembic_version_<plugin id>`), so plugin schema advances independently of
core schema. `python -m apps.coordinator.migrate` runs core first, then every
installed plugin's branch. Bare `alembic upgrade head` runs the platform's
chain **only** — a plugin's tables would simply be missing, which is exactly
the failure P-5 fixed (`relation "pendulum_runs" does not exist`).

```bash
# compose runs this for you as the `migrate` service before api/workers start
DATABASE_URL=postgresql+psycopg2://forge:forge@postgres:5432/forge \
  python -m apps.coordinator.migrate

# local dev
DATABASE_URL=sqlite:///./dev.db PYTHONPATH=. \
  .venv/bin/python -m apps.coordinator.migrate
python -m apps.coordinator.migrate --list   # branches that would run
python -m apps.coordinator.migrate --core   # platform chain only
alembic current            # what this database is at (core branch)
alembic heads              # what the code expects
```

`create_all` also runs for dev convenience, but **on SQLite only** — a model
edited without a matching migration works locally and drifts on PostgreSQL
(limitations #11). If `alembic current` and `alembic heads` disagree, fix that
before debugging anything else.

Against PostgreSQL the application creates no schema at all. Start it on a
database Alembic has never touched and it refuses, loudly:

```
apps.coordinator.store.UnmanagedSchemaError: postgresql database
postgresql+psycopg2://forge:***@postgres:5432/forge has no schema.
Run 'alembic upgrade head' before starting the application ...
```

`/api/v1/health` reports `"status": "degraded"` with `"database": false` and
the same message in `database_error`. The fix is to run the migration — do not
work around it by letting a process create the tables. A schema created that
way carries no `alembic_version` row, and Alembic can then never migrate it:
the next `alembic upgrade head` dies on the first table that already exists
and leaves the version stranded mid-chain. Compose does this for you in the
`migrate` service; a hand-rolled deployment must do it itself.

### 5.2 Enrolling a worker

Full procedure — installer one-liner, Windows, manual, self-tests, trust
caveats — in `docs/fabric-runbook.md`. The operator's shape of it:

1. `POST /api/v1/workers/enrollment-tokens` → the token is shown **once** and
   stored only as a sha256 hash.
2. Run the one-liner on the new host
   (`curl -fsSL http://coordinator:8000/install/agent.sh | bash`).
3. The host appears in `GET /api/v1/workers` as `pending_approval`. Verify the
   certificate fingerprint out-of-band for any host you do not physically
   control, then `POST /api/v1/workers/{id}/approve`.
4. The agent collects its certificate, pushes inventory, runs capability
   self-tests. The coordinator re-checks the self-test evidence before a
   capability becomes schedulable — detection alone never is.

Day-to-day: `drain`, `pause`/`resume`, `quarantine`, `revoke` — the table in
the fabric runbook.

### 5.2.1 Retiring and removing a host

`revoke` is the decommission action and is terminal: the certificate stops
authenticating immediately, and a running agent sees the 403, logs it and
**stops on its own** rather than retrying forever.

Revoking leaves the record in place. To clear it out of the fleet view:

* `DELETE /api/v1/workers/{id}`, or the per-row **delete** button in the
  Admin → Workers view;
* `POST /api/v1/workers/prune` (or **Prune revoked workers**) for the bulk
  case — it defaults to `revoked` hosts only, so an offline host you expect
  back is never quietly removed, and it reports every host it skipped with
  the reason.

Deletion is refused (`409`) only while a host is still serving (`ready` /
`busy` — drain or revoke it first) or holds open leases. **Jobs the host ran
are not a blocker**: each execution attempt stores its own snapshot of the
environment it ran in, results were pushed to the coordinator and re-verified
there, and nothing dereferences the host row to interpret an attempt. What
you lose is that host's inventory and event history — operational detail, not
evidence. The number of attempts still referencing the removed host comes
back as `attempts_retained`.

The coordinator's own host can be deleted too. It no longer re-registers
itself — but the compose `local-agent` will re-enrol on its next restart if
its state volume is also gone, and will arrive `pending_approval` again.

### 5.3 The SAGE director's two human gates

Every research iteration blocks twice, and neither gate can be passed by
anything but a human on the admin surface:

1. **Hypothesis review** — `POST /api/v1/sage-admin/hypotheses/{id}/review`
   with `{"decision":"approve","decided_by":"…"}`. A run waiting here reports
   `waiting_for: hypothesis_approval`.
2. **Plan approval** — `GET /api/v1/sage-admin/approvals`, then
   `POST /api/v1/sage-admin/approvals/{id}/decide`. The approval binds to the
   plan content hash the human saw; if the plan changed, decide returns **409**
   and a fresh approval must be requested. Never work around it — read the new
   plan.

The UI's SAGE tab does all of this without curl. Curl equivalents and the
optional level-2 repeat are in `docs/sage-runbook.md`.

### 5.4 Pausing and stopping a program

```bash
BODY='{"decision":"approve","decided_by":"director"}'
curl -X POST localhost:8000/api/v1/sage-admin/programs/<id>/pause  -H 'content-type: application/json' -d "$BODY"
curl -X POST localhost:8000/api/v1/sage-admin/programs/<id>/resume -H 'content-type: application/json' -d "$BODY"
curl -X POST localhost:8000/api/v1/sage-admin/programs/<id>/stop   -H 'content-type: application/json' -d "$BODY"
```

Pause is immediate: the scheduler refuses new runs and handlers stop advancing.
Stop is **terminal** — a cancelled program cannot be resumed; create a new one.
Every one of these lands in the program's decision trail with `decided_by` and
`surface: sage-admin`.

To take SAGE out of service entirely, see the disable procedure in
`docs/sage-runbook.md`.

### 5.5 The reconcile sweep

```bash
curl -X POST localhost:8000/api/v1/sage-admin/reconcile
```

Expires overdue approvals and re-drives every non-terminal research run from
its persisted state. It is idempotent and ledger-guarded, so it cannot produce
a duplicate submission. **Run it after every restart**, and any time runs look
stuck; each run reports its `waiting_for` or terminal `stop_reason`.

### 5.6 Fabric dispatch

```bash
curl -X POST localhost:8000/api/v1/scheduler/dispatch
```

One scheduling pass plus the heartbeat-timeout sweep (silent hosts → `suspect`,
expired leases released, attempts recorded `lease_expired`, jobs retried
elsewhere per policy). Hosts with an active lease are skipped by the
timeout sweep — the agent is single-threaded and cannot heartbeat while
executing.

**Automatic paths.** `POST /api/v1/jobs` runs a scheduling pass immediately
on create. The API process also runs a background sweep every
`FORGE_FABRIC_SWEEP_S` seconds (default 15; disabled under `FORGE_EAGER=1`
or `FORGE_DISABLE_FABRIC_SWEEP=1`). A host that resumes heartbeating after
being marked `offline` is returned to `ready` automatically. The Admin →
Workers *dispatch* button remains for an on-demand sweep.

### 5.7 Where the audit trails live

| trail | read it at |
|---|---|
| fabric per-host events (enrollment, security, leases, telemetry throttling) | `GET /api/v1/workers/{id}/events` |
| fabric job history (full attempt tree) | `GET /api/v1/jobs/{id}` |
| SAGE decisions (append-only, content-hashed; includes every admin action) | `GET /api/v1/sage/programs/{id}/decisions` |
| SAGE tool calls, allowed **and denied** | `GET /api/v1/sage/programs/{id}/tool-calls` |
| model-invocation provenance (provider, model version, prompt hash, tokens, cost, latency, routing) | `GET /api/v1/sage/programs/{id}/model-runs` |
| scientific version history (program, hypothesis, plan, claim) | `GET /api/v1/sage/programs/{id}/history` |
| experiment provenance and checksums | the bundle manifest in `EXPERIMENTS_DIR`, or `GET /api/v1/experiments/{id}/export` |

Honest scope: the version history is enforced at the application/ORM layer and
its hash chain makes tampering **detectable, not impossible** — anyone with
direct `psql`/`sqlite3` access can still edit rows, and nothing is signed or
externally witnessed (limitations S2).

---

## 6. Troubleshooting

| symptom | likely cause | what to do |
|---|---|---|
| `GET /api/v1/health` → `status: degraded` | the response names it: `database: false` (bad `DATABASE_URL`, unmigrated, Postgres not up) or `experiments_dir: false` (`EXPERIMENTS_DIR` points at something that is not a directory) | fix the named check; `sage.error` in the same response flags a SAGE-side read failure without 500ing |
| `GET /api/v1/health` itself returns 500 | `EXPERIMENTS_DIR` cannot be created (permissions, read-only mount) | fix the mount; §3.2 |
| `POST /api/v1/experiments` returns 202 but the experiment stays `queued` | no Celery worker consuming, or Redis unreachable | check the `worker-symbolic` container's logs (`/api/v1/queue-workers` is only populated once a worker has executed a task, so an empty list is not proof of anything); for a no-broker run use `FORGE_EAGER=1` |
| bundle/CA writes fail with permission errors in Docker | named volumes inherit ownership from the image path; `/data` must be writable by the non-root `forge` user | the Dockerfile `chown`s `/data`; a hand-mounted volume needs the same |
| `docker compose up` fails to bind port 8000 | host port already taken | `FORGE_PORT=8100 scripts/forge-up.sh` (the helper detects this before touching compose) |
| agents authenticate fine, then fail after a redeploy | `FORGE_DATA_DIR` was not persisted, so the CA changed | §3.3 — restore the CA key, or re-enroll every host |
| `timestamp outside window` / auth failures on the agent API | clock skew beyond the ±120 s signature window | run NTP everywhere; persistent `clock_skew_estimate_s` warnings in heartbeats are the early sign |
| a host goes `suspect` and its work is retried elsewhere | 3 missed heartbeats (15 s each) | expected behaviour; the returning host must re-heartbeat and re-validate expired capabilities |
| fabric jobs sit `pending` forever | no ready host matching the job (F-14: default compose has the coordinator stuck at `validating`), or the background sweep / create-time dispatch found nobody eligible | check `GET /api/v1/workers/fleet` → `capabilities_ready`; enroll an agent; call `POST /api/v1/scheduler/dispatch` to force a pass; confirm host state is `ready` not `offline` |
| an attempt ends `quarantined_artifacts` | coordinator-side checksum or known-answer re-verification failed — a worker's result is evidence, never verdict | treat as an integrity incident; inspect the staged artifacts and the host's events |
| `database is locked` | SQLite under multi-process write pressure | move to PostgreSQL (limitations #10/S1d) |
| non-finite floats rejected by PostgreSQL JSON columns | NaN/Inf reached a persisted model | the store has a transport guard, but the real fix is upstream: keep non-finite values out of the model and label the result C0/failed |
| `POST /api/v1/matter/campaigns` → **501** | intentional: campaign execution is gated on B-2/B-5/B-7/B-13/B-18 | not a bug; the response lists the gates |
| `POST /api/v1/matter/configurations/{id}/simulate` → 422 on `max_gate>2` | gates 3–5 are not implemented | use `max_gate<=2` |
| SAGE step returns `waiting_for: hypothesis_approval` / `human_approval` / `program_resumed` | the run is at gate 1 / gate 2 / paused | §5.3, §5.4 |
| SAGE run stops with `policy denied …` | autonomy level or an allowlist refused an action | read the audited decision in `tool-calls` |
| SAGE run stops with `evidence verification failed …` | a bundle failed re-verification | integrity incident — inspect the bundle on disk before anything else |
| `429` on propose-hypothesis | model-token budget exhausted | raise limits on a *new* program version, or accept the stop |
| `409` on propose-hypothesis | an identical request is still in flight (`FORGE_SAGE_CLAIM_WAIT_S`), or a quorum was divided | retry with the **same** idempotency key — it converges on the reserved id. A divided quorum is a result awaiting a director, not a retryable error |
| `409` on approvals `/decide` | the plan hash changed after approval was requested | inspect the new plan; expect a fresh approval request |
| `503 circuit open` | a provider failed repeatedly | fix the provider, restart the process (the breaker is per-process, limitations S1b), then reconcile |
| `502` with a `model_run_id` | the model run failed or was rejected; the run is persisted | read that ModelRun for the error |
| provider `test` reports a missing SDK | optional extras are not installed | `pip install -e ".[llm]"` (Anthropic) or `".[embeddings]"` (Voyage); `".[mcp]"` for the MCP adapter |
| stored credential stops working after moving hosts | `provider-secret-key` was not moved with the database | re-enter the credentials; §3.3 |

If a number looks wrong rather than a service looking broken, the platform's
own rules apply first: results carry `ResultQuality` / `ConfidenceLevel`,
NaN is flagged with its offending fraction and never masked, and "no violation
detected" is not "condition satisfied". Start at `docs/limitations.md`.
