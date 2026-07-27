# Metric definition format (v1)

Metric definitions are YAML (or JSON) files validated against
[`schemas/metric-definition.schema.json`](../schemas/metric-definition.schema.json)
and then parsed by a restricted symbolic parser. **No Python is ever
executed from a metric file.**

## Example

```yaml
name: schwarzschild          # ^[a-z][a-z0-9_-]{1,63}$
version: 1.0.0               # semver
description: >
  Free text shown in the metric library.
coordinate_system: spherical # cartesian|spherical|cylindrical|null|other
dimensions: 4                # 2..5
coordinates: [t, r, theta, phi]
signature: "-+++"            # one +/- per dimension; -+++ means g(n,n)<0 for timelike n
units:
  mode: geometrized          # geometrized (G=c=1) | si
parameters:
  mass:
    symbol: M                # symbol usable in component expressions
    default: 1.0
    minimum: 0.0             # optional bounds, enforced at substitution time
metric:                      # lower-index components g_ij, 0-indexed
  g_00: "-(1 - 2*M/r)"       # symmetric partners (g_10 for g_01) may be omitted;
  g_11: "1/(1 - 2*M/r)"      # if both are present they must agree symbolically
  g_22: "r**2"
  g_33: "r**2 * sin(theta)**2"
  g_01: "0"
  # ... every independent component must be present (explicit zeros required)
assumptions:                 # symbolic constraints, same restricted grammar
  - "M > 0"
  - "r > 2*M"
default_grid:                # optional: sensible default sampling window
  vary:                      # coordinate -> [min, max] suggested bounds
    r: [2.5, 10.0]
    theta: [0.1, 3.04]
  fix:                       # slice values for every remaining coordinate
    t: 0.0
    phi: 0.0
source_citation: "Schwarzschild (1916); MTW eq. 23.29"
author: you
```

## Expression grammar

Component and assumption strings accept only:

* the declared coordinate names and parameter symbols;
* numeric literals; the constant `pi`;
* operators `+ - * / **`, parentheses, commas, and (assumptions only)
  comparisons `< > <= >=`;
* the allowlisted functions:
  `sin cos tan asin acos atan atan2 sinh cosh tanh exp log sqrt Abs abs sign
  Min Max Rational`.

Everything else is rejected at the token level **before** SymPy parses the
string: attribute access (`.`), subscripts, assignments, lambdas, string
literals, f-strings, semicolons, and any unknown name. Limits: 20 000
characters per expression, 1 MB per file, ≤16 parameters, ≤5 dimensions.

## Semantics

* Components are the **lower-index** metric `g_{μν}` in the declared
  coordinate order (index 0 is the first coordinate).
* The matrix must be symmetric and non-degenerate; both are checked.
* Parameter defaults are substituted as exact rationals for symbolic runs.
* The definition's **content hash** (sha256 over the canonical JSON of name,
  version, coordinates, signature, units, parameters, components,
  assumptions) is the identity experiments pin. Changing any of those fields
  changes the hash and invalidates the pin — an experiment submitted against
  an older hash refuses to run.
* `assumptions` are recorded and shown; v0.1 uses them for documentation and
  domain warnings, not to steer simplification (see docs/limitations.md).
* `default_grid` (optional) is the sampling window the experiment builder
  pre-fills — a physically sensible region such as the Schwarzschild exterior,
  instead of a generic symmetric window that straddles the horizon and makes
  energy-condition sampling inconclusive. Every coordinate must appear exactly
  once, in `vary` (with `min < max`) or `fix`; the loader rejects anything
  else. It is sampling **guidance, not physics**: deliberately excluded from
  the content hash, and never a constraint on what grids an experiment may
  request.
