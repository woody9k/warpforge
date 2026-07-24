# Matter configuration format (v1)

Matter Forge configurations ("genomes") are YAML (or JSON) documents
validated against
[`schemas/matter-configuration.schema.json`](../schemas/matter-configuration.schema.json)
and expanded deterministically into phenotypes by the pinned compiler.
**No Python is ever executed from a configuration file** — the only
expression field (graded density profiles) goes through the same restricted
parser as metric definitions.

Companion documents: [matter-forge-design.md](matter-forge-design.md)
(architecture, genome-vs-phenotype contract, solver funnel);
[metric-definition-spec.md](metric-definition-spec.md) (the metric-side
format this mirrors).

## Example

```yaml
name: counter_rotating_demo        # ^[a-z][a-z0-9_-]{1,63}$
version: 0.1.0                     # semver
description: >
  Free text shown in the configuration list.
coordinate_system:
  type: cartesian                  # cartesian only in v0.2.0
  units: SI                        # SI only; geometrized conversion factors
                                   # are recorded on every contribution

components:                        # ≤ 64
  - id: outer_ring                 # ^[a-z][a-z0-9_]{0,63}$, unique across
                                   # components, boundaries, and regions
    shape:
      type: torus                  # sphere | spherical_shell | torus | box | cylinder
      major_radius_m: 1.2
      minor_radius_m: 0.20
    material:
      model: homogeneous           # homogeneous | graded
      material_id: tungsten        # from the material database (GET /matter/materials)
    motion:
      type: rotation               # none | rotation
      axis: [0, 0, 1]              # z axis only in v0.2.0 ([0,0,1] or [0,0,-1])
      angular_velocity_rad_s: 100
    mechanical_state:
      pressure_model: calculated
      stress_limit_model: material_database
      safety_factor: 2.0           # default 2.0
    position: [0, 0, 0]            # optional, default origin

  - id: inner_ring
    shape:
      type: torus
      major_radius_m: 0.70
      minor_radius_m: 0.12
    material:
      model: graded
      base_material_id: steel_304
      density_profile: "rho0 * (1 + gradient * (r_normalized - 0.75))"
      profile_parameters:          # ≤ 8 numeric parameters
        gradient: 0.5
    motion:
      type: rotation
      axis: [0, 0, 1]
      angular_velocity_rad_s: -100

quantum_boundaries:                # ≤ 16
  - id: casimir_stack
    type: parallel_plate_array     # the only supported type in v0.2.0
    plate_count: 128               # 2 … 100 000; an array of N plates has N−1 gaps
    plate_area_m2: 0.001
    separation_m: 1.0e-7
    plate_thickness_m: 1.0e-4      # default 1e-4; used for plate mass/rest energy
    material_model: ideal_conductor
    plate_material_id: gold        # database material for plate mass
    temperature_k: 4.0             # recorded; computation is T=0 with a warning
    placement:
      topology: single_stack       # single_stack | radial_array
      center: [0, 0.5, 0]

observation_regions:               # ≤ 32; where effects are evaluated
  - id: center
    type: sphere                   # point | sphere
    center: [0, 0, 0]
    radius_m: 0.1
  - id: axial_sensor
    type: point
    position: [0, 0, 1.5]

constraints:                       # hard limits checked at Gate 1;
  maximum_total_mass_kg: 25000     # never part of scoring, never mutable
                                   # (the two tori below total ~19 900 kg;
                                   # a 5 000 kg limit would reject at Gate 1)
  maximum_stored_energy_j: 1.0e+10 # NOTE: YAML 1.1 requires the signed
                                   # exponent — "1.0e10" parses as a STRING
                                   # and is rejected by schema validation
  maximum_component_speed_fraction_c: 0.001
  minimum_material_safety_factor: 2.0
  require_buildable_materials: true

# electromagnetic_systems: []      # schema-reserved (solenoid, toroidal_coil,
                                   # parallel_plates_charged); the v0.2.0
                                   # compiler REJECTS any EM system with an
                                   # explicit 'unsupported' error (backlog B-20)

# research_mode_negative_density: false
                                   # explicit opt-in required before any
                                   # negative rest-mass density would be
                                   # accepted; unsupported in v0.2.0, so
                                   # negative densities are always rejected
```

