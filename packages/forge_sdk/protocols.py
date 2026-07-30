"""Experiment-protocol contract (backlog P-4).

The governed research loop compares arms of an experiment: submit them, wait
for them, verify them, compare them.  *What an arm is* is domain knowledge —
a matter analysis derived by mutating a configuration, a geometry experiment
on a metric, a pendulum released at an angle — and it used to be written into
the platform's run state machine, which made the loop matter-shaped and shut
every other domain out of it.

A plugin declares one ``ExperimentProtocol``; the loop drives it.  The
platform keeps everything that makes the loop trustworthy — the state
machine, reserve-first idempotency, human gates, decisions, budgets, audit —
and asks the domain only what it alone knows.

Four operations, deliberately:

``submit(ctx, arm, repeat_of=None) -> artifact_id``
    Produce one arm's artifact under ``ctx.reserved_id``.  ``repeat_of``, when
    given, means "run this again for verification" — for most domains that is
    the same work with a fresh seed against the same inputs, which is why it
    is a parameter rather than a fifth operation.

``exists(artifact_id) -> bool``
    Cheap poll for the wait state.  Never re-derives anything.

``verify(artifact_id, *, program, plan_id, arm) -> dict``
    Re-derive the artifact's evidence coordinator-side (checksums, status,
    ownership) and return what was verified.  Raise to reject it.  This is
    the platform's "worker results are evidence, not verdict" rule expressed
    per domain: the submitter never certifies its own output.

    The returned mapping **must** carry ``manifest_checksum`` and
    ``artifact_path`` — the two fields every evidence link stores, and the
    two the platform refuses to invent on a domain's behalf.  Anything else
    in it is the domain's own and is passed through untouched.
    ``apps.coordinator.sage_evidence`` supplies both from a provenance
    bundle (``verify_bundle``) and proves plan ownership from the
    idempotency ledger (``assert_owned``); a domain adds whatever else
    "valid" means to it — funnel status, gates, quality.

``claims_undomained_plan(steps)`` *(optional, compat)*
    Recognise a pre-P-4 plan as this domain's own, so stored plans keep
    running in a deployment that has since installed a second domain.

``validate_arm(program, arm)`` *(optional)*
    Reject an arm at design time — before approval, before execution — when
    the program's policy does not permit it.

``compare(ctx, artifacts, mode, tolerances) -> dict``
    ``mode="arms"`` compares the arms of one experiment (what the analyst
    role reads); ``mode="repeat"`` compares an original against its rerun
    within ``tolerances`` (what level-2 verification reads).  Both return a
    JSON-safe mapping; the platform does not interpret it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol


class ProtocolContext(Protocol):
    """What the platform hands a protocol operation.

    Note what is *not* here: no direct store access, no way to write a
    decision, no budget. A protocol runs domain work and returns ids; the
    platform records what happened.
    """

    program: Any
    #: The id the platform reserved for this artifact, held under an
    #: idempotency claim.  Create the artifact under exactly this id.
    reserved_id: str
    #: Deterministic seed derived from the plan, so a rerun is comparable.
    seed: int

    def call_tool(self, tool_name: str, args: dict) -> dict:
        """Invoke a SAGE tool as the designer role.

        The same choke point the model goes through: policy is checked, the
        role allowlist applies, and an audit row is written whatever happens.
        """

    def reserve(self, key: str, object_type: str, load: Callable,
                work: Callable[[str], Any]) -> str:
        """Run ``work(object_id)`` at most once for ``key``.

        For domains whose arm needs more than one persisted object (matter
        derives a configuration before analysing it), so each gets its own
        crash-safe reservation.
        """


@dataclass(frozen=True)
class ExperimentArm:
    """One arm of an experiment, as the designer specified it."""

    #: "baseline" or "candidate".  A plan has one baseline and one or more
    #: candidates; the platform enforces nothing else about the shape.
    kind: str
    #: Position within the plan's steps, so a domain can label its arms.
    index: int
    #: Domain-opaque step content.  The platform never reads inside this.
    payload: dict[str, Any] = field(default_factory=dict)
    #: The artifact id of the baseline, when submitting a candidate that is
    #: derived from it (matter mutates its parent; most domains ignore it).
    baseline_artifact_id: str | None = None


@dataclass(frozen=True)
class ExperimentProtocol:
    #: Plugin id this protocol belongs to; plans name it to select a domain.
    domain: str
    #: Object type recorded in the idempotency ledger for an arm's artifact
    #: (e.g. "matter_analysis"), and the ``source_type`` of every evidence
    #: link built from one — which is how a stored claim finds the protocol
    #: that can re-verify it.  Appears in crash-recovery records and in
    #: persisted evidence, so it must stay stable across versions.
    artifact_type: str
    submit: Callable[..., str]
    exists: Callable[[str], bool]
    verify: Callable[..., dict]
    compare: Callable[..., dict]
    #: Optional _compat_: does this domain recognise a plan that names no
    #: domain?  Plans stored before P-4 have no ``domain`` field, and with
    #: more than one protocol installed the platform cannot guess — guessing
    #: would mean running someone else's experiment.  Rather than teach the
    #: platform a domain's shape, each domain is asked whether the steps are
    #: its own (matter: "these name a configuration_id").  Exactly one
    #: protocol must claim them, or resolution stays ambiguous and fails.
    #:
    #: Delete this when no stored plan predates P-4.
    claims_undomained_plan: Callable[[list], bool] | None = None
    #: The SAGE tools ``submit`` will invoke, as the designer role.  The
    #: platform authorizes each one *before* a human is asked to approve the
    #: plan, so a program whose policy forbids the work is refused up front
    #: instead of failing mid-execution — and the risk classes of these tools
    #: are what decide whether the plan needs approval at all.
    #:
    #: Not the enforcement point: every call is authorized again at call
    #: time, which is the check a plugin cannot widen.  A protocol that
    #: writes its artifacts directly (no tools) lists none.
    required_tools: tuple[str, ...] = ()
    #: Optional: pre-validate one arm against the program's policy at design
    #: time, raising to reject the plan before anything runs.
    #:
    #: This is a *fail-early* courtesy, not the enforcement point.  The
    #: authoritative check happens when the arm is submitted, because that
    #: goes through the SAGE tool layer where the platform applies the
    #: allowlists, role scoping and audit that a plugin cannot widen.  A
    #: protocol that skips validation here gets a louder failure later, not
    #: a laxer one.
    validate_arm: Callable[..., None] | None = None
    #: Human-readable, shown on the Plugins page and in plan decisions.
    description: str = ""
