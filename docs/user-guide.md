# User guide

For a scientifically literate newcomer — a physicist or research engineer —
who has a Metric Forge instance running and wants to *do* something with it.
It assumes no knowledge of the codebase. If you want to run the service,
enroll workers, or configure a model provider, read `docs/admin-guide.md`
instead; if you want to change the code, read `ARCHITECTURE.md` and
`CLAUDE.md`.

Every command and every number printed below was executed against a running
instance while writing this guide.

---

## 1. What this is, and what it is not

Metric Forge is a computational general-relativity platform. You give it a
spacetime metric or a physically parameterized matter configuration; it
computes the tensor chain or the stress-energy contributions, checks the
result against known answers, evaluates the energy conditions, and writes a
checksummed bundle recording exactly how the numbers were produced.

**It is not a warp-drive designer.** It does not search for a metric that
would let you travel faster than light, and the machinery that would let it
try is deliberately switched off (§8). Its first responsibility is to
reproduce established results correctly — Minkowski, Schwarzschild,
Alcubierre 1994, Natário 2002, the ideal parallel-plate Casimir effect, the
shell theorem, Lense–Thirring frame dragging. Only against that baseline is
anything it says about a novel configuration worth reading.

The honest summary of what it is good for:

* **Reproducing and inspecting known geometries.** Full symbolic tensor chain
  with exact known-answer checks, and a second, independently derived
  symbolic backend that cross-checks the first.
* **Quantifying energy-condition violation** on a grid, with the sampled
  observer families and violation fractions stated rather than summarized.
* **Computing well-understood matter effects** — Casimir pressure between
  ideal plates, Newtonian gravity, gravitomagnetic frame dragging — inside a
  staged funnel that refuses to produce a number when the model does not
  apply.
* **Keeping an auditable record.** Every result is traceable to a bundle with
  the source commit, dependency versions, seeds and per-artifact checksums.

And what it is *not* good for: it will not tell you whether a warp drive is
possible, it will not do finite-temperature or finite-conductivity Casimir
work, it has no electromagnetic path, it cannot trace a geodesic, and it
cannot run a search campaign. §8 is the full list.

---

## 2. Getting a running instance

Two ways in. Both are covered in more detail in `README.md` and
`docs/admin-guide.md`.

**Docker (full stack — Postgres, Redis, Celery workers, API, UI):**

```bash
scripts/forge-up.sh            # FORGE_PORT=8100 scripts/forge-up.sh  if 8000 is taken
```

`scripts/forge-down.sh` stops it and keeps your data; `scripts/forge-clean.sh`
destroys the volumes. Raw `docker compose up` still works, but the helper
waits for the API to actually report healthy and stamps the build with the
commit it came from, which is what makes bundle provenance meaningful.

**Local, no broker.** `FORGE_EAGER=1` runs work synchronously in the API
process — no Redis, no Postgres, everything in SQLite. This is the mode used
throughout this guide.

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e ".[service,dev]"
FORGE_EAGER=1 .venv/bin/uvicorn apps.api.main:app --reload
```

Either way the browser UI is at <http://localhost:8000> and the interactive
OpenAPI docs at `/docs`.

Three environment variables decide where your data lands. Set them if you
want to keep an exploratory session away from your main store — everything in
this guide was run that way:

| variable | what it controls | default |
|---|---|---|
| `DATABASE_URL` | experiment/analysis/SAGE records | `sqlite:///./forge.db` |
| `EXPERIMENTS_DIR` | reproducible bundles on disk | `./experiments` |
| `FORGE_DATA_DIR` | fabric CA key, artifact secret, staging | `./data` |

