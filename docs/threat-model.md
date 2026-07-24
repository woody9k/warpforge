# Threat model

Metric Forge accepts mathematical definitions that may be *computationally
hostile* even when they cannot execute code. This document lists the assets,
adversaries, attack surfaces, and mitigations for v0.1 (single-host,
local Docker deployment — no internet-exposed workers).

## Assets

1. Host machine and containers (integrity, availability).
2. Scientific integrity of results (no silent corruption — arguably the most
   valuable asset in a validation platform).
3. The trusted metric library and experiment record (tamper evidence).

## Adversaries

* A malicious or careless metric file author (files may be shared between
  researchers).
* A compromised worker process (future distributed mode; designed-for now).
* A buggy component producing plausible-looking wrong output (treated as an
  adversary on purpose).

## Attack surfaces and mitigations

### 1. Metric definition files (primary surface)

| threat | mitigation |
|---|---|
| code execution via expressions | token-level allowlist before SymPy sees the string: unknown names, `.`, `[`, `=`, lambdas, strings all rejected (`forge_metrics.parser`); `parse_expr` then runs with an empty-globals namespace and allowlisted locals; adversarial payloads are pinned in `tests/unit/test_parser.py` |
| YAML deserialization gadgets | `yaml.safe_load` only |
| resource exhaustion via pathological expressions | 20 kB/expression, 1 MB/file, ≤16 parameters, ≤5 dimensions (JSON Schema `maxLength`/`maxProperties`); recursion errors surfaced as parse failures |
| expensive-to-simplify expressions (CPU bomb) | deterministic op-count budget decides simplification level; Celery `task_time_limit` (default 30 min) and `worker_max_memory_per_child` (4 GB) kill runaways; `acks_late` + prefetch 1 contain blast radius |
| schema-valid but degenerate metrics | pipeline validates symmetry and non-degeneracy and raises; failures are recorded, never coerced |

### 2. API

* All inputs are Pydantic/JSON-Schema validated; unknown metric names and
  parameters are 4xx errors.
* Uploaded definitions hit `/metrics/validate` (dry-run) only — v0.1 has no
  path from upload into the trusted library (human review + git commit is
  the only way in).
* Bundle export reads only from the experiment's own directory; experiment
  ids are server-generated hex, never client paths.

### 3. Workers and queue

* Workers run as a non-root user in containers; task time and memory limits
  as above.
* Workers exchange no pickled objects — JSON task payloads only
  (`task_serializer=json`, `accept_content=[json]`).
* `srepr` expressions are deserialized only from bundles written by this
  deployment's own symbolic worker (checksummed in the manifest). The API
  never accepts raw expressions into that path.
* Worker-reported metadata (capabilities) is displayed but not trusted for
  security decisions.

### 4. Scientific integrity

* Every artifact is sha256-checksummed in the manifest; the integration
  suite verifies checksums match the files.
* Experiments pin the metric content hash and refuse to run on mismatch.
* Validation results store expected vs computed values, residuals,
  tolerances, and evidence strings — enough to audit a pass, not just
  observe it.
* NaN/Inf are never masked; convergence drift marks results unstable.

## Explicitly out of scope for v0.1 (tracked in backlog)

* Untrusted internet workers (signed manifests + quorum verification are
  designed but not implemented).
* API authentication/multi-tenancy (bind to localhost; do not expose).
* Sandboxing SymPy itself beyond resource limits (SymPy is treated as
  trusted code operating on pre-sanitized input).
* Side channels; availability under deliberate DoS.
