# Backlog — v0.2 and beyond

Ordered within each tier. IDs are stable for cross-referencing.

## Tier 1 — trust and depth (next)

* **B-1 Numeric Kretschmann + curvature maps** for warp metrics (lambdify the
  unsimplified contraction; validates limitation #4) and invariant-based
  singularity classification near flagged regions.
* **B-2 Independent verification backend**: second symbolic path (e.g.
  xAct/Cadabra worker, or SymPy with an independently written pipeline) and
  cross-backend comparison records → `independently_verified` flag becomes
  meaningful.
* **B-3 Automated cross-deployment reproducibility check**: rerun a bundle
  inside CI's Docker stack and diff artifact checksums automatically.
* **B-4 Assumption-aware simplification** (sympy `assuming` plumbing).
* **B-5 Geodesic tracing + tidal tensor** (scipy `solve_ivp` on symbolic
  Christoffels; Fermi-normal tidal estimates for 1g-comfort scoring).
* **B-6 Natário component-table validation** via an orthonormal-frame
  conversion layer.

## Tier 2 — platform

* **B-7 Uploaded-metric quarantine workflow**: schema validation → symbolic
  sanity → numerical evaluation → convergence → independent rerun → human
  review gate → trusted library commit (the six-step promotion path from the
  spec, §15).
* **B-8 Parameter sweeps as first-class campaigns**: sweep spec → fan-out to
  N experiments → comparative dashboard (scoring components per point).
* **B-9 JAX numerical backend** with GPU workers (capability negotiation is
  already modeled); resolution studies on 3-D grids.
* **B-10 React/TypeScript UI** with Plotly: 3-D scalar fields, vector
  fields, geodesic paths, bubble-wall profiles, side-by-side experiment
  comparison.
* **B-11 MinIO/S3 object storage** for bundles; retention policy.
* **B-12 Observability**: Prometheus metrics (job duration, queue depth,
  cache hit rate, reproducibility rate), structured JSON logs with trace IDs
  end-to-end (partially present), Grafana dashboard in compose.
* **B-13 Worker capability enforcement** in the coordinator (reject jobs
  exceeding declared limits; limitation #15).

## Tier 3 — distributed and search

* **B-14 Signed job manifests + quorum validation**: duplicate assignment to
  independent workers, artifact-checksum comparison, malicious-worker
  detection and reputation. (Bundle format already designed for this.)
* **B-15 Search framework extension points**: random/grid → Bayesian
  (ask-tell interface), CMA-ES, novelty search; candidate generation strictly
  separated from validation (B-7 gate applies to every generated candidate).
* **B-16 Scoring v1**: implement usefulness (transport efficiency proxy),
  total/negative energy integrals (proper-volume integration), curvature and
  tidal penalties from B-1/B-5; keep per-component storage and version
  bumps.
* **B-17 Subluminal positive-energy candidate family** (e.g. a
  Bobrick–Martire-class shell) with its own known-answer suite — the spec's
  deferred fifth family, blocked on B-5/B-16 for honest evaluation.

## Unresolved decisions (need human/scientific input)

* **U-1** Sign-convention configurability: support (+,−,−,−) and
  East-coast/West-coast Riemann conventions, or keep MTW fixed and convert at
  import?
* **U-2** How should `no_violation_detected` be strengthened — interval
  arithmetic? SOS certificates on rational metric families? Denser adaptive
  sampling?
* **U-3** Natário far-field: the comoving form is non-flat at infinity by
  construction (boosted frame). Should asymptotic-flatness checks operate in
  the rest frame (frame transformation layer) or accept declared exemptions
  per metric?
* **U-4** Energy integrals: coordinate volume vs proper volume vs ADM/Bondi
  masses for the total-energy penalty — which is the scientifically
  defensible default for scoring?
* **U-5** Bundle retention and dedup: content-addressed store keyed by spec
  hash (reruns become pointers), or keep every run's bytes?