> **You will need to sign in.** Authentication is required unless you set
> `FORGE_AUTH=off`. On first start the API creates one administrator and logs
> its password once (or set `FORGE_ADMIN_USERNAME`/`FORGE_ADMIN_PASSWORD`).
> What it is *not* is transport security: sessions travel in the clear over
> plain HTTP, so bind the service to localhost or put a TLS-terminating proxy
> in front (limitation #13).

---

## 3. The four layers

You will meet the platform as four layers stacked on one another. Each adds
a new kind of question you can ask.

### v0.1 — Metric Forge: geometry

You supply a metric as a schema-validated YAML file: coordinates, signature,
named parameters, and the metric components as restricted expressions. The
pipeline computes the inverse metric, determinant, Christoffel symbols,
Riemann, Ricci, Ricci scalar, Einstein tensor, the implied stress-energy
`T_μν = G_μν/8π` in geometrized units, and the Kretschmann scalar. It then
runs that metric's known-answer validation suite, evaluates NEC/WEC/SEC/DEC
over Eulerian and sampled observers on a grid you specify, and writes a
bundle.

Four metrics ship in `metrics/` and are trusted (they have validation
suites): `minkowski`, `schwarzschild`, `alcubierre`, `natario`. You can
upload your own definition to `POST /api/v1/metrics/validate` for a dry-run
parse, but an unvalidated metric of your own has no known-answer suite behind
it — its numbers carry the pipeline's word and nothing more.

The metric file format is `docs/metric-definition-spec.md`. Expressions go
through a token-level allowlist parser before SymPy sees them; metric files
are treated as hostile input.

### v0.2 — Matter Forge: configurations and predicted effects

Instead of writing a metric down, you describe an apparatus: components with
shapes, materials and motions, and/or quantum boundaries such as a
parallel-plate array. That *genome* is compiled deterministically into a
*phenotype*, then run through a staged solver funnel:

| gate | name | what it does |
|---|---|---|
| 0 | schema and topology | schema, restricted parsing, geometric consistency |
| 1 | engineering sanity | material limits, hoop stress, rim speed — hard rejections live here |
| 2 | fast physical approximations | analytic models: Casimir, Newtonian gravity, Lense–Thirring |
| 3–5 | — | **not implemented**; explicitly rejected, never approximated |

Everything a Gate-2 model produces is capped at confidence **C2** (§7.4).
Configurations can be mutated by versioned, seeded operators with full
lineage, so you can ask "what changes if I halve the plate separation" and
get a parent/child comparison with the mutation recorded.

Format: `docs/matter-configuration-spec.md`. Design and scope:
`docs/matter-forge-design.md`.

### v0.3 — Worker Fabric: distributed execution

The same work, spread across enrolled hosts. As a *user* this layer is mostly
invisible and mostly not yours to drive — it is the operator's surface
(`docs/admin-guide.md`, `docs/fabric-runbook.md`). One property of it matters
scientifically and you should know it:

> **A worker's reported success is evidence, not verdict.** The coordinator
> re-verifies artifact checksums and re-runs known-answer validation before an
> attempt is allowed to complete. A worker cannot declare its own result
> valid, and verification anti-affinity (`different_host`, `different_backend`,
> `different_architecture`) is a hard scheduling filter, not a preference.

You can watch a fleet behave without owning one:

```bash
.venv/bin/python scripts/run_fabric_demo.py
```

### v0.4 — SAGE: research orchestration

SAGE (Scientific Agentic Guidance and Experimentation) is a bounded, audited
AI layer that proposes falsifiable hypotheses, designs baseline-plus-mutation
experiment plans, and interprets validated results. It has no scientific
authority whatsoever:

> **SAGE chooses what to investigate. Warp Forge decides what is valid.**

Structurally: SAGE's only actions are typed tools in a closed server-side
registry — no shell, no SQL, no arbitrary Python, no network. Its submission
tools call the *same* application services the human API calls. Every model
invocation is a persisted `ModelRun` (provider, model version, prompt content
hash, tokens, cost, latency, status). Every tool attempt, allowed or denied,
lands in an append-only audit. Two human gates — hypothesis review and
plan-hash-bound approval — sit inside every iteration, and the approval
surface is a separate router that nothing on the model-facing surface can
reach.

By default it runs a deterministic `mock` model provider: no API keys, no
network, fully reproducible. That is what the demo in §6 uses.

---

## 4. Walkthrough: run a known metric

Start with the case where you already know the answer.

```bash
.venv/bin/python \
    ../forge-experiments/plugins/geometry/scripts/run_experiment.py \
    schwarzschild -p mass=1.0 \
    --bounds r=2.5:10 theta=0.1:3.0 --resolution 16 --slice t=0 phi=0
```

(The script travels with the geometry plugin, not the platform — the platform
repository contains no physics. Adjust the path to wherever you cloned
`forge-experiments`.)

```
experiment  e4324d5390d848b2ac15f82bbd1bee12
status      completed
validations 5/5 passed, 0 failed
bundle      .../experiments/e4324d5390d848b2ac15f82bbd1bee12
```

The script runs in-process; it needs no broker and no `FORGE_EAGER`. It
writes a bundle under `EXPERIMENTS_DIR` and a row in `DATABASE_URL`.

### What is in the bundle

```
manifest.json          provenance: source commit, dependency versions, seeds,
                       artifact checksums, warnings
summary.md             human-readable digest of the above
metric.json            the exact metric definition used, with its content hash
expressions.json       the symbolic tensor chain
validations.json       known-answer records: expected, computed, residual, tolerance
cross_backend.json     the second symbolic backend's comparison
energy_conditions.json NEC/WEC/SEC/DEC report
arrays/*.npz           grid + energy-density field
```

`summary.md` opens with the provenance you need to cite a result:

```
* Metric: **schwarzschild** v1.0.0 (hash `9180ae2a1f7f`)
* Parameters: `{'mass': 1.0}`
* Solver: sympy, precision float64, seed 0
* Source commit: `ad564dece1a2`
* Units: geometrized (G = c = 1)
```

and the validation table:

| check | status | residual | tolerance |
|---|---|---|---|
| schwarzschild.ricci_zero_vacuum | passed | 0.0 | 0.0 |
| schwarzschild.ricci_scalar_zero | passed | 0.0 | 0.0 |
| schwarzschild.einstein_zero_vacuum | passed | 0.0 | 0.0 |
| schwarzschild.riemann_nonzero | passed | 0.0 | 0.0 |
| schwarzschild.kretschmann | passed | 0.0 | 0.0 |

A tolerance of `0.0` is not a rounding artifact: these are exact symbolic
identities, and `sympy.simplify` had to reach literal zero. The Kretschmann
check compares the pipeline's output against `48*M**2/r**6` (MTW; Henry
2000). Read §7 for what "passed" is and is not worth.

