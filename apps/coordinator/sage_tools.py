"""SAGE typed tool layer — the only way an agent role touches the platform.

``call_tool`` is the single dispatch choke point: every call — allowed or
denied — is policy-checked by ``sage_policy.authorize`` and recorded as an
append-only audit row (spec §6).  Implementations are thin adapters over the
same stores and services the human-facing API uses; there is no capability
here that the registry in ``forge_sage.tools`` does not declare, and the
dispatch table below refuses names outside that registry by construction.

Read tools return JSON-safe dicts of *references and validated records* — the
model sees record IDs and validated content, never filesystem paths it can
roam or secrets.  Write tools: ``create_hypothesis`` (planner) plus the
designer's submission set — ``mutate_matter_configuration`` /
``submit_matter_analysis`` (matter path) and ``submit_geometry_experiment``
(geometry path), all L1+ with allowlists that fail closed.  Write tools accept
caller-reserved ids so the runtime's ledger can be written *before* the side
effect and crashed submissions complete idempotently.
"""

from __future__ import annotations

import json
import re

from pydantic import ValidationError

from apps.coordinator import store
from apps.coordinator.runner import experiments_dir
from apps.coordinator.sage_policy import PolicyDenied, authorize
from forge_matter import materials as matter_materials
from forge_matter.mutations import OPERATORS as MUTATION_OPERATORS
from forge_metrics import builtin_metrics, load_metric_file
from forge_sage import Hypothesis, ResearchProgram, Role
from forge_sage.policies import metric_allowed
from forge_sage.schemas import PlannerOutput


class ToolExecutionError(RuntimeError):
    """A permitted tool failed while executing (bad reference, missing data)."""


#: Entity ids are uuid4 hex (see forge_domain.new_id); accept only that shape.
#: This is the first line of defense against path traversal via id arguments —
#: the same bug class the fabric artifact endpoints hit (CLAUDE.md §7).
_SAFE_ID = re.compile(r"^[a-f0-9]{32}$")


def _safe_id(value: object) -> str:
    """Return ``value`` as a validated entity id or fail loud."""

    text = str(value)
    if not _SAFE_ID.fullmatch(text):
        raise ToolExecutionError(f"invalid id {text!r}")
    return text


# ------------------------------------------------------------------ read impls

def _list_metrics(program, args):
    out = []
    for name, path in builtin_metrics().items():
        pm = load_metric_file(path)
        d = pm.definition
        out.append({"name": d.name, "version": d.version, "hash": d.hash,
                    "description": d.description,
                    "parameters": sorted(d.parameters),
                    "allowed": d.hash in program.policy.allowed_metric_hashes})
    return {"metrics": out}


def _get_metric(program, args):
    path = builtin_metrics().get(args["name"])
    if path is None:
        raise ToolExecutionError(f"unknown metric {args['name']!r}")
    return load_metric_file(path).definition.model_dump(mode="json")


def _list_matter_models(program, args):
    """The predicted-effect model families actually implemented in v0.2."""
    return {"models": [
        {"id": "casimir_parallel_plate", "kind": "predicted_effect_model",
         "confidence_ceiling": "C3"},
        {"id": "classical_gravity", "kind": "predicted_effect_model",
         "confidence_ceiling": "C3"},
    ], "materials_db_version": matter_materials.database_version(),
       "mutation_operators": sorted(MUTATION_OPERATORS)}


def _get_matter_configuration(program, args):
    cfg = store.load_matter_configuration(args["configuration_id"])
    if cfg is None:
        raise ToolExecutionError(
            f"unknown matter configuration {args['configuration_id']!r}")
    return cfg


def _get_material(program, args):
    mid = args["material_id"]
    db = matter_materials.list_materials()
    if mid not in db:
        raise ToolExecutionError(f"unknown material {mid!r}")
    return {"id": mid, "properties": db[mid],
            "database_version": matter_materials.database_version()}


