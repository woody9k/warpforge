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
from apps.coordinator.provenance import file_checksum
from apps.coordinator.runner import experiments_dir
from forge_sage import EvidenceLink, EvidenceRelationship, ResearchProgram

_SAFE_ID = re.compile(r"^[a-f0-9]{32}$")


class EvidenceError(RuntimeError):
    """An evidence assertion failed re-verification.  Always fatal to a claim."""


def _bundle_dir(analysis_id: str) -> Path:
    if not _SAFE_ID.fullmatch(analysis_id):
        raise EvidenceError(f"invalid analysis id {analysis_id!r}")
    root = experiments_dir().resolve()
    bundle = (root / f"matter-{analysis_id}").resolve()
    if not bundle.is_relative_to(root):
        raise EvidenceError(f"invalid analysis id {analysis_id!r}")
    return bundle


def verify_bundle(analysis_id: str) -> dict:
    """Re-verify a matter-analysis bundle; return its manifest.

    Checks: manifest exists, it describes this analysis, and **every**
    artifact checksum recorded in it matches the bytes on disk.  A single
    mismatch fails the whole bundle — tampered evidence is not partial.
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
    for name, expected in manifest.get("artifact_checksums", {}).items():
        artifact = (bundle / name).resolve()
        if not artifact.is_relative_to(bundle):
            raise EvidenceError(f"artifact path escapes bundle: {name!r}")
        if not artifact.is_file():
            raise EvidenceError(f"missing artifact {name!r} in {analysis_id!r}")
        actual = file_checksum(artifact)
        if actual != expected:
            raise EvidenceError(
                f"checksum mismatch for {name!r} in analysis {analysis_id!r}: "
                f"manifest {expected[:12]}… vs disk {actual[:12]}…")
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

    record = store.load_matter_analysis(analysis_id)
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


def build_verified_link(program: ResearchProgram, claim_id: str,
                        analysis_id: str, relationship: EvidenceRelationship,
                        *, plan_id: str, step: str) -> EvidenceLink:
    """Construct an EvidenceLink whose every field has just been re-verified."""

    verified = verify_matter_analysis(program, analysis_id,
                                      plan_id=plan_id, step=step)
    return EvidenceLink(
        program_id=program.id,
        claim_id=claim_id,
        source_type="matter_analysis",
        source_id=analysis_id,
        artifact_path=f"matter-{analysis_id}/manifest.json",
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
    if link.source_type != "matter_analysis":
        raise EvidenceError(f"unknown evidence source type {link.source_type!r}")
    keys = store.ledger_keys_for_object(program.id, link.source_id)
    if not any(k.startswith("plan:") and ":analysis:" in k for k in keys):
        raise EvidenceError(
            f"analysis {link.source_id!r} was not submitted by any plan of "
            f"program {program.id!r} (ownership check failed)")
    record = store.load_matter_analysis(link.source_id)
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