### The same thing over HTTP

With the API running, submit a warp metric and read the interesting part —
the energy conditions:

```bash
curl -s -X POST http://localhost:8000/api/v1/experiments \
  -H 'content-type: application/json' -d '{
  "metric_name": "alcubierre",
  "parameter_values": {"velocity": 0.5, "radius": 1.0, "wall_steepness": 8.0},
  "grid": {"bounds": {"x": [-3, 3], "y": [-3, 3]},
           "resolution": {"x": 24, "y": 24},
           "slice_values": {"t": 0, "z": 0}}}'
```

```json
{"id":"2c278b8c8214452abfda0c0abb61c037","status":"completed",
 "spec_hash":"ba07921fea54cadd2133a2aeac8e9a3e378eb29cc3b3add362293b8e967c0505"}
```

In eager mode the work is done by the time you get the response; on the full
stack the status will be `queued` and you poll `GET
/api/v1/experiments/{id}`. Then:

```bash
curl -s http://localhost:8000/api/v1/experiments/<id>/validations
curl -s http://localhost:8000/api/v1/experiments/<id>/visualizations
curl -s -o bundle.zip http://localhost:8000/api/v1/experiments/<id>/export
```

The validations reproduce Alcubierre's eq. 19 energy density to a relative
residual of `1.17e-13` against a declared tolerance of `1e-8`, and the
energy-condition report says:

```json
"WEC": {"status": "confirmed_violation",
        "min_value": -6.218021347646903,
        "violation_fraction": 0.18049172794117646,
        "violating_point_fraction": 0.447265625,
        "samples": 8704, "observers": "eulerian+sampled", "tolerance": 1e-09}
```

All four conditions are violated on this grid — which is the known, published
property of the metric, and the reason the platform can be trusted to notice
it. Note what the record refuses to collapse: the fraction of violating
*(point, observer)* pairs and the fraction of violating *grid points* are
different numbers and both are reported.

The same experiment is available in the UI: **Builder** to submit, **Results**
for validations, the energy-condition report and the energy-density heatmap
(`docs/screenshots/results.png`), and an export button for the bundle.

---

## 5. Walkthrough: a matter configuration and its energy account

Now describe an apparatus rather than a geometry. The full narrated version
is a script:

```bash
.venv/bin/python scripts/run_matter_demo.py
```

It runs the Casimir vertical path and the rotating-shell classical case end to
end. Here is the same path through the API, one step at a time.

**Describe the apparatus.** Two gold plates, 100 nm apart, 1 cm²:

```json
{"name": "casimir_stack_guide", "version": "0.1.0",
 "description": "2 gold plates, 100 nm gap, 1 cm^2",
 "coordinate_system": {"type": "cartesian", "units": "SI"},
 "quantum_boundaries": [{
   "id": "stack", "type": "parallel_plate_array",
   "plate_count": 2, "plate_area_m2": 1e-4, "separation_m": 1e-7,
   "plate_thickness_m": 1e-4, "material_model": "ideal_conductor",
   "plate_material_id": "gold", "temperature_k": 0.0}],
 "observation_regions": [{"id": "center", "type": "point", "position": [0,0,0]}]}
```

```bash
curl -s -X POST http://localhost:8000/api/v1/matter/configurations \
     -H 'content-type: application/json' --data-binary @genome.json
# {"id":"5c922fd9…","genome_hash":"4a931249…","validation_state":"draft"}
```