def _list_instruments(program, args):
    """v0.2 has predicted-effect models, not dedicated instrument models."""
    return {"instruments": [], "note": (
        "dedicated instrument-response models are backlog B-19; use "
        "list_matter_models for the implemented predicted-effect models")}


def _list_worker_capabilities(program, args):
    return {"capabilities_by_host": store.all_capabilities()}


def _get_worker_fleet_summary(program, args):
    hosts = store.list_worker_hosts()
    by_state: dict[str, int] = {}
    for h in hosts:
        by_state[h.get("state", "unknown")] = by_state.get(h.get("state", "unknown"), 0) + 1
    return {"host_count": len(hosts), "hosts_by_state": by_state}


def _get_experiment(program, args):
    exp = store.load_experiment(args["experiment_id"])
    if exp is None:
        raise ToolExecutionError(f"unknown experiment {args['experiment_id']!r}")
    return exp.model_dump(mode="json")


def _get_experiment_results(program, args):
    return {"experiment_id": args["experiment_id"],
            "results": store.experiment_results(args["experiment_id"])}


def _get_experiment_validations(program, args):
    return {"experiment_id": args["experiment_id"],
            "validations": store.experiment_validations(args["experiment_id"])}


def bundle_manifest(experiment_id: object) -> dict:
    """Read one experiment's bundle manifest, safely.

    Public because the MCP resource surface reads the same manifest through
    the same containment checks — one implementation, no second path.
    """

    # Defense in depth: id-shape validation *and* containment after resolving,
    # so neither a crafted id nor a symlinked bundle dir can escape the store.
    exp_id = _safe_id(experiment_id)
    root = experiments_dir().resolve()
    manifest_path = (root / exp_id / "manifest.json").resolve()
    if not manifest_path.is_relative_to(root):
        raise ToolExecutionError(f"invalid id {exp_id!r}")
    if not manifest_path.is_file():
        raise ToolExecutionError(f"no bundle manifest for experiment {exp_id!r}")
    return json.loads(manifest_path.read_text())


def _get_bundle_manifest(program, args):
    return bundle_manifest(args["experiment_id"])


def _compare_experiments(program, args):
    a, b = args["experiment_a"], args["experiment_b"]
    rows: dict[str, dict] = {}
    for label, exp_id in (("a", a), ("b", b)):
        for v in store.experiment_validations(exp_id):
            entry = rows.setdefault(v["validation_type"], {})
            entry[label] = {"status": v["status"], "residual": v.get("residual")}
    return {"experiment_a": a, "experiment_b": b, "validations": rows}


def _list_prior_hypotheses(program, args):
    return {"hypotheses": store.hypotheses_for_program(program.id)}


def _search_research_memory(program, args):
    return {"matches": store.search_sage_memory(
        program.id, str(args["query"]), limit=int(args.get("limit", 20)))}


def _get_budget(program, args):
    return program.budget.model_dump(mode="json")


def _get_policy(program, args):
    return {"autonomy": program.policy.model_dump(mode="json"),
            "model_policy": program.model_policy.model_dump(mode="json")}


# ----------------------------------------------------------------- write impls

def _create_hypothesis(program, args):
    """Materialize a schema-valid PlannerOutput as a persisted Hypothesis.

    ``hypothesis_id``, when given, is an id the caller reserved in the
    idempotency ledger *before* invoking the model — creating under the
    reserved id is what makes crash recovery and duplicate submission
    converge on exactly one hypothesis.
    """
    try:
        output = PlannerOutput.model_validate(args["planner_output"])
    except ValidationError as exc:
        # A schema failure is a tool error, not an unhandled crash: it must
        # fail loud *and* leave an audit row like every other tool outcome.
        raise ToolExecutionError(f"planner_output failed schema validation: {exc}") from exc
    id_kwargs = (
        {"id": _safe_id(args["hypothesis_id"])} if args.get("hypothesis_id") else {}
    )
    hyp = Hypothesis(
        **id_kwargs,
        program_id=program.id,
        statement=output.statement,
        rationale=output.rationale,
        predictions=[f"{p.observable}: {p.direction}" for p in output.predictions],
        falsification_conditions=[p.falsification_condition
                                  for p in output.predictions],
        observables=output.observables,
        required_validations=output.required_validations,
        assumptions=output.assumptions,
        confidence=output.confidence,
        creator_model_run_id=args.get("model_run_id"),
    )
    store.save_hypothesis(hyp)
    return {"hypothesis_id": hyp.id}


