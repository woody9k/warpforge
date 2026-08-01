"""SAGE admin API — the human research director's surface.

Separate router from `apps/api/sage.py` for the same reason `fabric.py` is
separate from `agents.py`: **approval authority must never share a surface
with model-driven identity.**  No SAGE tool reaches these endpoints, the tool
registry contains nothing that can call them, and model output cannot approve
itself by construction (acceptance plan §14).

Deployment note: like the rest of the platform, v0.x has no HTTP auth
(limitations #13 — bind to localhost).  The trust split here is structural;
transport auth arrives with the platform-wide auth story.
"""

from __future__ import annotations

import os

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from apps.coordinator import sage_reconciler, store
from forge_sage import (
    ApprovalRequest,
    DecisionRecord,
    DecisionType,
    Hypothesis,
    IllegalTransition,
    ResearchProgram,
    transition,
)
from forge_domain.entities import utcnow
from forge_sage.states import ApprovalStatus, HypothesisStatus, ProgramStatus

router = APIRouter(prefix="/api/v1/sage-admin", tags=["sage-admin"])


class AdminDecision(BaseModel):
    decision: str  # "approve" | "reject"
    decided_by: str
    notes: str = ""


def _record_admin_action(program_id: str, decision_type: DecisionType,
                         summary: str, body: AdminDecision, action: str) -> None:
    """Every admin action lands in the program's decision trail — the audit
    must show who gated what, and when, not just the resulting state."""
    store.save_decision(DecisionRecord(
        program_id=program_id, decision_type=decision_type, summary=summary,
        selected_action=action, rationale=body.notes,
        policy_checks={"decided_by": body.decided_by, "surface": "sage-admin"}))


def _director(body: AdminDecision):
    """Attribute the version rows an admin action appends to the human who
    decided it — the history should name the director, not the process."""
    return store.acting_as(f"director:{body.decided_by}")


def _guard(fn):
    try:
        return fn()
    except IllegalTransition as exc:
        raise HTTPException(409, str(exc)) from exc


def _load_program(program_id: str) -> ResearchProgram:
    payload = store.load_program(program_id)
    if payload is None:
        raise HTTPException(404, f"unknown research program {program_id!r}")
    return ResearchProgram.model_validate(payload)


# ------------------------------------------------------------ program control

@router.post("/programs/{program_id}/activate")
def activate_program(program_id: str, body: AdminDecision) -> dict:
    """DRAFT → AWAITING_APPROVAL → ACTIVE, recorded to the program owner."""

    program = _load_program(program_id)
    if program.status == ProgramStatus.DRAFT:
        program.status = _guard(lambda: transition(
            program.status, ProgramStatus.AWAITING_APPROVAL))
    program.status = _guard(lambda: transition(program.status, ProgramStatus.ACTIVE))
    program.owner = program.owner or body.decided_by
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.ACTIVATE,
                         "program activated by director", body, "activate")
    return {"id": program.id, "status": program.status.value}


@router.post("/programs/{program_id}/pause")
def pause_program(program_id: str, body: AdminDecision) -> dict:
    """Immediate pause: the scheduler refuses new runs, handlers stop advancing."""

    program = _load_program(program_id)
    program.status = _guard(lambda: transition(program.status, ProgramStatus.PAUSED))
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.PAUSE,
                         "program paused by director", body, "pause")
    return {"id": program.id, "status": program.status.value}


@router.post("/programs/{program_id}/resume")
def resume_program(program_id: str, body: AdminDecision) -> dict:
    program = _load_program(program_id)
    program.status = _guard(lambda: transition(program.status, ProgramStatus.ACTIVE))
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.RESUME,
                         "program resumed by director", body, "resume")
    return {"id": program.id, "status": program.status.value}


@router.post("/programs/{program_id}/stop")
def stop_program(program_id: str, body: AdminDecision) -> dict:
    """Authorized stop → CANCELLED (terminal; resumption requires a new program)."""

    program = _load_program(program_id)
    program.status = _guard(lambda: transition(program.status, ProgramStatus.CANCELLED))
    program.updated_at = utcnow()
    with _director(body):
        store.save_program(program)
    _record_admin_action(program.id, DecisionType.STOP,
                         "program stopped by director", body, "stop")
    return {"id": program.id, "status": program.status.value}


# --------------------------------------------------------- hypothesis review