Note `"validation_state": "draft"`. A stored configuration is quarantined by
default; nothing trusts it because you posted it.

**Validate and simulate.**

```bash
curl -s -X POST .../matter/configurations/<id>/validate
# {"valid":true,"phenotype_hash":"8c696dd2…","warnings":[]}

curl -s -X POST .../matter/configurations/<id>/simulate
# {"analysis_id":"4dbf44ff…","status":"completed",
#  "highest_gate_completed":2,"bundle":"matter-4dbf44ff…"}
```

`highest_gate_completed: 2` is the ceiling, not a partial run: Gates 3–5 do
not exist yet and are rejected explicitly rather than approximated. Asking for
one is a 422, not a guess:

```
POST .../simulate?max_gate=3
→ 422 "gates 3–5 are not implemented; requested gates will be reported as
       not_implemented — call with max_gate<=2, or see
       docs/matter-forge-design.md §6"
```

**Read the energy account.** This is the part worth dwelling on:

```bash
curl -s .../matter/configurations/<id>/stress-energy
```

```json
"energy_account": {
  "local_min_energy_density_j_m3": -4.333752574825845,
  "integrated_vacuum_energy_j": -4.333752574825845e-11,
  "apparatus_rest_energy_j": 34727900106390.637,
  "support_energy_j": 0.0,
  "total_system_energy_j": 34727900106390.637,
  "vacuum_reference": "free_space",
  "warning": "A locally negative renormalized vacuum-energy density does not
              imply that the complete apparatus has negative total mass-energy."
}
```

The negative number is real and is the whole reason the Casimir effect is
interesting here. The integrated vacuum energy is also about **twenty-four
orders of magnitude** smaller in absolute value than the rest energy of the
plates that produce it (4.3e-11 J against 3.5e+13 J), and the account is
built so that you cannot see one without the other. Any presentation of the
local negative density alone — including one you might be tempted to write —
misrepresents what was computed.

The contribution record carries the tensor form
(`diag(-1, 1, 1, -3) × π²ħc/720a⁴`, Brown–Maclay), the confidence (`2`), and
its own warning: finite-conductivity corrections of order 5–15 % are expected
at this separation for real metals and **the correction model is
unavailable**. It does not apply a fudge factor; it tells you the number is an
ideal-conductor, T = 0 idealization and leaves the correction to you.

**Mutate and compare.** Halve the separation with a seeded, versioned
operator:

```bash
curl -s -X POST .../matter/configurations/<id>/mutate \
  -H 'content-type: application/json' \
  -d '{"operator":"alter_separation","params":{"target":"stack","factor":0.5},
       "seed":42,"reason":"expect u x16"}'
```

Simulate the child, then `GET .../configurations/<child>/compare-parent`:

```json
"local_min_energy_density_j_m3": {"parent": -4.333752574825845,
                                  "child":  -69.34004119721352},
"vacuum_energy_j":               {"parent": -4.333752574825845e-11,
                                  "child":  -3.467002059860676e-10}
```

Ratios 16.000 and 8.000 — `u ∝ a⁻⁴` and `E ∝ a⁻³`, as the closed forms
require. `GET .../lineage` returns the ancestor chain and the full mutation
record (operator, version, before/after parameters, seed, reason, timestamp),
so the child's provenance is not a note you kept somewhere.

There is also a direct calculator that skips the configuration store, useful
for a quick number:

```bash
curl -s -X POST http://localhost:8000/api/v1/matter/casimir/analyze \
  -H 'content-type: application/json' \
  -d '{"separation_m":1e-7,"plate_area_m2":1e-4,"plate_count":2,
       "material_model":"ideal_conductor","temperature_k":0.0}'
# force_per_area_pa: -13.001257724477536      (literature: −13.00 Pa)
# confidence: "C2",  validity: "idealized"
```

---

## 6. Walkthrough: a SAGE research iteration

```bash
FORGE_EAGER=1 .venv/bin/python scripts/run_sage_demo.py
```

Self-contained: temporary database and bundle store, the deterministic mock
provider, no keys, no network. It runs one complete governed iteration and
narrates each step. What you should watch for:

**It stops for you, twice.** After the planner proposes a hypothesis the run
reports `waiting_for=hypothesis_approval` and does nothing further. After the
designer produces a plan and the skeptic critiques it, it reports
`waiting_for=human_approval`. The approval binds to the plan's content hash —
if the plan changes, the approval you gave is invalid (409) rather than
silently carried over.

