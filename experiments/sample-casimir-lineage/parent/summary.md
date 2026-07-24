# Matter analysis 238d29caa6954322affa47e10c6abbdc

* Configuration: **casimir_stack_demo** v0.1.0 (genome `eadb50d15596`, phenotype `8c696dd2060a`)
* Generation 0 (root)
* Status: **completed**, highest gate completed: 2

## Gates

| gate | name | status | checks passed |
|---|---|---|---|
| 0 | schema_and_topology | passed | 1/1 |
| 1 | engineering_sanity | passed | 1/1 |
| 2 | fast_physical_approximations | flagged | 1/1 |

## Predicted effects

| region | effect | value | units | confidence | model |
|---|---|---|---|---|---|
| center | newtonian_g_m_s2 | 0.000000e+00 | m/s^2 | C2 | newtonian_analytic@0.1.0 |
| center | frame_dragging_rate_rad_s | 0.000000e+00 | rad/s | C2 | no_rotating_sources@0.1.0 |

## Energy account

* local min energy density: -4.333752574825845 J/m³
* integrated vacuum energy: -4.333753e-11 J
* apparatus rest energy: 3.472790e+13 J
* support energy: 0.000000e+00 J
* **total system energy: 3.472790e+13 J**

> A locally negative renormalized vacuum-energy density does not imply that the complete apparatus has negative total mass-energy.

## Warnings

* stack: finite-conductivity corrections of order 5–15% are expected at this separation for real metals; the correction model is unavailable (extension interface 'finite_conductivity')