## Shape reference

| type | required fields | volume / inertia model |
|---|---|---|
| `sphere` | `radius_m` | solid sphere; I = ⅖MR² |
| `spherical_shell` | `outer_radius_m`, `thickness_m` (< outer radius) | thick shell; exact I = ⅖M(r₀⁵−rᵢ⁵)/(r₀³−rᵢ³) |
| `torus` | `major_radius_m`, `minor_radius_m` (< major) | solid torus; I = M(R² + ¾r²) about the symmetry axis |
| `cylinder` | `radius_m`, `length_m` | solid cylinder about its axis; I = ½MR² |
| `box` | `size_m: [sx, sy, sz]` | I = M(sx²+sy²)/12 about z through the center |

All dimensions are bounded to (0, 1000] m by the schema.

## Density profile grammar

`density_profile` accepts only: the symbols `r_normalized` (0 at the
component center, 1 at its outer extent) and `rho0` (the base material's
database density), the declared `profile_parameters` names, numeric
literals, `pi`, operators `+ - * / **`, parentheses, and the allowlisted
functions (`sin cos tan asin acos atan atan2 sinh cosh tanh exp log sqrt
Abs abs sign Min Max Rational`). Token-level validation rejects everything
else — attribute access, subscripts, lambdas, strings, unknown names —
before SymPy parses the text. Limits: 2 000 characters.

Profiles must be strictly positive on [0, 1]; the compiler samples 512
deterministic points and computes a volume-weighted (spherically symmetric)
mean density for mass and inertia — an approximation recorded in every
phenotype's `approximations` list.

## Semantics and validation rules

* **Identity.** The genome hash is sha256 over the canonical JSON of the
  document. The phenotype hash covers the expanded model plus the compiler
  version. Contract: same genome + same compiler version ⇒ byte-identical
  phenotype (tested). Mutations always produce a new genome hash; children
  record `parent_ids`, generation, and the full mutation history.
* **Materials.** `material_id` must exist in the versioned material
  database. If an explicit `density_kg_m3` is also given, it must agree
  with the database value within 5% or the configuration is rejected —
  declared physics may refine, not contradict, sourced data.
* **Motion.** Rotation is rigid and z-axis only in v0.2.0. Rim speed ≥ c is
  rejected at compile time regardless of constraints; rim speed > 0.01c
  produces a rigid-body-validity warning. Hoop stress (thin-ring
  approximation ρω²R²) is checked at Gate 1 against the material's tensile
  strength divided by the component's safety factor.
* **Quantum boundaries.** Only `parallel_plate_array` with
  `ideal_conductor` is computable; the model runs at T = 0 and records a
  warning when `temperature_k` > 0.5 K. Separations below 10 nm are
  classified `speculative`. Every Casimir result embeds the five-part
  energy account (local vacuum / integrated vacuum / apparatus rest /
  support / total) and its fixed negative-energy warning.
* **Constraints** are hard Gate-1 limits: evaluated outside the scoring
  path, not reachable by mutation operators, and a violation rejects the
  analysis at `rejected_gate_1` rather than penalizing a score.
* **File limits.** 1 MB per file; `yaml.safe_load` only; unknown top-level
  or nested fields are rejected by the schema (`additionalProperties:
  false`).

## Lifecycle

`POST /api/v1/matter/configurations` stores the genome in the **draft**
(quarantined) state. `…/validate` runs Gate-0 static validation;
`…/compile` returns the phenotype; `…/simulate` runs the funnel (Gates 0–2
in v0.2.0) and writes a checksummed `matter-<analysis-id>` bundle.
`…/mutate` applies a versioned, seeded operator and stores the child as a
new draft. Nothing is ever promoted automatically — the promotion workflow
is backlog item B-7, and the `promoted` state is reserved until it lands.
