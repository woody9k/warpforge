# Matter analysis d79235ef1bfa49099c54be2e2bb7d8e9

* Configuration: **rotating_shell_demo** v0.1.0 (genome `577b2b84fc52`, phenotype `2d13f79eff4a`)
* Generation 0 (root)
* Status: **completed**, highest gate completed: 2

## Gates

| gate | name | status | checks passed |
|---|---|---|---|
| 0 | schema_and_topology | passed | 1/1 |
| 1 | engineering_sanity | passed | 2/2 |
| 2 | fast_physical_approximations | flagged | 0/0 |

## Predicted effects

| region | effect | value | units | confidence | model |
|---|---|---|---|---|---|
| center | newtonian_g_m_s2 | 0.000000e+00 | m/s^2 | C2 | newtonian_analytic@0.1.0 |
| axial_3m | newtonian_g_m_s2 | 1.461431e-08 | m/s^2 | C2 | newtonian_analytic@0.1.0 |
| center | frame_dragging_rate_rad_s | 9.756366e-23 | rad/s | C2 | lense_thirring_shell_interior@0.1.0 |
| axial_3m | frame_dragging_rate_rad_s | 3.542163e-24 | rad/s | C2 | lense_thirring_dipole@0.1.0 |

## Energy account

* local min energy density: None J/m³
* integrated vacuum energy: 0.000000e+00 J
* apparatus rest energy: 1.771154e+20 J
* support energy: 1.609823e+06 J
* **total system energy: 1.771154e+20 J**

> A locally negative renormalized vacuum-energy density does not imply that the complete apparatus has negative total mass-energy.

## Warnings

* center/frame_dragging_rate_rad_s: thin-shell interior formula 4GMω/(3c²R); uniform inside the shell
* axial_3m/frame_dragging_rate_rad_s: exterior Lense–Thirring dipole from net J; valid far from the source distribution