@router.post("/hypotheses/{hypothesis_id}/review")
def review_hypothesis(hypothesis_id: str, body: AdminDecision) -> dict:
    payload = store.load_hypothesis(hypothesis_id)
    if payload is None:
        raise HTTPException(404, f"unknown hypothesis {hypothesis_id!r}")
    hyp = Hypothesis.model_validate(payload)
    if body.decision == "approve":
        if hyp.status == HypothesisStatus.PROPOSED:
            hyp.status = _guard(lambda: transition(
                hyp.status, HypothesisStatus.UNDER_REVIEW))
        hyp.status = _guard(lambda: transition(hyp.status, HypothesisStatus.APPROVED))
    elif body.decision == "reject":
        hyp.status = _guard(lambda: transition(hyp.status, HypothesisStatus.REJECTED))
    else:
        raise HTTPException(422, f"decision must be approve|reject, got {body.decision!r}")
    with _director(body):
        store.save_hypothesis(hyp)
    _record_admin_action(hyp.program_id, DecisionType.HUMAN_REVIEW,
                         f"hypothesis {body.decision}d by director", body,
                         hyp.id)
    return {"id": hyp.id, "status": hyp.status.value, "reviewed_by": body.decided_by}


# ------------------------------------------------------------------ approvals

@router.get("/approvals")
def list_pending_approvals(program_id: str | None = None) -> list[dict]:
    return store.pending_approvals(program_id)


@router.post("/approvals/{approval_id}/decide")
def decide_approval(approval_id: str, body: AdminDecision) -> dict:
    """Decide a pending approval.  Approval binds to the target hash the
    human saw: if the plan's hash has changed since the request, approval is
    refused with 409 — a changed plan requires a fresh request."""

    payload = store.load_approval(approval_id)
    if payload is None:
        raise HTTPException(404, f"unknown approval {approval_id!r}")
    approval = ApprovalRequest.model_validate(payload)
    if approval.status != ApprovalStatus.PENDING:
        raise HTTPException(409, f"approval already {approval.status.value}")

    if body.decision == "approve":
        if approval.target_type == "plan":
            plan = store.load_plan(approval.target_id)
            if plan is None:
                raise HTTPException(409, "target plan no longer exists")
            if plan["plan_hash"] != approval.target_hash:
                raise HTTPException(409, (
                    "plan hash changed since approval was requested "
                    f"({approval.target_hash[:12]}… → {plan['plan_hash'][:12]}…); "
                    "request a new approval"))
        approval.status = _guard(lambda: transition(
            approval.status, ApprovalStatus.APPROVED))
    elif body.decision == "reject":
        approval.status = _guard(lambda: transition(
            approval.status, ApprovalStatus.REJECTED))
    else:
        raise HTTPException(422, f"decision must be approve|reject, got {body.decision!r}")
    approval.decision_maker = body.decided_by
    approval.notes = body.notes
    approval.decided_at = utcnow()
    store.save_approval(approval)
    _record_admin_action(approval.program_id, DecisionType.HUMAN_REVIEW,
                         f"plan approval {body.decision}d by director "
                         f"(hash {approval.target_hash[:12]})", body,
                         approval.id)
    return {"id": approval.id, "status": approval.status.value,
            "decided_by": approval.decision_maker}


# ----------------------------------------------------------------- reconcile

@router.post("/reconcile")
def run_reconcile() -> dict:
    """Manual sweep: expire stale approvals, resume incomplete runs."""

    return sage_reconciler.reconcile()


# ------------------------------------------------------- provider configuration
#
# Credential management lives on the ADMIN surface, never the research one.
# `/api/v1/sage` carries model-adjacent identity: putting key writes there
# would let anything driving SAGE read or rotate the credentials it runs on.
# Same trust split as approvals — a model cannot reach this router.
#
# Secrets are write-only end to end: they arrive here in plaintext, are
# encrypted by `sage_secrets` before they touch the database, and no endpoint
# below ever returns one. Reads expose provider/model/base_url plus a last-4
# and fingerprint so an operator can tell *which* key is stored and whether it
# changed, without the value being recoverable through the API.


class ProviderConfigRequest(BaseModel):
    model: str | None = None
    base_url: str | None = None
    #: Plaintext credential. Omit (``None``) to leave any stored secret
    #: untouched — so the model can be changed without re-entering the key.
    #: Pass ``""`` to clear it.
    secret: str | None = None
    enabled: bool | None = None
    updated_by: str = ""


