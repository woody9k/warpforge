# Matter analysis acfae6a6b19440fdb08e041049d47859

* Configuration: **casimir_stack_demo** v0.1.0 (genome `3f12555c4512`, phenotype `9b4ca6e2d8e5`)
* Generation 1, parents: 1440fd690ca8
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

* local min energy density: -69.34004119721352 J/m³
* integrated vacuum energy: -3.467002e-10 J
* apparatus rest energy: 3.472790e+13 J
* support energy: 0.000000e+00 J
* **total system energy: 3.472790e+13 J**

> A locally negative renormalized vacuum-energy density does not imply that the complete apparatus has negative total mass-energy.

## Mutation history

* `alter_separation@0.1.0` seed 42: {'separation_m': 1e-07} → {'separation_m': 5e-08}

## Warnings

* stack: finite-conductivity corrections of order 5–15% are expected at this separation for real metals; the correction model is unavailable (extension interface 'finite_conductivity')
