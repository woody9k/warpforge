"""SAGE evidence verification — claims stand on re-verified artifacts only.

The trust rule (spec §9, acceptance plan §9): a model's summary of a result is
never evidence.  Before an EvidenceLink can support a claim, the coordinator
re-derives every fact the link asserts — the artifact exists and belongs to
this program, its bundle manifest exists, every artifact checksum in the
manifest re-verifies against the bytes on disk, and the artifact is not
quarantined/failed.  This mirrors ``fabric_runtime.verify_completed_attempt``:
worker/model output is evidence to be checked, never a verdict.

*What* makes an artifact valid is the domain's to say, and this module used to
say it for two of them: it held matter's and geometry's verifiers and a
``_SOURCES`` table naming their bundle layouts, so a claim in any other domain
could not be built at all.  Now the domain's ``ExperimentProtocol.verify``
does that part — running coordinator-side, so the submitter still never
certifies its own output — and this module supplies the machinery every domain
needs: bundle re-verification, ownership proof from the idempotency ledger,
and link construction.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from apps.coordinator import store
from apps.coordinator.provenance import file_checksum
from apps.coordinator.bundles import experiments_dir
from forge_sage import EvidenceLink, EvidenceRelationship, ResearchProgram

_SAFE_ID = re.compile(r"^[a-f0-9]{32}$")

#: Ledger keys for an arm's artifact all have this shape (see
#: ``sage_protocol.arm_key``), which is what makes ownership provable in
#: either direction without knowing the domain.
_PLAN_ARM_KEY = re.compile(r"^plan:([^:]+):analysis:(.+)$")


class EvidenceError(RuntimeError):
    """An evidence assertion failed re-verification.  Always fatal to a claim."""


def bundle_dir(bundle_name: str, entity_id: str) -> Path:
    """Resolve ``<experiments>/<bundle_name>``, refusing to escape the root.

    ``entity_id`` is validated as an opaque 32-hex id (every Forge entity id)
    and appears in errors; a domain may prefix the directory name, as matter
    does with ``matter-<id>``.
    """
    if not _SAFE_ID.fullmatch(entity_id):
        raise EvidenceError(f"invalid artifact id {entity_id!r}")
    root = experiments_dir().resolve()
    bundle = (root / bundle_name).resolve()
    if not bundle.is_relative_to(root):
        raise EvidenceError(f"invalid bundle name {bundle_name!r}")
    return bundle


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


def verify_bundle(bundle_name: str, entity_id: str, *, label: str = "") -> dict:
    """Re-verify a provenance bundle on disk; return what a link needs.

    Reads the manifest *from disk* (never from what a submitting agent
    reported) and re-derives every artifact checksum it records.  Returns the
    ``manifest``, its own checksum, and the bundle-relative ``artifact_path``
    — the three fields ``build_verified_link`` requires of a protocol's
    ``verify``.

    Domains call this from their ``ExperimentProtocol.verify`` and add
    whatever else "valid" means to them (status, gates, quality).
    """
    label = label or f"artifact {entity_id!r}"
    bundle = bundle_dir(bundle_name, entity_id)
    manifest_path = bundle / "manifest.json"
    if not manifest_path.is_file():
        raise EvidenceError(f"no manifest for {label}")
    manifest = json.loads(manifest_path.read_text())
    _verify_checksums(bundle, manifest, label)
    return {"manifest": manifest,
            "manifest_checksum": file_checksum(manifest_path),
            "artifact_path": f"{bundle_name}/manifest.json"}


def assert_owned(program: ResearchProgram, artifact_id: str, *,
                 plan_id: str, arm: str) -> None:
    """The artifact must be the one this program's plan submitted.

    Proven by the idempotency ledger written at submission time, never by
    anything a model said.  Domains call this from ``verify`` — passing
    through the ``program``, ``plan_id`` and ``arm`` they were handed — so
    that a valid-looking bundle from elsewhere cannot be linked as evidence.
    """
    owner = store.idempotent_object_id(program.id,
                                       f"plan:{plan_id}:analysis:{arm}")
    if owner != artifact_id:
        raise EvidenceError(
            f"artifact {artifact_id!r} was not submitted by plan {plan_id!r} "
            f"of program {program.id!r} (ownership check failed)")


def _verified_fields(verified: object, source_id: str) -> tuple[str, str]:
    """The two fields a protocol's ``verify`` owes the evidence layer.

    Missing either is a contract failure, not a default: a link whose checksum
    the platform invented would be evidence of nothing.
    """
    if not isinstance(verified, dict):
        raise EvidenceError(
            f"protocol verify() for {source_id!r} returned "
            f"{type(verified).__name__}, not a mapping")
    try:
        return str(verified["manifest_checksum"]), str(verified["artifact_path"])
    except KeyError as exc:
        raise EvidenceError(
            f"protocol verify() for {source_id!r} returned no {exc.args[0]!r}; "
            f"a claim cannot rest on an artifact the domain will not "
            f"checksum (see forge_sdk.protocols)") from exc


def build_verified_link(program: ResearchProgram, claim_id: str,
                        source_id: str, relationship: EvidenceRelationship,
                        *, protocol, plan_id: str, step: str) -> EvidenceLink:
    """Construct an EvidenceLink whose every field has just been re-verified.

    The domain re-derives the artifact's evidence here, coordinator-side; the
    platform records what came back and nothing it was told.
    """
    verified = protocol.verify(source_id, program=program, plan_id=plan_id,
                               arm=step)
    checksum, artifact_path = _verified_fields(verified, source_id)
    return EvidenceLink(
        program_id=program.id,
        claim_id=claim_id,
        source_type=protocol.artifact_type,
        source_id=source_id,
        artifact_path=artifact_path,
        artifact_checksum=checksum,
        relationship=relationship,
    )


def _protocol_for_link(link: EvidenceLink):
    from apps.plugins.registry import get_registry

    for _plugin_id, protocol in get_registry().experiment_protocols():
        if protocol.artifact_type == link.source_type:
            return protocol
    raise EvidenceError(
        f"no installed plugin verifies evidence of type {link.source_type!r}; "
        f"the domain that produced this claim is not installed (see "
        f"/api/v1/plugins)")


def verify_evidence_link(program: ResearchProgram, link: EvidenceLink) -> None:
    """Re-verify a persisted link from scratch (used before any promotion).

    Never trusts the stored fields.  Ownership is re-proven *in reverse* —
    from the artifact back to a plan key of this program — so a link cannot
    smuggle foreign work in through a valid-looking bundle; then the domain
    re-verifies the artifact under that plan and step, and the checksum it
    returns must still equal the one stored when the link was made.
    """
    if link.program_id != program.id:
        raise EvidenceError("evidence link belongs to a different program")
    protocol = _protocol_for_link(link)

    owning = [m for m in (_PLAN_ARM_KEY.match(k) for k in
                          store.ledger_keys_for_object(program.id, link.source_id))
              if m]
    if not owning:
        raise EvidenceError(
            f"{link.source_type} {link.source_id!r} was not submitted by any "
            f"plan of program {program.id!r} (ownership check failed)")

    # An artifact is submitted under exactly one plan+step; if several keys
    # somehow point at it, any one of them proving out is enough — but the
    # checksum must match for the one that does.
    errors = []
    for match in owning:
        try:
            verified = protocol.verify(link.source_id, program=program,
                                       plan_id=match.group(1),
                                       arm=match.group(2))
        except Exception as exc:                    # domain rejection
            errors.append(str(exc))
            continue
        checksum, _path = _verified_fields(verified, link.source_id)
        if link.artifact_checksum != checksum:
            raise EvidenceError(
                f"stored evidence checksum no longer matches the artifact for "
                f"{link.source_id!r} — evidence has changed since linking")
        return
    raise EvidenceError(
        f"{link.source_type} {link.source_id!r} failed re-verification: "
        + "; ".join(errors))