@router.get("/providers")
def list_providers() -> dict:
    """Available provider names plus stored config (redacted).

    ``available`` comes from the gateway's registry, so a provider added in
    code appears here without touching this endpoint.
    """
    from apps.coordinator import sage_gateway

    source = sage_gateway.active_provider_source()
    return {
        "available": sorted(sage_gateway._PROVIDERS),
        "active": sage_gateway.active_provider_spec(),
        # Where the choice came from, so the screen can say whether it may be
        # changed here. An environment pin wins, and a UI that offered a
        # button which silently lost to it would be worse than no button.
        "active_source": source,
        "active_locked": source == "environment",
        "configured": store.list_provider_configs(),
        # Shown on the Providers screen. It said "this service has no HTTP
        # authentication" until #82 made authentication required; leaving
        # that in place would have understated what protects a credential
        # *and* overstated what encryption at rest does.
        "warning": (
            "Credentials stored here are encrypted at rest, and writing one "
            "requires an administrator. Encryption protects a database dump, "
            "not this endpoint: an administrator can cause a stored "
            "credential to be used, and on plain HTTP the session that "
            "authorises them crosses the network in the clear "
            "(limitations #13)."
        ),
    }


class ActivateRequest(BaseModel):
    """Optional model override, so a deployment can pin one without editing
    the provider's stored config (``local:qwen/qwen3.5-9b``)."""

    model: str | None = None


@router.post("/providers/{provider}/activate")
def activate_provider(provider: str, request: Request,
                      body: ActivateRequest | None = None) -> dict:
    """Make this provider the one SAGE runs on.

    Admin-only (the middleware enforces it) and audited: switching provider
    changes what a research program costs and where its text goes, which is
    exactly the kind of act the decision trail exists to record.

    Refuses while ``FORGE_SAGE_PROVIDER`` is set rather than accepting a
    change that the environment would override — a control that appears to
    work and does not is the failure this endpoint exists to avoid.
    """
    from apps.coordinator import sage_gateway

    if provider not in sage_gateway._PROVIDERS:
        raise HTTPException(
            404, f"unknown provider {provider!r}; available: "
                 f"{sorted(sage_gateway._PROVIDERS)}")
    if sage_gateway.active_provider_source() == "environment":
        raise HTTPException(
            409, "FORGE_SAGE_PROVIDER is set in this deployment's "
                 "environment and overrides any stored choice. Unset it to "
                 "manage the active provider from here.")

    spec = f"{provider}:{body.model}" if (body and body.model) else provider
    # Construct it before storing: a provider that cannot be built (missing
    # SDK, missing credential, unreachable base URL) must not become the
    # active one, or every subsequent role call fails instead of this one.
    try:
        sage_gateway.get_provider(spec, fresh=True)
    except Exception as exc:
        raise HTTPException(
            400, f"cannot activate {spec!r}: {exc}") from exc

    # Record *who*, from the proven principal — never a literal, and never a
    # name out of the request body. Switching provider changes what a program
    # costs and where its text goes; an audit row saying "admin" when three
    # people hold that role answers none of the questions it exists for.
    principal = getattr(request.state, "principal", None)
    who = principal.label() if principal else "unauthenticated"
    store.set_setting(sage_gateway.ACTIVE_PROVIDER_SETTING, spec,
                      updated_by=who)
    # Drop the memoized spec so the next role call uses it — no restart.
    sage_gateway.reset_provider_cache()
    from apps.coordinator import fabric_runtime
    fabric_runtime.audit(who, "sage", "provider_activated", {"spec": spec})
    return {"active": spec, "active_source": sage_gateway.active_provider_source()}