**The skeptic has teeth.** In the demo it returns a `major` critique —
*"Single resolution; no convergence evidence yet."* — which is recorded and
carried into the claim's limitations rather than being a veto. Had it vetoed,
the plan would have been superseded and the iteration would have ended as a
durable negative result. Critiques are never deleted; the persisted critique
record *is* the veto authority.

**The decision trail is the record.** Twenty-two content-hashed decisions for
one iteration:

```
activate → observe → model_routing → propose_hypothesis → human_review →
model_routing → design_plan → model_routing → critique_plan → policy_check →
request_approval → human_review → execute → policy_check → model_routing →
interpret_result → model_routing → challenge_result → create_claim →
model_routing → update_memory → promote
```

Read it with `GET /api/v1/sage/programs/{id}/decisions`; the model calls that
produced them are at `…/model-runs` and every tool attempt, allowed or
denied, at `…/tool-calls`.

**Evidence is re-verified, not asserted.** The resulting claim links to two
analyses, each with an artifact checksum:

```
claim (level 1): Observed (level 1): Reducing plate separation …
  evidence [baseline_for] 4b04a604b653… checksum c8a8dea4b4a4…
  evidence [supports]     6cd5bfb59cba… checksum 7ab63dbd489e…
  limitations: single run, no convergence study, no independent reproduction
  missing for level 2: ['repeated_result_within_tolerance']
```

Before a claim may cite a source, the coordinator re-checks that the analysis
exists and completed, that the submission ledger proves *this program's plan*
produced it, and that every artifact checksum re-verifies against the bytes on
disk. A model summary is never evidence.

**Promotion is arithmetic.** `POST /api/v1/sage/claims/{id}/repeat` re-runs
the approved plan and compares observables:

```
tolerance: relative 1e-09, absolute 0.0 (seed 1836325595)
compared 14 observables; mismatches: none
promoted: True → level 2 (no model was consulted)
still missing for level 3: ['passing_convergence_study']
```

No model is invoked in the repeat and no model opinion can affect it. A repeat
that disagrees returns 200 with `promoted: false` and durably records
counterevidence, a reproducibility critique and a rejection — a negative
result is an outcome, not an error.

Then read §7.5 before you believe the level-2 claim means very much.

---

## 7. How to read a result

This is the section the guide exists for. The platform reports epistemic
status alongside every number precisely so that you do not have to infer it,
and the labels are not decorative — each one means something narrow.

### 7.0 The plain-language layer in the UI

The Runs & Results view puts three things above the tables, so that the
labels below are readable without this document open:

* **A verdict banner** in a sentence — what the run found, in words, rather
  than a status enum. It restates the tables; it never adds to them.
* **A glossary** of every status the run can report, including the two that
  cause the most trouble: `confirmed_violation` means the run *proved* the
  condition is violated somewhere on the grid (for a warp metric this is the
  **expected** result, not a failure), and `no_violation_detected` means only
  that nothing was found *on the sampled points* — it is not "satisfied", and
  §7.3 explains why the distinction is load-bearing.
* **An instrumented heatmap** — labelled axes, a colorbar in physical units,
  and a hover readout — because an unlabelled colour field invites reading
  structure into it that the numbers do not support.

**Compare Runs** goes one step further: given a parameter sweep, it plots the
runs log-log and fits an exponent, turning a table of numbers into the
scaling law they imply. The first real result out of it was that Alcubierre's
peak negative energy density goes as **v²σ², essentially independent of R** —
exactly ×4.00 per doubling of velocity. The fit is a description of the runs
you selected, not a claim about the family; it is honest only over the range
actually sampled.

### 7.1 `ResultQuality` — how a quantity was obtained

Every `ComputationResult` carries one of these. They are never collapsed into
a single "confidence".

| value | meaning |
|---|---|
| `exact_symbolic` | closed-form symbolic result; the strongest thing the pipeline produces |
| `numerical_approximation` | evaluated on a grid at declared precision (float64 by default) |
| `inferred` | derived from other results rather than computed directly |
| `unresolved` | **the computation did not complete** — not zero, not small, not available |
| `solver_failure` | the solver broke down |
| `coordinate_dependent` | meaningful only in the stated chart |
| `invariant` | chart-independent |

`unresolved` is the one that catches people out. On the Alcubierre run above,
the Kretschmann scalar comes back `unresolved` — the unsimplified four-index
contraction is expression-swell prohibitive, so the platform declines rather
than emitting a truncated expression. A number the platform could not produce
is a recorded state, never a silent gap and never a zero.

### 7.2 Validation records — known answers, with residuals

