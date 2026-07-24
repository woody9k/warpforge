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