def _mutate_matter_configuration(program, args):
    """Apply an allowlisted mutation operator to an allowlisted configuration.

    Both allowlists fail closed: an operator or parent configuration not
    explicitly granted by the program's policy is refused regardless of what
    the model asked for.
    """
    from forge_matter import MatterConfiguration
    from forge_matter.mutations import MutationError, mutate

    parent_id = _safe_id(args["configuration_id"])
    operator = str(args["operator"])
    if parent_id not in program.policy.allowed_matter_versions:
        raise ToolExecutionError(
            f"configuration {parent_id!r} is not allowlisted for this program")
    if operator not in program.policy.allowed_mutation_operators:
        raise ToolExecutionError(
            f"mutation operator {operator!r} is not allowlisted for this program")
    parent_payload = store.load_matter_configuration(parent_id)
    if parent_payload is None:
        raise ToolExecutionError(f"unknown configuration {parent_id!r}")
    parent = MatterConfiguration.model_validate(parent_payload)
    params = {"target": args.get("target"), **args.get("parameters", {})}
    try:
        child = mutate(parent, operator, params, seed=int(args["seed"]),
                       reason=str(args.get("reason", "sage plan mutation")))
    except MutationError as exc:
        raise ToolExecutionError(str(exc)) from exc
    if args.get("child_id"):
        child.id = _safe_id(args["child_id"])  # caller-reserved (ledger-first)
    store.save_matter_configuration(child)
    return {"configuration_id": child.id, "genome_hash": child.genome_hash,
            "generation": child.generation}


def _submit_matter_analysis(program, args):
    """Run one matter analysis through the existing funnel + bundle path.

    Only allowlisted configurations — or direct children created by this
    program's own allowlisted mutations — may be analyzed.  The analysis goes
    through the exact same ``analyze_and_bundle`` path the human-facing flow
    uses: SAGE cannot bypass Warp Forge validation.
    """
    from apps.coordinator.matter_runner import analyze_and_bundle
    from forge_matter import MatterConfiguration

    config_id = _safe_id(args["configuration_id"])
    payload = store.load_matter_configuration(config_id)
    if payload is None:
        raise ToolExecutionError(f"unknown configuration {config_id!r}")
    config = MatterConfiguration.model_validate(payload)
    allowed = program.policy.allowed_matter_versions
    if config_id not in allowed and not (set(config.parent_ids) & set(allowed)):
        raise ToolExecutionError(
            f"configuration {config_id!r} is neither allowlisted nor a direct "
            f"child of an allowlisted configuration")
    reserved = _safe_id(args["analysis_id"]) if args.get("analysis_id") else None
    analysis, bundle = analyze_and_bundle(
        config, max_gate=int(args.get("max_gate", 2)),
        seed=int(args.get("seed", 0)), analysis_id=reserved)
    store.save_matter_analysis(analysis)
    return {"analysis_id": analysis.id, "status": analysis.status,
            "highest_gate_completed": analysis.highest_gate_completed,
            "bundle": bundle.name}


