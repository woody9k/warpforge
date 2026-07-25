# Scientific validation report — Metric Forge v0.2

Covers the Geometry Forge metric pipeline (§1–5) and the Matter Forge
configuration subsystem (§6). Regenerate all numbers in this report with:

```bash
pytest tests/validation tests/convergence -v          # metric pipeline
pytest tests/unit/test_casimir.py tests/unit/test_matter_compiler.py \
       tests/unit/test_mutations.py tests/validation/test_matter_classical.py -v
```

Every check below is also executed automatically for the corresponding
metric inside every experiment run, and recorded as `ValidationResult`
records (expected, computed, residual, tolerance, evidence) in the database
and in the experiment bundle's `validations.json`.

## Tolerances

| class | tolerance | where declared |
|---|---|---|
| symbolic identity checks | exact (0) — `sympy.simplify` must reach 0 | `forge_validation.suites.SYM_TOL` |
| numeric spot-checks vs published closed forms | relative 1e-8 | `forge_validation.suites.NUM_RTOL` |
| energy-condition sign tests | absolute 1e-9 | `forge_validation.energy_conditions.TOL_DEFAULT` |
| convergence drift (finest level) | 2 % | `tests/convergence` |

## 1. Minkowski (zero-curvature baseline)

Coordinates (t, x, y, z), signature −+++. All checks **exact symbolic**:

| check | expected | result |
|---|---|---|
| Christoffel symbols | all 64 ≡ 0 | passed |
| Riemann tensor | all 256 ≡ 0 | passed |
| Ricci tensor | ≡ 0 | passed |
| Einstein tensor | ≡ 0 | passed |
| stress-energy tensor | ≡ 0 | passed |

## 2. Schwarzschild (curved-spacetime validation)

Schwarzschild coordinates, exterior region, geometrized units.

| check | expected | result |
|---|---|---|
| Ricci tensor (vacuum) | ≡ 0 exactly | passed |
| Ricci scalar | ≡ 0 exactly | passed |
| Einstein tensor (vacuum) | ≡ 0 exactly | passed |
| Riemann tensor | nonzero | passed (nonzero components present) |
| Kretschmann scalar | ≡ 48 M²/r⁶ (MTW; Henry 2000) | passed — pipeline output simplifies to exactly `48*M**2/r**6`, fixing the expected r⁻⁶ falloff of the curvature invariant |
| asymptotic flatness | g₀₀ → −1, g₁₁ → 1 as r → ∞ | passed (symbolic limits) |
| horizon behavior | grid crossing r = 2M flags non-finite g₁₁ | passed — reported as possible coordinate artifact, **not** claimed as a curvature singularity |

## 3. Alcubierre warp metric (1994)

Original tanh wall function; v = 0.5, R = 1, σ = 6–8 (defaults; the suite
runs at the experiment's parameters).

| check | expected | result |
|---|---|---|
| Eulerian energy density | ρ = −(1/8π) v²(y²+z²)/(4r_s²) (df/dr_s)² — Alcubierre 1994 eq. 19 | **passed**, max relative residual ≈ 1e-13 over 64 seeded pseudo-random points (tolerance 1e-8); computed independently through the full pipeline (metric → Christoffel → Riemann → Einstein → T) |
| negative energy present | min ρ < 0 in bubble wall | passed (e.g. min ρ ≈ −3.3e-3 at v=0.5, σ=8) |
| NEC / WEC / SEC / DEC on grid | known violations | all four report `confirmed_violation` over Eulerian + sampled observers (256 sample points, seeded) |
| ρ at bubble center | ≈ 0 (flat interior) | passed (|ρ| < 1e-6) |
| v → 0 limit | metric reduces to Minkowski exactly | passed (symbolic) |
| resolution study | min ρ stable < 2 % on doubling at σ=4 | passed (48→96→192 points) |
| negative control | σ=40 wall on coarse grid must show drift > 5 % | passed — under-resolution is detectable, so "converged" is a meaningful claim |

## 4. Natário-style zero-expansion warp metric (2002)

Divergence-free axisymmetric shift from a Stokes stream function; smooth
wall f(r) = (1 + tanh σ(r−R))/4 with Natário's boundary values (0 inside,
1/2 outside).

