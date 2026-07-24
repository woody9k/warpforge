# Known limitations and unresolved issues — v0.1

Stated plainly, because the platform's value depends on knowing exactly what
it does not yet do.

## Mathematical / scientific

1. **Single symbolic backend.** All exact results come from one SymPy
   pipeline. Sign conventions and identities are cross-checked against
   analytic cases (Rindler, 2-sphere, Schwarzschild, Alcubierre eq. 19), but
   there is no independent second implementation yet; quorum validation is
   designed, not built.
2. **"No violation detected" is not "condition satisfied."** Energy
   conditions are quantified over all observers; we sample. Confirmed
   violations are rigorous (counterexamples); absences are only evidence.
3. **Simplification is heuristic.** Large metrics run unsimplified; a
   `simplify()` failure to reach zero would report a false FAILED for exact
   checks (we mitigate with targeted rewriting — e.g. trig abstraction for
   Natário — but the general problem is undecidable).
4. **Kretschmann for warp metrics is deferred** (marked `unresolved` in
   results) — the unsimplified 4-index contraction is expression-swell
   prohibitive. Numeric Kretschmann on grids is backlog.
5. **Declared `assumptions` are not fed to the simplifier.** They are
   validated, recorded, and displayed, but simplification does not condition
   on them (e.g. `r > 2M`). Doing this soundly needs sympy assumptions
   plumbing.
6. **No geodesic tracing, tidal tensor, horizon finding, or causality
   diagnostics yet** — the diagnostics framework (NaN policy, signature and
   flatness checks, convergence studies) is in place; these specific
   diagnostics are v0.2 items with the scoring components that depend on
   them currently defaulting to 0 (visibly, in the score record).
7. **Natário validation depth.** Zero expansion and WEC violation are
   reproduced; published component-level tensor tables are not (the paper
   works in an orthonormal frame; a frame-conversion layer is needed).
8. **Coordinate artifacts are flagged, not resolved.** The r = 2M grid
   warning correctly refuses to call it a curvature singularity, but v0.1
   has no invariant-based singularity classifier (needs numeric Kretschmann
   near the region, item 4).
9. **The subluminal positive-energy candidate metric** from the spec's
   wishlist did not make v0.1 — no honest configurable family was ready;
   adding one without a validation suite would violate the platform's own
   trust rules.

## Engineering

10. **SQLite for local dev vs PostgreSQL in Docker** — schema is identical
    (same SQLAlchemy metadata) but JSON-query behavior differs; production
    analytics should use the compose stack.
11. **`create_all` runs alongside Alembic.** Dev convenience; the migration
    chain is authoritative for Postgres. Risk: schema drift if someone edits
    models without generating a migration (CI check is backlog).
12. **Cancel is cooperative.** Cancelling marks the DB row; a task already
    executing finishes its phase (Celery time limits still bound it).
13. **No auth.** Bind to localhost only.
14. **UI is minimal by design** — one heatmap visualization; no 3-D fields,
    vector fields, or geodesic views yet.
15. **Worker capability matching is advisory** — workers advertise
    capabilities and honor queue routing, but the coordinator does not yet
    reject jobs exceeding declared limits (enforced only by task limits).
