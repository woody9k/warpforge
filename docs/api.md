# API — v1

Interactive OpenAPI documentation is auto-generated at
`http://localhost:8000/docs` (Swagger) and `/redoc` when the stack is
running; the JSON schema is at `/openapi.json`. Summary:

| method | path | purpose |
|---|---|---|
| GET | `/api/v1/metrics` | trusted metric library with parameter schemas and validation-suite availability |
| GET | `/api/v1/metrics/{name}` | full definition + parsed components |
| POST | `/api/v1/metrics/validate` | dry-run schema + restricted-parser validation of an uploaded definition (no persistence in v0.1) |
| POST | `/api/v1/experiments` | submit; returns 202 with id and spec hash; executes via worker queue |
| GET | `/api/v1/experiments` | recent experiments |
| GET | `/api/v1/experiments/{id}` | full spec + status + error |
| POST | `/api/v1/experiments/{id}/cancel` | cooperative cancel |
| POST | `/api/v1/experiments/{id}/rerun` | resubmit same spec; response says whether spec hashes match |
| GET | `/api/v1/experiments/{id}/results` | computation results with quality labels and checksums |
| GET | `/api/v1/experiments/{id}/validations` | known-answer validation records |
| GET | `/api/v1/experiments/{id}/visualizations` | heatmap-ready energy-density field + energy-condition report + warnings |
| GET | `/api/v1/experiments/{id}/export` | zip of the reproducible bundle |
| GET | `/api/v1/workers` | registered workers and advertised capabilities |
| GET | `/api/v1/health` | dependency checks; reports eager mode honestly |

Conventions: JSON only; long-running work is always asynchronous (202 +
poll); every response that carries numbers is traceable to a bundle;
`x-trace-id` response header on every request.

## Matter Forge endpoints (v0.2)

| method | path | purpose |
|---|---|---|
| GET | `/api/v1/matter/materials` | versioned, sourced material database |
| GET | `/api/v1/matter/instruments` | instrument models (all scheduled; honest about it) |
| GET | `/api/v1/matter/casimir/models` | registered vacuum models and availability |
| POST | `/api/v1/matter/casimir/analyze` | direct ideal-plate calculation with energy account |
| POST | `/api/v1/matter/configurations` | store a genome (draft/quarantined) |
| GET | `/api/v1/matter/configurations[/{id}]` | list / fetch |
| POST | `/api/v1/matter/configurations/{id}/validate` | Gate-0 static validation |
| POST | `/api/v1/matter/configurations/{id}/compile` | genome → phenotype (deterministic hash) |
| POST | `/api/v1/matter/configurations/{id}/simulate` | funnel Gates 0–2 inline; Gate 3+ rejected explicitly |
| GET | `/api/v1/matter/configurations/{id}/stress-energy` | component-level contributions + energy account |
| POST | `/api/v1/matter/configurations/{id}/mutate` | versioned operator, seeded, lineage-recorded |
| POST | `/api/v1/matter/configurations/{id}/branch` | clone as a new lineage node |
| GET | `/api/v1/matter/configurations/{id}/lineage` | ancestors, children, mutation history |
| GET | `/api/v1/matter/configurations/{id}/compare-parent` | effect/account deltas vs parent |
| POST | `/api/v1/matter/campaigns` | schema-validates, then 501: execution gated (B-2/B-5/B-7/B-13/B-18) |
| GET | `/api/v1/matter/campaigns` | empty list + gating status |