`validations.json` (and `GET …/validations`) holds one record per check with
`expected`, `computed`, `tolerance`, `residual`, `evidence` and
`solver_backend`. Statuses are `passed`, `failed`, `inconclusive`,
`computation_failed`. Tolerances are declared in `docs/validation-report.md`,
not chosen per run: exact 0 for symbolic identities, relative 1e-8 for numeric
spot-checks against published closed forms, absolute 1e-9 for energy-condition
sign tests.

A `passed` here means *this metric reproduced its published property at this
tolerance*. It says nothing about a metric you wrote yourself, which has no
suite.

One asymmetry to keep in mind: simplification is heuristic. Large metrics run
unsimplified, and a `simplify()` that fails to reach zero would report a false
`failed` on an exact check. The platform mitigates specific cases (trig
abstraction for Natário) but the general problem is undecidable, so a `failed`
on an exact symbolic identity is a reason to investigate, not automatically a
physics result.

### 7.3 Energy conditions — why "no violation detected" is not "satisfied"

Energy conditions are quantified over **all** timelike or null vectors. This
platform *samples*: the Eulerian observer on the full grid, plus random boosts
of the local orthonormal tetrad, deterministic under the experiment seed.
Therefore only four outcomes are honest, and the report uses exactly these:

| status | what it licenses you to say |
|---|---|
| `confirmed_violation` | **rigorous.** A sampled observer measured a value below −tolerance. One counterexample is a proof of violation. |
| `no_violation_detected` | **evidence only.** Every sample was ≥ −tolerance. This is *not* a proof that the condition holds — the violating observer may simply not have been sampled. |
| `inconclusive` | sampling was too sparse, or non-finite values appeared at some points |
| `failed` | the computation itself broke down |

The Schwarzschild run in §4 returns `no_violation_detected` for all four
conditions with `min_value: 0.0` over ~4 000–4 350 samples. Schwarzschild is a
vacuum solution, so this is exactly right — and it is still not a proof, and
the platform will not call it one. If you write "Schwarzschild satisfies the
WEC" on the strength of that record, the record did not tell you so.

The asymmetry is fundamental, not a limitation to be engineered away:
violation is existentially quantified and therefore provable by example;
satisfaction is universally quantified and not provable by sampling.

Alongside the status, read `violation_fraction` (fraction of sampled
point/observer pairs), `violating_point_fraction` (fraction of grid points
with any violation), `min_value`, `samples` and `tolerance`. A violation at
`min_value = -1e-9` on 0.01 % of points is a different claim from the
Alcubierre bubble wall.

### 7.4 `ConfidenceLevel` C0–C6 — how much a matter result is worth

Matter Forge attaches a confidence to every contribution and every effect.

| level | name | what it takes |
|---|---|---|
| **C0** | invalid | the value is not computable; reported as such rather than approximated |
| **C1** | exploratory proxy | outside the model's validated domain (e.g. sub-10 nm plate separation) |
| **C2** | supported approximation | an analytic/numerical approximation of a supported model — **the ceiling of everything Gate 2 produces today** |
| **C3** | converged numerical | needs a convergence study; Gate 3 does not exist yet |
| **C4** | cross-validated | needs an independent solver (backlog B-2) |
| **C5** | literature benchmarked | attaches to *models* via the validation suite, not to arbitrary configurations |
| **C6** | experimentally reproduced | **the platform can never assign this** |

In practice today: every number you get from a matter analysis is C2 or below.
The Casimir *model* is literature-benchmarked (−13.0013 Pa at 100 nm against
the ideal-metal −13.00 Pa), but that C5 belongs to the model in the validation
report, not to your configuration's output.

Read the accompanying `approximation` string and `warnings` list every time.
"C2, ideal conductor, T=0, finite-conductivity corrections 5–15 % expected and
unavailable" is a much narrower statement than "C2".

### 7.5 The SAGE claim ladder 1–6

A SAGE `Claim` carries a level. Levels are enforced in code
(`forge_sage.claims`), by objective requirement keys — never by a model's
stated confidence. Promotion moves exactly one rung and requirements
accumulate.

| level | name | requirement introduced | reachable today? |
|---|---|---|---|
| **1** | observation | `valid_evidence_link` | yes |
| **2** | reproducible observation | `repeated_result_within_tolerance` | yes, via `POST /claims/{id}/repeat` |
| **3** | numerically converged | `passing_convergence_study` | **no** |
| **4** | independently reproduced | `independent_backend`, `independent_host_or_architecture`, `comparison_within_tolerance` | **no** |
| **5** | physically plausible candidate | engineering gates, complete energy accounting, geodesic/tidal/causality checks, explicit limitations | **no** |
| **6** | experimentally supported | `human_approval`, `external_evidence_record` | **never autonomously** |