| check | expected | result |
|---|---|---|
| zero expansion | θ = ∇·n ≡ 0 (the paper's headline property) | **passed** — exact symbolic proof, with sin/cos θ abstracted as free algebraic symbols so the polar-axis chart artifact cannot mask or fake the result |
| WEC violation | min ρ < 0 near wall | passed (min ρ ≈ −0.36 at defaults, 48 seeded points through the full pipeline) |

## 5. End-to-end reproducibility

The integration suite (`tests/integration`) verifies on every run:

* identical experiment specs reproduce **byte-identical** symbolic artifacts
  (`expressions.json` compared across rerun);
* every artifact checksum in the manifest matches the file on disk;
* hostile metric definitions (code-injection payloads) are rejected;
* the same experiment executed via Docker Celery workers (PostgreSQL,
  chained symbolic → numerical tasks) reproduces the eq.-19 validation with
  residual ~1e-14 — verified manually on 2026-07-24 during release
  validation; automating cross-deployment comparison is backlog item B-3.

## 6. Matter Forge (v0.2)

Tolerances for this section: literature benchmarks at relative 1e-4
(published values quoted to 4–5 digits); internal consistency identities and
scaling laws at 1e-6 to 1e-12; classical formulas exact to double precision
(the models *are* the analytic formulas — these checks validate the
compiler→phenotype→effect chain, not floating-point arithmetic).

### 6.1 Casimir baseline (ideal parallel plates, T = 0)

| check | expected | result |
|---|---|---|
| force per area at a = 100 nm | −π²ħc/240a⁴ ≈ −13.00 Pa (ideal-metal value, e.g. Lamoreaux 2005) | passed, −13.0013 Pa |
| energy per area at a = 100 nm | −π²ħc/720a³ ≈ −0.4334 µJ/m² | passed |
| separation scaling | F/A ∝ a⁻⁴, u ∝ a⁻⁴, E/A ∝ a⁻³ | passed (ratios exact to 1e-12 on doubling) |
| energy–force consistency | F = −dE/da | passed (central difference, rel. 1e-6) |
| stress tensor | Brown–Maclay diag(−1,1,1,−3), traceless under η contraction | passed |
| attractive sign | F < 0 | passed |
| N-plate array | N−1 independent gaps; interior-plate force cancellation warned | passed |
| energy accounting | total system energy = rest + support + vacuum; positive apparatus context always attached | passed |
| validity model | a < 10 nm ⇒ `speculative` (C1); T > 0 ⇒ computed at T = 0 with explicit warning; unsupported geometries ⇒ `model_unavailable` | passed |

### 6.2 Classical matter (Gate 2)

| check | expected | result |
|---|---|---|
| uniform sphere exterior | g = GM/r² | passed (exact) |
| shell theorem | g ≡ 0 inside a shell; GM/r² outside | passed (interior exactly zero) |
| rotating-shell interior frame dragging | Ω = 4GMω/(3c²R), linear in ω | passed (exact; linearity verified) |
| exterior dipole falloff | Ω = 2GJ/(c²r³) on axis; r⁻³ | passed (ratio 8.000 on r doubling) |
| counter-rotation | equal opposite rings ⇒ J_net = 0 ⇒ Ω = 0 | passed |
| mass conservation | density regrading with preserved volume-weighted mean keeps total mass | passed (rel. 2e-3, numerical profile integration) |
| engineering gates | superluminal rim speed hard-rejected; hoop stress beyond material limit rejects at Gate 1; >0.01c rim speed warns on rigid-body validity | passed (negative-control tests confirm rejections fire) |
| confidence ceiling | no Gate-2 result exceeds C2 | passed |

### 6.3 Reproducibility and lineage

| check | expected | result |
|---|---|---|
| compiler determinism | same genome + compiler version ⇒ byte-identical phenotype, identical hash | passed |
| mutation determinism | same parent + operator + seed ⇒ identical child genome hash | passed |
| vertical-path scaling | halving plate separation ⇒ u ×16.000, E_vac ×8.000 via mutate→simulate→compare | passed (rel. 1e-9; also verified against the Dockerized PostgreSQL stack) |
| lineage integrity | parent untouched by mutation; generation increments; full operator history preserved | passed |
| hostile input | code-injection density profiles rejected by the restricted parser (unit + HTTP paths) | passed |

## 7. Worker Fabric (v0.3)

Regenerate with:

```bash
pytest tests/unit/test_fabric_core.py tests/unit/test_fabric_scheduler.py \
       tests/integration/test_fabric_api.py -v
```

### 7.1 Scientific integrity across the fleet

| check | expected | result |
|---|---|---|
| remote Minkowski execution | identical known-answer validation (5/5 exact zeros) on a remote worker; bundle promoted only after coordinator checksum verification | passed (vertical slice) |
| worker cannot self-validate | agent "completed" without a verifiable bundle → `quarantined_artifacts`, never `completed` | passed |
| capability gating | detected-but-untested, wrong-profile-hash, and validation-expired capabilities are all filtered from scheduling | passed |
| verification anti-affinity | `different_host` excludes prior-attempt hosts as a hard filter; infeasibility reported as `no_eligible_worker`, never silently relaxed | passed |
| local-first, not local-only | coordinator host `validating` (no self-tests) is ineligible; `prefer_local` falls back to an eligible remote worker | passed |
| attempt provenance | agent version, architecture, CPU model, runtime-profile hash, precision, solver versions, and validation summary recorded per attempt | passed |
| append-only attempts | terminal attempt states admit no further transition | passed (state-machine tests) |

### 7.2 Security (subset of §33)

Token single-use/expiry/revocation, certificate identity binding, foreign-CA
rejection, request-signature roundtrip, replayed-nonce rejection, tampered-body
rejection, stale-timestamp rejection, wrong-key rejection, upload-token
scoping/expiry, event rate limiting, forged identity, foreign lease/artifact
access, path traversal, worker self-approval, and event-sequence replay — all
covered and passing (`test_fabric_core.py`, `test_fabric_api.py`).

### 7.3 Scheduler and resource accounting

Capacity subtraction (OS + control-plane + interactive + active-lease
reserves), capability/architecture/resource filtering, placement ranking
(prefer_local/remote, highest_available_memory/vram, specific_tag),
concurrency limits, deterministic tie-break, lease-expiry sweep, and retry
host-exclusion — all covered in `test_fabric_scheduler.py`.

## 8. SAGE (v0.4)

SAGE adds no physics, so its validation is *behavioral*: the acceptance-plan
§16 vertical slice runs end-to-end in CI on the deterministic mock model —
program → planner hypothesis → human review → baseline+mutation plan →
skeptic critique → hash-bound human approval → exactly two Casimir funnel
analyses through the real `analyze_and_bundle` path → per-artifact checksum
re-verification → analyst comparison → skeptic challenge → evidence-linked
level-1 claim → archivist summary → restart/replay with zero duplication
(`test_sage_slice.py`). Security posture is fixture-tested: prompt-injection
inertness, prohibited-tool denial + audit, no self-approval path,
evidence-tampering detection (`test_sage_api.py`, `test_sage_gateway.py`,
`test_sage_evidence.py`). The physics inside the slice is exactly the v0.2
Casimir path validated in §6 — SAGE consumes it; it does not re-derive it.

### 8.1 Level-2 promotion: repeat within tolerance

`test_sage_repeat.py` covers the one rung the platform can climb. A second
execution of the slice's plan — same configurations, same `max_gate`, same
plan-hash-derived seed, through the same `analyze_and_bundle` funnel — is
compared observable-by-observable against the original at the declared
default tolerance (relative 1e-9, absolute 0). On the bundled Casimir path the
repeat is bit-identical: every effect and every energy-account scalar agrees,
and the claim is promoted 1 → 2 with two re-verified `reproduces` evidence
links. The refusals are tested as carefully as the success: a divergent
observable, a repeat bundle whose checksum no longer matches its manifest, and
a tampered *original* bundle each leave the claim at level 1 and `contested`,
with counterevidence, a reproducibility critique, and a `reject` decision
persisted; replaying the step — same key or a different one — creates nothing
new; and level 3 raises `PromotionError` on the missing
`passing_convergence_study` key.

**What this does not establish.** The repeat runs the same code on the same
host in the same container with the same seed, so it evidences determinism,
not reproducibility in the scientific sense — nothing here bears on numerical
convergence or on independence from this implementation. It also exercises
only the analysis path; the mutated child configuration is reused rather than
re-derived. Those gaps are exactly what levels 3 and 4 exist to close, and
they remain closed (see §"Known validation gaps" and limitations S1/S1e).

## Known validation gaps

Honest gaps, tracked in [limitations.md](limitations.md): no independent
second symbolic backend yet (quorum validation is designed, not built); the
Natário full curvature-tensor chain is validated only through the energy
density and expansion checks, not against published component tables;
energy-condition sampling proves violations but can never prove satisfaction.
