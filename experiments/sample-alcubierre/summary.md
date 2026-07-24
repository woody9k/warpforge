# Experiment 01f1ac2bf7094b58b0f5e2e259ac69cf

* Metric: **alcubierre** v1.0.0 (hash `3a039e1556f1`)
* Parameters: `{'velocity': 0.5, 'radius': 1.0, 'wall_steepness': 6.0}`
* Status: **completed**
* Solver: sympy, precision float64, seed 0
* Source commit: `unknown`
* Units: geometrized (G = c = 1)

## Validations

| check | status | residual | tolerance |
|---|---|---|---|
| alcubierre.eulerian_energy_density | passed | 1.0239710764509204e-14 | 1e-08 |
| alcubierre.negative_energy_present | passed | -0.004489401426524424 | 0.0 |

## Artifacts

* `metric.json` sha256 `85d98c9a9afd15fe…`
* `arrays/grid.npz` sha256 `12e9527bf2ce9b01…`
* `arrays/energy_density.npz` sha256 `12f020c08f82d408…`
* `energy_conditions.json` sha256 `54b5eaaecd70b4b0…`