def _submit_geometry_experiment(program, args):
    """Run one geometry experiment through the existing Metric Forge pipeline.

    Same allowlist discipline as the matter path, one level stricter because
    metrics are the trusted library: the metric's *content hash* must be on
    ``policy.allowed_metric_hashes``, which fails closed — an empty allowlist
    permits nothing (``forge_sage.policies.metric_allowed``).  Execution goes
    through ``runner.execute_experiment``, the identical path
    ``POST /api/v1/experiments`` uses, so SAGE cannot bypass a single
    validation: it submits, and Warp Forge decides whether the result is valid
    (re-verified in ``sage_evidence.verify_geometry_experiment``).
    """

    from apps.coordinator.runner import execute_experiment
    from forge_domain.entities import (
        EnergyConditionConfig, Experiment, ExperimentStatus, GridSpec,
        SolverBackend,
    )

    # Addressable by content hash (what the allowlist is written in, and what
    # the MCP binding sends) or by name; one of the two is required.
    wanted_hash = str(args.get("metric_hash") or "").strip()
    wanted_name = str(args.get("metric_name") or "").strip()
    if not wanted_hash and not wanted_name:
        raise ToolExecutionError(
            "submit_geometry_experiment requires metric_hash or metric_name")
    definition = name = None
    for key, path in builtin_metrics().items():
        candidate = load_metric_file(path).definition
        if (candidate.hash == wanted_hash if wanted_hash else key == wanted_name):
            # The *library key* (directory name) is what the runner resolves
            # the definition file by; never the definition's self-declared name.
            definition, name = candidate, key
            break
    if definition is None:
        raise ToolExecutionError(
            f"unknown metric {(wanted_hash or wanted_name)!r}")
    if not metric_allowed(program.policy, definition.hash):
        # Fail closed: an empty allowlist permits nothing.
        raise ToolExecutionError(
            f"metric {name!r} (hash {definition.hash[:12]}) is not allowlisted "
            f"for this program")

    values = dict(args.get("parameter_values") or args.get("parameters") or {})
    unknown = set(values) - set(definition.parameters)
    if unknown:
        raise ToolExecutionError(
            f"unknown parameters for metric {name!r}: {sorted(unknown)}")
    try:
        values = {k: float(v) for k, v in values.items()}
    except (TypeError, ValueError) as exc:
        raise ToolExecutionError(f"non-numeric parameter value: {exc}") from exc

    try:
        grid = GridSpec.model_validate(args["grid"]) if args.get("grid") else None
        conditions = (EnergyConditionConfig.model_validate(args["energy_conditions"])
                      if args.get("energy_conditions") else None)
        backend = SolverBackend(args.get("solver_backend", SolverBackend.SYMPY))
    except (ValidationError, ValueError) as exc:
        raise ToolExecutionError(f"invalid experiment specification: {exc}") from exc

    reserved = _safe_id(args["experiment_id"]) if args.get("experiment_id") else None
    experiment = Experiment(
        **({"id": reserved} if reserved else {}),
        metric_name=name,
        metric_version=definition.version,
        metric_hash=definition.hash,
        parameter_values=values,
        grid=grid,
        energy_conditions=conditions,
        solver_backend=backend,
        random_seed=int(args.get("seed", 0)),
        status=ExperimentStatus.QUEUED,
    )
    # Reserve-first is the caller's job (the id above); persisting the queued
    # spec before execution keeps the record even if the pipeline dies.
    store.save_experiment(experiment)
    try:
        run, _ = execute_experiment(experiment)
    except Exception as exc:  # prepare-stage failure re-raises out of the runner
        store.save_experiment(experiment)
        raise ToolExecutionError(
            f"geometry experiment {experiment.id} failed to start: {exc}") from exc
    store.save_experiment(experiment)
    store.save_results(run.computation_results, run.validation_results)

    # Warp Forge decides validity, not the submitter: the manifest is re-read
    # from disk and every artifact checksum re-derived before this tool reports
    # anything about the run.  The numbers below come from that re-verification.
    from apps.coordinator import sage_evidence
    try:
        verified = sage_evidence.verify_geometry_bundle(experiment.id)
    except sage_evidence.EvidenceError as exc:
        # A bundle that does not re-verify is not a result — fail loud, and
        # leave the audit row that every other tool outcome leaves.
        raise ToolExecutionError(
            f"geometry bundle for {experiment.id} failed re-verification: "
            f"{exc}") from exc
    return {
        "experiment_id": experiment.id,
        "status": experiment.status.value,
        "spec_hash": experiment.spec_hash(),
        "error": experiment.error,
        "validation_summary": verified["validation_summary"],
        "warnings": verified["warnings"],
        "bundle": experiment.id,
    }