Nothing in the platform produces the requirement keys for levels 3+, so
`assert_can_promote` refuses them by construction rather than by policy.

**What a level-1 claim actually means:** one run, of one plan, at one
resolution, on one machine, whose cited artifacts still checksum-verify.
That is it. The claim itself says so — the demo's claim carries
`limitations: single run, no convergence study, no independent reproduction`.
It is a record that a computation happened and produced these numbers. It is
not a finding.

**What a level-2 claim actually means, and this matters:** the repeat re-runs
*the same code, on the same host, in the same container, with the same
plan-derived seed*. It can only show that the result is a deterministic
property of its recorded inputs. It shows nothing about numerical convergence
(level 3) and nothing about independence from this implementation or this
machine (level 4). It also re-runs only the analysis path — the mutated child
configuration is reused rather than re-derived, so a non-determinism bug in a
mutation operator would not be caught by it. The default tolerance (relative
1e-9, absolute 0) is deliberately tight enough to absorb floating-point
ordering noise and nothing else; a caller may widen it, and the widened value
is recorded in the decision trail so a loose tolerance is visible rather than
hidden.

So: a level-2 claim is *weak evidence, deliberately*. Treat "promoted to
level 2" as "this is reproducible determinism", never as "this is reproduced".

### 7.6 Cross-backend verification and `independently_verified`

Exact results are computed twice by independently derived code: the
coordinate Christoffel/Riemann pipeline, and an orthonormal-frame Cartan route
that builds a tetrad, derives Ricci rotation coefficients from anholonomy
coefficients, and never forms a coordinate Christoffel symbol or inverts the
metric matrix. `cross_backend.json` in every bundle records the comparison
quantity by quantity, and states its own limits in the artifact:

> "Catches index, sign, convention, algebra and transcription errors in either
> path; does **not** catch a bug inside SymPy itself, which both paths would
> inherit."

Read `independently_verified: true` on a validation record as *two independent
implementations on the same computer-algebra system agreed on every compared
quantity*. Agreement is only ever claimed for the quantities actually compared
— inverse metric, Ricci, Ricci scalar, Einstein, stress-energy, and Kretschmann
where both backends computed it. The Riemann tensor is not part of the
cross-check. It is not a second CAS, and it is not a second machine. Where
symbolic reduction does not terminate, agreement rests on seeded numeric
sampling inside a fixed coordinate box, which can miss a disagreement confined
to a region it never visits. An inconclusive comparison is recorded as
`inconclusive` and never as verification.

The check runs by default for metrics inside the simplification budget
(Minkowski, Schwarzschild) and is opt-in for warp metrics via
`FORGE_CROSS_VERIFY=1`.

### 7.7 Provenance — what makes a number citable

Every result is traceable to a bundle carrying the metric content hash, the
spec hash, the source commit, dependency versions, seeds, and a sha256 per
artifact. The same spec produces byte-identical symbolic artifacts (this is
tested). When you quote a number from this platform, quote the experiment id
and the spec hash with it; when you export a bundle, the recipient can
re-verify every artifact against its checksum without trusting you.

### 7.8 A short checklist

Before you believe a result from this platform:

1. What is the `ResultQuality` / `ConfidenceLevel` / claim level?
2. Did a known-answer suite run, and what was the residual against what
   declared tolerance?
3. Is the energy-condition status a `confirmed_violation` (proof) or a
   `no_violation_detected` (evidence)?
4. What does the `approximation` string and the `warnings` list exclude?
5. Was it `independently_verified`, and do you know what that phrase covers?
6. Does the energy account show the positive total alongside the negative
   local density?
7. Is the bundle's manifest intact, and do the artifact checksums verify?

---

## 8. What it cannot do

Drawn from `docs/limitations.md`, which is longer, more specific, and worth
reading in full. The load-bearing items for a user:

**Search does not run.** `POST /api/v1/matter/campaigns` schema-validates your
campaign spec and then returns **501**, with this as the `detail`:

```json
{"message": "campaign spec is schema-valid, but campaign execution is not
             available in v0.2.0",
 "gated_on": ["B-2 independent solver verification",
              "B-5 geodesic and tidal diagnostics",
              "B-7 quarantine/promotion workflow",
              "B-13 worker capability enforcement",
              "B-18 proper-volume energy accounting"],
 "reference": "docs/matter-forge-design.md §9"}
```

