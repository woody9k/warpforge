"""Stateful idempotency claims — the concurrent duplicate-key window (S1d).

The ledger already made the *object* unique.  What it did not do was stop two
simultaneous requests with the same key from each invoking the model before
either settled.  These tests drive the store with **real threads**, because a
sequential replay test cannot distinguish the old behaviour from the new one.

Covered here: exactly one spend under genuine concurrency; a crashed holder is
taken over rather than deadlocking the key; a clean failure releases at once; a
live holder that outlasts the wait budget fails loud instead of duplicating;
and replay/restart still converges on one object.
"""

from __future__ import annotations

import sys
import threading
import time

import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/sage-claims.db")
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import store as store_mod
    store_mod.engine()
    return store_mod


PROG = "program-under-test"


def _run_threads(target, count: int = 2) -> list:
    """Run ``target(i)`` in ``count`` real threads, released together."""
    results: list = [None] * count
    start = threading.Barrier(count)

    def wrapped(i):
        start.wait()
        try:
            results[i] = ("ok", target(i))
        except BaseException as exc:  # recorded, re-asserted by the caller
            results[i] = ("error", exc)

    threads = [threading.Thread(target=wrapped, args=(i,)) for i in range(count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=30)
    assert not any(t.is_alive() for t in threads), "a claim waiter never returned"
    return results


# ------------------------------------------------- the S1d property itself

def test_concurrent_same_key_spends_exactly_once(store):
    """Two simultaneous identical writes: one model call, one object."""

    spends: list[str] = []
    lock = threading.Lock()

    def attempt(i):
        with store.idempotent_claim(PROG, "dup", "hypothesis", f"reserved-{i}",
                                    wait_s=20, poll_s=0.01) as claim:
            if not spends:
                # Stand in for the model invocation: slow enough that a second
                # caller genuinely overlaps it.
                time.sleep(0.3)
                with lock:
                    spends.append(claim.object_id)
            return claim.object_id

    results = _run_threads(attempt)
    assert [r[0] for r in results] == ["ok", "ok"], results
    ids = {r[1] for r in results}
    assert len(spends) == 1, f"the model was invoked {len(spends)} times"
    assert ids == {spends[0]}, "both callers must converge on the reserved id"
    assert store.idempotent_object_id(PROG, "dup") == spends[0]


def test_second_caller_sees_completed_state_not_a_fresh_reservation(store):
    with store.idempotent_claim(PROG, "k", "hypothesis", "obj-A"):
        pass
    row = store.idempotency_claim_state(PROG, "k")
    assert row["state"] == "completed"
    assert row["holder"] is None  # the lease is released, not leaked
    with store.idempotent_claim(PROG, "k", "hypothesis", "obj-B") as second:
        assert second.object_id == "obj-A"  # reserve-first id is stable
        assert second.completed is True
        assert second.created is False


# -------------------------------------------------------- crash / takeover

def test_crashed_holder_is_taken_over_not_deadlocked(store):
    """A holder that died mid-flight must not block the key forever."""

    crashed = store.acquire_idempotent(PROG, "k", "hypothesis", "obj-A")
    # ...and then the process vanished: no release, no completion.
    assert store.idempotency_claim_state(PROG, "k")["holder"] == crashed.holder

    started = time.monotonic()
    # A zero lease is "the holder's lease has expired"; the point is that the
    # takeover happens by rule, not that the rule is 900 s.
    taken = store.acquire_idempotent(PROG, "k", "hypothesis", "obj-B",
                                     lease_s=0.0, wait_s=5, poll_s=0.01)
    assert time.monotonic() - started < 5, "takeover waited out the whole budget"
    assert taken.took_over is True
    assert taken.object_id == "obj-A", (
        "takeover transfers who works, never which object")
    assert taken.holder != crashed.holder


def test_preempted_holder_cannot_stamp_over_the_new_holder(store):
    """The loser of a takeover must not release or complete the winner's lease."""

    old = store.acquire_idempotent(PROG, "k", "hypothesis", "obj-A")
    new = store.acquire_idempotent(PROG, "k", "hypothesis", "obj-B",
                                   lease_s=0.0, wait_s=1, poll_s=0.01)
    store.complete_idempotent(old)  # the zombie finally finishes
    row = store.idempotency_claim_state(PROG, "k")
    assert row["holder"] == new.holder, "zombie released the live holder's lease"
    assert row["state"] == "reserved"


def test_only_one_of_many_racers_creates_the_reservation(store):
    """The insert race: four simultaneous first-writers, one reserved id."""

    def attempt(i):
        claim = store.acquire_idempotent(PROG, "k", "hypothesis", f"obj-{i}",
                                         wait_s=20, poll_s=0.01)
        try:
            time.sleep(0.05)  # hold it long enough for the others to contend
            return claim
        finally:
            store.complete_idempotent(claim)

    results = _run_threads(attempt, count=4)
    assert [r[0] for r in results] == ["ok"] * 4, results
    claims = [r[1] for r in results]
    assert sum(c.created for c in claims) == 1, "more than one row was created"
    winner = next(c for c in claims if c.created)
    assert {c.object_id for c in claims} == {winner.object_id}
    assert len({c.holder for c in claims}) == 4  # exclusive, one at a time


def test_clean_failure_releases_without_waiting_out_the_lease(store):
    """Only a hard crash should fall back to the lease; a raise releases now."""

    with pytest.raises(ZeroDivisionError):
        with store.idempotent_claim(PROG, "k", "hypothesis", "obj-A"):
            raise ZeroDivisionError("the attempt failed")
    row = store.idempotency_claim_state(PROG, "k")
    assert row["holder"] is None
    assert row["state"] == "reserved", "a failed attempt is not 'completed'"
    # Immediately re-claimable under a full-length lease — no waiting.
    retry = store.acquire_idempotent(PROG, "k", "hypothesis", "obj-B",
                                     wait_s=0.5, poll_s=0.01)
    assert retry.object_id == "obj-A" and retry.took_over is False


# ------------------------------------------------------------ bounded waits

def test_live_holder_beyond_the_wait_budget_fails_loud(store):
    """A waiter never spins forever, and never duplicates instead of waiting."""

    store.acquire_idempotent(PROG, "k", "hypothesis", "obj-A")
    started = time.monotonic()
    with pytest.raises(store.IdempotencyClaimBusy) as exc:
        store.acquire_idempotent(PROG, "k", "hypothesis", "obj-B",
                                 wait_s=0.2, poll_s=0.01)
    assert time.monotonic() - started < 10
    # The reserved id travels with the error: retrying the key converges on it.
    assert exc.value.object_id == "obj-A"


def test_claim_timing_knobs_fail_loud_on_garbage(store, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_CLAIM_LEASE_S", "soon")
    with pytest.raises(ValueError, match="FORGE_SAGE_CLAIM_LEASE_S"):
        store.acquire_idempotent(PROG, "k", "hypothesis", "obj-A")


# ------------------------------------- backwards compatibility of the ledger

def test_record_idempotent_writes_an_unheld_completed_row(store):
    """The plain mapping primitive must not look like an in-flight claim."""

    store.record_idempotent(PROG, "k", "hypothesis", "obj-A")
    row = store.idempotency_claim_state(PROG, "k")
    assert (row["state"], row["holder"]) == ("completed", None)
    # ...so a claim on the same key acquires immediately and keeps the id.
    claim = store.acquire_idempotent(PROG, "k", "hypothesis", "obj-B",
                                     wait_s=0.1, poll_s=0.01)
    assert claim.object_id == "obj-A"


def test_replayed_claims_never_duplicate_the_object(store):
    """Restart/replay: the id is reserved once and re-found, never re-minted."""

    ids = []
    for _ in range(5):
        with store.idempotent_claim(PROG, "k", "hypothesis", "fresh") as claim:
            ids.append(claim.object_id)
    assert set(ids) == {"fresh"}
    assert store.idempotent_object_id(PROG, "k") == "fresh"


def test_claims_are_scoped_per_program(store):
    with store.idempotent_claim("p1", "k", "plan", "A") as a:
        assert a.object_id == "A"
    with store.idempotent_claim("p2", "k", "plan", "B") as b:
        assert b.object_id == "B"