@router.put("/providers/{provider}")
def put_provider_config(provider: str, body: ProviderConfigRequest) -> dict:
    """Create or update one provider's configuration.

    Returns the redacted view — never the secret that was just supplied.
    Local providers need a base URL and a model id to construct; refuse to
    enable one without both so Test fails for a clear reason rather than a
    missing-env message that ignores what the UI just saved.
    """
    from apps.coordinator import sage_gateway, sage_secrets

    if provider not in sage_gateway._PROVIDERS:
        raise HTTPException(
            404, f"unknown provider {provider!r}; available: "
                 f"{sorted(sage_gateway._PROVIDERS)}")
    if provider == "mock" and body.secret:
        raise HTTPException(
            422, "the mock provider takes no credential; storing one would "
                 "imply the deterministic CI path depends on a secret")
    if provider == "local" and body.enabled is not False:
        existing = next((c for c in store.list_provider_configs()
                         if c["provider"] == "local"), None)
        model = body.model if body.model is not None else (
            existing or {}).get("model")
        base = body.base_url if body.base_url is not None else (
            existing or {}).get("base_url")
        model = (model or "").strip() or None
        base = (base or "").strip() or None
        missing = [n for n, v in (("model", model), ("base_url", base))
                   if not v]
        if missing:
            raise HTTPException(
                422,
                f"provider 'local' needs {', '.join(missing)} before it can "
                "be enabled (OpenAI-compatible base URL including /v1, and a "
                "server-specific model id such as "
                "'meta-llama-3.1-8b-instruct')")
    try:
        return store.save_provider_config(
            provider=provider, model=body.model, base_url=body.base_url,
            secret=body.secret, enabled=body.enabled,
            updated_by=body.updated_by)
    except sage_secrets.SecretError as exc:
        raise HTTPException(422, str(exc)) from exc


@router.delete("/providers/{provider}")
def delete_provider_config_endpoint(provider: str) -> dict:
    """Forget a provider's stored configuration, including its credential."""
    if not store.delete_provider_config(provider):
        raise HTTPException(404, f"no stored configuration for {provider!r}")
    return {"provider": provider, "deleted": True}


@router.post("/providers/{provider}/test")
def test_provider(provider: str) -> dict:
    """Construct the provider with its stored config and report the outcome.

    Construction is where a missing SDK, an unreadable key, or an incomplete
    config surfaces.  For the ``local`` provider we also probe
    ``GET {base_url}/models`` so an unreachable LM Studio / Ollama fails here
    rather than looking "OK" (construction alone never opens a socket).
    Failures are returned as a structured result rather than raised, and are
    scrubbed of credential values before they leave the process.
    """
    from apps.coordinator import sage_gateway

    # Surfacing a disabled-but-stored row beats a confusing "missing env"
    # error when the UI has the values but the enabled flag is off.
    stored = next((c for c in store.list_provider_configs()
                   if c["provider"] == provider), None)
    if stored is not None and not stored.get("enabled"):
        return {"provider": provider, "ok": False,
                "error": (f"provider {provider!r} is stored but disabled — "
                          "enable it under Admin → Providers and save again")}

    try:
        p = sage_gateway.get_provider(provider, fresh=True)
    except Exception as exc:
        return {"provider": provider, "ok": False,
                "error": sage_gateway.redact_secrets(
                    f"{type(exc).__name__}: {exc}")}

    if provider == "local":
        try:
            models = _probe_local_models(p)
        except Exception as exc:
            return {"provider": provider, "ok": False,
                    "model": getattr(p, "model", None),
                    "error": sage_gateway.redact_secrets(
                        f"{type(exc).__name__}: {exc}")}
        if p.model and models and p.model not in models:
            return {"provider": provider, "ok": False,
                    "model": p.model,
                    "error": (f"configured model {p.model!r} is not among the "
                              f"{len(models)} model(s) the server reported; "
                              f"available: {sorted(models)[:12]}")}
        return {"provider": provider, "ok": True,
                "model": getattr(p, "model", None),
                "model_version": getattr(p, "model_version", None),
                "models_seen": len(models)}

    return {"provider": provider, "ok": True,
            "model": getattr(p, "model", None),
            "model_version": getattr(p, "model_version", None)}


def _probe_local_models(provider) -> list[str]:
    """GET {base_url}/models — cheap reachability check for OpenAI-compat."""
    import httpx
    url = f"{provider.base_url.rstrip('/')}/models"
    headers = getattr(provider, "_headers", {}) or {}
    try:
        resp = httpx.get(url, headers=headers, timeout=10.0)
    except httpx.HTTPError as exc:
        raise RuntimeError(
            f"cannot reach local model server at {provider.base_url} "
            f"(is LM Studio / Ollama running and reachable from this host?): "
            f"{type(exc).__name__}: {exc}") from exc
    if resp.status_code >= 400:
        raise RuntimeError(
            f"local model server HTTP {resp.status_code} at {url}: "
            f"{(resp.text or '')[:200]}")
    try:
        payload = resp.json()
    except ValueError as exc:
        raise RuntimeError(
            f"local model server at {url} returned non-JSON") from exc
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, list):
        return []
    return [str(m.get("id")) for m in data
            if isinstance(m, dict) and m.get("id")]