This is a deliberate gate, not an unfinished feature. Mutation, lineage and
comparison work; automated search over configurations does not, because the
verification machinery that would make its output trustworthy is not built
yet. SAGE cannot open these gates either.

**Claims cap at level 2.** See §7.5. Levels 3+ have no producer for their
requirement keys.

**No live-API-verified model provider.** SAGE's `mock` provider is the only
one CI exercises. The hosted `anthropic` provider and the `local`
OpenAI-compatible provider are wired behind the same interface and tested
against a fake SDK object — request construction, refusal handling, error
classification, usage/cost mapping, secret scrubbing — but **no real HTTP call
has ever been made**. Wire-level details are unconfirmed and the per-model
price table is a hand-maintained constant that will drift. Treat your first
live run as an integration test. The same is true of the hosted embedder
(`FORGE_SAGE_EMBEDDER=voyage`) and of the MCP adapter, which has never been
run against a real MCP client.

**Energy-condition absence is only evidence.** §7.3. This will not change; it
is a property of sampling, not of the implementation.

**Research-memory search is lexical, not semantic.** SAGE's memory search over
hypotheses, claims, critiques and decisions ranks by a hashing-trick vector
over word unigrams and in-word character 4-grams. It measures shared
vocabulary and morphology, not meaning: a genuine paraphrase with disjoint
vocabulary will not surface the falsified work it duplicates. Treat it as a
strictly better substring search, not as recall over meaning.

**One CAS.** The cross-backend check (§7.6) is two independent implementations
on SymPy. A SymPy-internal bug is invisible to both.

**Casimir is ideal-conductor, T = 0, parallel plates.** Finite conductivity,
finite temperature, roughness and every other cavity geometry return
`model_unavailable` rather than a number. Sub-10 nm separations are classified
`speculative` (C1).

**No electromagnetic path.** EM systems are schema-reserved and rejected by
the compiler (B-20).

**No geodesic tracing, tidal tensors, horizon finding or causality
diagnostics.** Scoring components that depend on them default to 0 — visibly,
in the score record.

**Kretschmann for warp metrics is deferred**, marked `unresolved` (§7.1).
Numeric Kretschmann on grids is backlog, so there is no invariant-based
singularity classifier: the r = 2M grid warning correctly refuses to call the
region a curvature singularity, and equally cannot rule one out.

**Graded densities use a spherically symmetric volume-weighted mean** for mass
and inertia — recorded in every phenotype's approximations list.

**Declared metric `assumptions` are not fed to the simplifier.** They are
validated, recorded and displayed, but simplification does not condition on
them (e.g. `r > 2M`).

**Natário is validated on zero expansion and WEC violation**, not against the
paper's component-level tensor tables (those are in an orthonormal frame; the
conversion layer is not built).

**No authentication; cancel is cooperative; the UI has one visualization.**
Bind to localhost. A cancel marks the row and a task already executing
finishes its phase. There are no 3-D fields, vector fields or geodesic views.

**Distributed execution has real gaps too** — native runtime adapter only
(container adapters are F-5), the GPU path is defined but never exercised on
hardware, artifact staging is a coordinator directory rather than object
storage, and mTLS is terminated at a reverse proxy rather than in-process.
See `docs/limitations.md` items 21–27 and `docs/admin-guide.md`.

---

## 9. Where to go next

**Formats you will write**
* `docs/metric-definition-spec.md` — the metric YAML format
* `docs/matter-configuration-spec.md` — the matter genome format
* `schemas/` — the JSON Schemas both are validated against

**Interfaces**
* `docs/api.md` — the full REST surface, plus the SAGE MCP tool table
* `http://localhost:8000/docs` — live OpenAPI/Swagger on a running instance
* `docs/sage-protocol.md` — the MCP client contract

**Design and scope**
* `ARCHITECTURE.md` — the whole platform
* `docs/matter-forge-design.md` — genome/phenotype, Casimir scope, the solver
  funnel, and §9 on why search is gated
* `docs/worker-fabric-design.md`, `docs/fabric-protocol.md` — distributed
  execution
* `docs/sage-design.md` — the research loop, evidence rules, claim ladder

**Trust**
* `docs/validation-report.md` — every reproduced result with its tolerance,
  and the command that regenerates it
* `docs/limitations.md` — the complete, candid list; §8 above is a summary
* `docs/threat-model.md` — why metric files are treated as hostile input
* `docs/backlog.md` — what is planned, and the open scientific questions

**Operating an instance**
* `docs/admin-guide.md` — running the service, enrolling workers, configuring
  a model provider
* `docs/fabric-runbook.md`, `docs/sage-runbook.md` — fleet and SAGE operations