_IMPLS = {
    "list_metrics": _list_metrics,
    "get_metric": _get_metric,
    "list_matter_models": _list_matter_models,
    "get_matter_configuration": _get_matter_configuration,
    "get_material": _get_material,
    "list_instruments": _list_instruments,
    "list_worker_capabilities": _list_worker_capabilities,
    "get_worker_fleet_summary": _get_worker_fleet_summary,
    "get_experiment": _get_experiment,
    "get_experiment_results": _get_experiment_results,
    "get_experiment_validations": _get_experiment_validations,
    "get_bundle_manifest": _get_bundle_manifest,
    "compare_experiments": _compare_experiments,
    "list_prior_hypotheses": _list_prior_hypotheses,
    "search_research_memory": _search_research_memory,
    "get_budget": _get_budget,
    "get_policy": _get_policy,
    "create_hypothesis": _create_hypothesis,
    "mutate_matter_configuration": _mutate_matter_configuration,
    "submit_matter_analysis": _submit_matter_analysis,
    "submit_geometry_experiment": _submit_geometry_experiment,
}


def call_tool(program: ResearchProgram, role: Role, tool_name: str,
              args: dict | None = None, *, model_run_id: str | None = None,
              idempotency_key: str | None = None) -> dict:
    """Authorize, audit, and execute one tool call.

    Denied calls are recorded and raise :class:`PolicyDenied`; a tool the
    policy allows but this phase has not implemented fails loud rather than
    pretending.  Every path leaves an audit row.
    """

    args = args or {}
    decision = authorize(program, role, tool_name)
    audit_payload = {
        "policy": decision.to_payload(),
        "args_keys": sorted(args),
        "idempotency_key": idempotency_key,
    }

    if not decision.allowed or decision.requires_approval:
        # Distinct audit outcomes: a hard denial is not the same thing as an
        # action parked for human approval (S-3 consumes this distinction).
        audit_payload["outcome"] = (
            "awaiting_approval" if decision.allowed and decision.requires_approval
            else "denied")
        store.save_tool_call(
            program_id=program.id, role=role.value, tool_name=tool_name,
            allowed=False, model_run_id=model_run_id, payload=audit_payload)
        raise PolicyDenied(decision)

    impl = _IMPLS.get(tool_name)
    if impl is None:
        # In the registry but not yet wired (later phase) — honest failure.
        audit_payload["outcome"] = "unavailable"
        audit_payload["error"] = "tool not implemented in this phase"
        store.save_tool_call(
            program_id=program.id, role=role.value, tool_name=tool_name,
            allowed=False, model_run_id=model_run_id, payload=audit_payload)
        raise ToolExecutionError(
            f"tool {tool_name!r} is not available in this phase (backlog S-3/S-4)")

    try:
        result = impl(program, args)
    except ToolExecutionError as exc:
        audit_payload["outcome"] = "error"
        audit_payload["error"] = str(exc)
        store.save_tool_call(
            program_id=program.id, role=role.value, tool_name=tool_name,
            allowed=True, model_run_id=model_run_id, payload=audit_payload)
        raise

    audit_payload["outcome"] = "ok"
    audit_payload["output_keys"] = sorted(result) if isinstance(result, dict) else []
    store.save_tool_call(
        program_id=program.id, role=role.value, tool_name=tool_name,
        allowed=True, model_run_id=model_run_id, payload=audit_payload)
    return result
