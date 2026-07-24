"""Enforced state machines for hosts, capabilities, leases, and attempts.

Every legal transition is enumerated; anything else raises
IllegalTransition. Transitions are recorded by the caller as audit events —
this module only guards legality.
"""

from __future__ import annotations

from forge_fabric.entities import (
    AttemptState, CapabilityState, LeaseState, WorkerHostState,
)


class IllegalTransition(RuntimeError):
    pass


H = WorkerHostState
HOST_TRANSITIONS: dict[WorkerHostState, set[WorkerHostState]] = {
    H.PENDING_ENROLLMENT: {H.PENDING_APPROVAL, H.REVOKED},
    H.PENDING_APPROVAL: {H.APPROVED, H.REVOKED},
    H.APPROVED: {H.PROVISIONING, H.VALIDATING, H.QUARANTINED, H.REVOKED},
    H.PROVISIONING: {H.VALIDATING, H.DEGRADED, H.QUARANTINED, H.REVOKED},
    H.VALIDATING: {H.READY, H.DEGRADED, H.QUARANTINED, H.REVOKED, H.OFFLINE},
    H.READY: {H.BUSY, H.DRAINING, H.PAUSED, H.DEGRADED, H.SUSPECT, H.OFFLINE,
              H.QUARANTINED, H.REVOKED, H.UPDATE_REQUIRED, H.VALIDATING},
    H.BUSY: {H.READY, H.DRAINING, H.DEGRADED, H.SUSPECT, H.OFFLINE,
             H.QUARANTINED, H.REVOKED},
    H.DRAINING: {H.PAUSED, H.READY, H.OFFLINE, H.QUARANTINED, H.REVOKED},
    H.PAUSED: {H.READY, H.DRAINING, H.OFFLINE, H.QUARANTINED, H.REVOKED},
    H.DEGRADED: {H.READY, H.VALIDATING, H.OFFLINE, H.QUARANTINED, H.REVOKED},
    H.SUSPECT: {H.READY, H.BUSY, H.OFFLINE, H.QUARANTINED, H.REVOKED},
    H.OFFLINE: {H.VALIDATING, H.SUSPECT, H.QUARANTINED, H.REVOKED},
    H.QUARANTINED: {H.VALIDATING, H.REVOKED},
    H.UPDATE_REQUIRED: {H.VALIDATING, H.QUARANTINED, H.REVOKED},
    H.REVOKED: set(),  # terminal
}

C = CapabilityState
CAPABILITY_TRANSITIONS: dict[CapabilityState, set[CapabilityState]] = {
    C.DETECTED: {C.PROVISIONING, C.VALIDATING, C.UNSUPPORTED, C.DISABLED},
    C.PROVISIONING: {C.VALIDATING, C.FAILED, C.DISABLED},
    C.VALIDATING: {C.READY, C.DEGRADED, C.FAILED, C.UNSUPPORTED, C.DISABLED},
    C.READY: {C.DEGRADED, C.FAILED, C.UPDATE_REQUIRED, C.DISABLED, C.VALIDATING},
    C.DEGRADED: {C.VALIDATING, C.READY, C.FAILED, C.DISABLED},
    C.FAILED: {C.VALIDATING, C.DISABLED},
    C.UNSUPPORTED: {C.VALIDATING},
    C.UPDATE_REQUIRED: {C.VALIDATING, C.DISABLED},
    C.DISABLED: {C.VALIDATING},
}

L = LeaseState
LEASE_TRANSITIONS: dict[LeaseState, set[LeaseState]] = {
    L.OFFERED: {L.ACCEPTED, L.REJECTED, L.EXPIRED, L.REVOKED},
    L.ACCEPTED: {L.ACTIVE, L.EXPIRED, L.REVOKED},
    L.ACTIVE: {L.RENEWING, L.RELEASED, L.EXPIRED, L.REVOKED},
    L.RENEWING: {L.ACTIVE, L.EXPIRED, L.REVOKED},
    L.REJECTED: set(),
    L.EXPIRED: set(),
    L.RELEASED: set(),
    L.REVOKED: set(),
}

A = AttemptState
ATTEMPT_TRANSITIONS: dict[AttemptState, set[AttemptState]] = {
    A.CREATED: {A.OFFERED, A.CANCELLED},
    A.OFFERED: {A.STARTING, A.LEASE_EXPIRED, A.CANCELLED, A.FAILED},
    A.STARTING: {A.RUNNING, A.FAILED, A.LEASE_EXPIRED, A.CANCELLED},
    A.RUNNING: {A.UPLOADING, A.FAILED, A.LEASE_EXPIRED, A.CANCELLED},
    A.UPLOADING: {A.VERIFYING, A.FAILED, A.LEASE_EXPIRED,
                  A.QUARANTINED_ARTIFACTS},
    A.VERIFYING: {A.COMPLETED, A.QUARANTINED_ARTIFACTS, A.FAILED},
    A.COMPLETED: set(),        # attempts are append-only evidence
    A.FAILED: set(),
    A.LEASE_EXPIRED: set(),
    A.QUARANTINED_ARTIFACTS: set(),
    A.CANCELLED: set(),
}

_TABLES = {
    WorkerHostState: HOST_TRANSITIONS,
    CapabilityState: CAPABILITY_TRANSITIONS,
    LeaseState: LEASE_TRANSITIONS,
    AttemptState: ATTEMPT_TRANSITIONS,
}


def transition(current, new):
    """Validate and return the new state, or raise IllegalTransition."""
    table = _TABLES[type(current)]
    if new not in table[current]:
        raise IllegalTransition(
            f"{type(current).__name__}: {current.value!r} → {new.value!r} is not a legal transition")
    return new
