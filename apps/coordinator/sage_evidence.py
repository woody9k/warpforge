"""SAGE evidence verification — claims stand on re-verified artifacts only.

The trust rule (spec §9, acceptance plan §9): a model's summary of a result is
never evidence.  Before an EvidenceLink can support a claim, the coordinator
re-derives every fact the link asserts — the analysis exists and belongs to
this program, its bundle manifest exists, every artifact checksum in the
manifest re-verifies against the bytes on disk, and the analysis is not
quarantined/failed.  This mirrors ``fabric_runtime.verify_completed_attempt``:
worker/model output is evidence to be checked, never a verdict.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from apps.coordinator import store
from apps.coordinator.domain_store import geometry_store, matter_store
from apps.coordinator.provenance import file_checksum
from apps.coordinator.bundles import experiments_dir
from forge_sage import EvidenceLink, EvidenceRelationship, ResearchProgram

_SAFE_ID = re.compile(r"^[a-f0-9]{32}$")


class EvidenceError(RuntimeError):
    """An evidence assertion failed re-verification.  Always fatal to a claim."""


def _resolve_bundle(dir_name: str, entity_id: str, kind: str) -> Path:
    if not _SAFE_ID.fullmatch(entity_id):
        raise EvidenceError(f"invalid {kind} id {entity_id!r}")
    root = experiments_dir().resolve()
    bundle = (root / dir_name).resolve()
    if not bundle.is_relative_to(root):
        raise EvidenceError(f"invalid {kind} id {entity_id!r}")
    return bundle


def _bundle_dir(analysis_id: str) -> Path:
    return _resolve_bundle(f"matter-{analysis_id}", analysis_id, "analysis")


def _experiment_bundle_dir(experiment_id: str) -> Path:
    """Geometry bundles are written to ``<experiments>/<experiment_id>``."""
    return _resolve_bundle(experiment_id, experiment_id, "experiment")


def _verify_checksums(bundle: Path, manifest: dict, label: str) -> None:
    """Every artifact checksum in ``manifest`` must match the bytes on disk.

    A single mismatch fails the whole bundle — tampered evidence is not partial.
    """
    for name, expected in manifest.get("artifact_checksums", {}).items():
        artifact = (bundle / name).resolve()
        if not artifact.is_relative_to(bundle):
            raise EvidenceError(f"artifact path escapes bundle: {name!r}")
        if not artifact.is_file():
            raise EvidenceError(f"missing artifact {name!r} in {label}")
        actual = file_checksum(artifact)
        if actual != expected:
            raise EvidenceError(
                f"checksum mismatch for {name!r} in {label}: "
                f"manifest {expected[:12]}… vs disk {actual[:12]}…")


def verify_bundle(analysis_id: str) -> dict:
    """Re-verify a matter-analysis bundle; return its manifest.

    Checks: manifest exists, it describes this analysis, and **every**
    artifact checksum recorded in it matches the bytes on disk.
    """

    bundle = _bundle_dir(analysis_id)
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file():
        raise EvidenceError(f"no manifest for analysis {analysis_id!r}")
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("analysis_id") != analysis_id:
        raise EvidenceError(
            f"manifest analysis_id {manifest.get('analysis_id')!r} does not "
            f"match {analysis_id!r}")
    _verify_checksums(bundle, manifest, f"analysis {analysis_id!r}")
    return manifest


def verify_geometry_bundle(experiment_id: str) -> dict:
    """Re-verify a geometry-experiment bundle; return its manifest.

    The geometry twin of :func:`verify_bundle`: the manifest must exist, name
    this experiment, and every artifact checksum it records must re-derive from
    the bytes on disk.  The manifest is *re-read from disk*, so nothing a
    submitting agent reported about its own run is taken on trust.
    """

    bundle = _experiment_bundle_dir(experiment_id)
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file():
        raise EvidenceError(f"no manifest for experiment {experiment_id!r}")
    manifest = json.loads(manifest_path.read_text())
    if manifest.get("experiment", {}).get("id") != experiment_id:
        raise EvidenceError(
            f"manifest experiment id {manifest.get('experiment', {}).get('id')!r} "
            f"does not match {experiment_id!r}")
    _verify_checksums(bundle, manifest, f"experiment {experiment_id!r}")
    return manifest


def verify_matter_analysis(program: ResearchProgram, analysis_id: str,
                           *, plan_id: str, step: str) -> dict:
    """Full verification of one submitted analysis for claim purposes.

    Beyond the bundle checks, requires: the persisted analysis record exists,
    its funnel status is ``completed`` (no failed/rejected gates), and the
    analysis is the one *this program's plan* submitted — ownership is proven
    by the idempotency ledger written at submission time, not by anything the
    model said.
    """

    record = matter_store().load_matter_analysis(analysis_id)
    if record is None:
        raise EvidenceError(f"analysis {analysis_id!r} does not exist")
    if record.get("status") != "completed":
        raise EvidenceError(
            f"analysis {analysis_id!r} status {record.get('status')!r} is not "
            f"'completed' — failed or gate-rejected results cannot support claims")

    owner = store.idempotent_object_id(program.id, f"plan:{plan_id}:analysis:{step}")
    if owner != analysis_id:
        raise EvidenceError(
            f"analysis {analysis_id!r} was not submitted by plan {plan_id!r} "
            f"of program {program.id!r} (ownership check failed)")

    manifest = verify_bundle(analysis_id)
    return {"record": record, "manifest": manifest,
            "manifest_checksum": file_checksum(_bundle_dir(analysis_id) / "manifest.json")}


def verify_geometry_experiment(program: ResearchProgram, experiment_id: str,
                               *, plan_id: str, step: str) -> dict:
    """Full verification of one submitted geometry experiment, for claims.

    The geometry twin of :func:`verify_matter_analysis`, and deliberately the
    same shape: the persisted experiment must exist, must have finished
    ``completed`` (a failed pipeline cannot support a claim), must be the one
    *this program's plan* submitted — proven by the idempotency ledger written
    at submission time, never by model output — and its bundle must re-verify
    byte for byte.
    """

    record = geometry_store().load_experiment(experiment_id)
    if record is None:
        raise EvidenceError(f"experiment {experiment_id!r} does not exist")
    status = record.status.value if hasattr(record.status, "value") else record.status
    if status != "completed":
        raise EvidenceError(
            f"experiment {experiment_id!r} status {status!r} is not 'completed' "
            f"— failed runs cannot support claims")

    owner = store.idempotent_object_id(program.id,
                                       f"plan:{plan_id}:experiment:{step}")
    if owner != experiment_id:
        raise EvidenceError(
            f"experiment {experiment_id!r} was not submitted by plan {plan_id!r} "
            f"of program {program.id!r} (ownership check failed)")

    manifest = verify_geometry_bundle(experiment_id)
    return {"record": record.model_dump(mode="json"), "manifest": manifest,
            "manifest_checksum": file_checksum(
                _experiment_bundle_dir(experiment_id) / "manifest.json")}


#: source_type -> (verifier, bundle-relative manifest path builder).  Adding a
#: source means adding a verifier here; there is no generic "trust it" branch.
_SOURCES = {
    "matter_analysis": (verify_matter_analysis,
                        lambda i: f"matter-{i}/manifest.json"),
    "experiment": (verify_geometry_experiment, lambda i: f"{i}/manifest.json"),
}


def build_verified_link(program: ResearchProgram, claim_id: str,
                        source_id: str, relationship: EvidenceRelationship,
                        *, plan_id: str, step: str,
                        source_type: str = "matter_analysis") -> EvidenceLink:
    """Construct an EvidenceLink whose every field has just been re-verified."""

    try:
        verifier, manifest_path = _SOURCES[source_type]
    except KeyError as exc:
        raise EvidenceError(f"unknown evidence source type {source_type!r}") from exc
    verified = verifier(program, source_id, plan_id=plan_id, step=step)
    return EvidenceLink(
        program_id=program.id,
        claim_id=claim_id,
        source_type=source_type,
        source_id=source_id,
        artifact_path=manifest_path(source_id),
        artifact_checksum=verified["manifest_checksum"],
        relationship=relationship,
    )


def verify_evidence_link(program: ResearchProgram, link: EvidenceLink) -> None:
    """Re-verify a persisted link from scratch (used before any promotion).

    Never trusts the stored fields: ownership, existence, status, and the
    manifest checksum are all re-derived and compared.  Ownership is re-proven
    from the ledger — the analysis must be one this program's own plan
    submission registered, so a link cannot smuggle foreign work in through a
    valid-looking bundle.
    """

    if link.program_id != program.id:
        raise EvidenceError("evidence link belongs to a different program")
    if link.source_type not in _SOURCES:
        raise EvidenceError(f"unknown evidence source type {link.source_type!r}")
    geometry = link.source_type == "experiment"
    marker = ":experiment:" if geometry else ":analysis:"
    keys = store.ledger_keys_for_object(program.id, link.source_id)
    if not any(k.startswith("plan:") and marker in k for k in keys):
        raise EvidenceError(
            f"{link.source_type} {link.source_id!r} was not submitted by any "
            f"plan of program {program.id!r} (ownership check failed)")
    if geometry:
        record = geometry_store().load_experiment(link.source_id)
        status = None if record is None else (
            record.status.value if hasattr(record.status, "value") else record.status)
        if status != "completed":
            raise EvidenceError(
                f"experiment {link.source_id!r} is missing or not 'completed'")
        bundle = _experiment_bundle_dir(link.source_id)
        verify_geometry_bundle(link.source_id)
    else:
        record = matter_store().load_matter_analysis(link.source_id)
        if record is None or record.get("status") != "completed":
            raise EvidenceError(
                f"analysis {link.source_id!r} is missing or not 'completed'")
        bundle = _bundle_dir(link.source_id)
        verify_bundle(link.source_id)
    actual = file_checksum(bundle / "manifest.json")
    if link.artifact_checksum != actual:
        raise EvidenceError(
            f"stored evidence checksum no longer matches manifest for "
            f"{link.source_id!r} — evidence has changed since linking")
