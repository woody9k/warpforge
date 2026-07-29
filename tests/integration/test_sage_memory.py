"""Similarity search over durable SAGE research memory (backlog S-7).

The headline acceptance criterion (acceptance plan §12) is *"similar future
proposals surface falsified work"*.  These tests hold the line on that, on the
two rules that keep it honest — negative results rank first, and the derived
index never has authority over the source records (spec §16) — and on the
limits of the default embedder, which are asserted rather than merely
documented.

Everything runs with no API key and no network: the default embedder is the
deterministic local one.
"""

from __future__ import annotations

import logging
import subprocess
import sys

import numpy as np
import pytest


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path}/sage-memory.db")
    monkeypatch.delenv("FORGE_SAGE_EMBEDDER", raising=False)
    for mod in [m for m in list(sys.modules) if m.startswith("apps.")]:
        del sys.modules[mod]
    from apps.coordinator import store as store_mod
    return store_mod


@pytest.fixture()
def memory(store):
    from apps.coordinator import sage_memory
    sage_memory.reset_embedder_cache()
    yield sage_memory
    sage_memory.reset_embedder_cache()


def _program(store, **kw):
    from forge_sage import ResearchProgram
    prog = ResearchProgram(name=kw.pop("name", "casimir-search"),
                           objective=kw.pop("objective", "lower exotic energy"),
                           **kw)
    store.save_program(prog)
    return prog


# The falsified work a rephrased proposal must surface.  Real sentences, not
# keyword soup: this is the record the archivist exists to put back in front
# of a planner that is about to re-propose it.
FALSIFIED_STATEMENT = (
    "Narrowing the gap between the Casimir plates increases the magnitude of "
    "the negative energy density in the cavity.")
FALSIFIED_RATIONALE = (
    "Ideal parallel-plate Casimir energy scales as the inverse fourth power of "
    "the plate gap, so a narrower cavity should deepen the negative energy "
    "density measured between the plates.")

# A planner's rephrasing of the same idea.  Shares vocabulary (plate(s),
# negative, energy, density) but is nowhere a contiguous substring of the
# stored record, so the old SQL LIKE scan returned nothing for it.
REPHRASED_QUERY = (
    "reducing the plate separation should deepen the negative energy density "
    "between the conductors")


def _seed_program_memory(store):
    """One falsified hypothesis plus four unrelated but plausible memories."""
    from forge_sage import Claim, Critique, DecisionRecord, DecisionType, Hypothesis
    from forge_sage.claims import ClaimStatus
    from forge_sage.states import HypothesisStatus

    prog = _program(store)
    falsified = Hypothesis(
        program_id=prog.id, statement=FALSIFIED_STATEMENT,
        rationale=FALSIFIED_RATIONALE,
        falsification_conditions=["the measured energy density magnitude does "
                                  "not grow as the gap narrows"],
        observables=["casimir_energy_density"],
        status=HypothesisStatus.FALSIFIED)
    store.save_hypothesis(falsified)

    store.save_hypothesis(Hypothesis(
        program_id=prog.id,
        statement="Increasing the bubble wall thickness of the Alcubierre "
                  "metric reduces the total exotic mass requirement.",
        rationale="Thicker walls spread the shape function over a wider "
                  "region, lowering peak curvature."))
    store.save_claim(Claim(
        program_id=prog.id,
        statement="The symbolic pipeline reproduces the Schwarzschild event "
                  "horizon radius to machine precision.",
        status=ClaimStatus.SUPPORTED))
    store.save_critique(Critique(
        program_id=prog.id, target_type="plan", target_id="plan-1",
        critique_type="resolution",
        statement="The comparison used a single grid resolution, so no "
                  "convergence evidence supports the reported difference.",
        severity="minor"))
    store.save_decision(DecisionRecord(
        program_id=prog.id, decision_type=DecisionType.OBSERVE,
        summary="Collected prior work before proposing a hypothesis.",
        rationale="Loop entry."))
    return prog, falsified


def _like_scan(store, program_id: str, query: str) -> list[dict]:
    """Faithful re-implementation of the pre-S-7 ``LIKE '%query%'`` scan.

    The old implementation matched ``lower(payload::text) LIKE '%q%'`` — one
    contiguous substring of the serialized payload — so running the same
    predicate in Python over the same rows says exactly what the old search
    would have returned.
    """
    import json
    needle = query.lower()
    return [r for r in store.sage_memory_records(program_id)
            if needle in json.dumps(r["record"]).lower()]


# ------------------------------------------------- the headline criterion

def test_rephrased_proposal_surfaces_falsified_work(store, memory):
    prog, falsified = _seed_program_memory(store)

    # The scan this replaces finds nothing: the query is not a substring.
    assert _like_scan(store, prog.id, REPHRASED_QUERY) == []

    matches = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=5)
    assert matches, "rephrased proposal surfaced no memory at all"
    top = matches[0]
    assert top["id"] == falsified.id
    assert top["kind"] == "hypothesis"
    assert top["negative_result"] is True
    assert top["record"]["status"] == "falsified"

    # ...and it wins on raw similarity by an order of magnitude, before any
    # negative-result weighting — the rephrasing really is closer to the
    # falsified record than to four plausible neighbours in the same program.
    raw = {s["id"]: s["similarity"]
           for s in memory.debug_index(prog.id, REPHRASED_QUERY)["scores"]}
    best_distractor = max(v for k, v in raw.items() if k != falsified.id)
    assert raw[falsified.id] > 5 * best_distractor


def test_source_payload_is_returned_untouched(store, memory):
    prog, falsified = _seed_program_memory(store)
    match = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=1)[0]
    # Byte-for-byte the source row: search ranks records, it never rewrites them.
    assert match["record"] == store.load_hypothesis(falsified.id)


def test_paraphrase_without_shared_vocabulary_is_missed_by_design(store, memory):
    """The local embedder is lexical.  This is the honest boundary of that.

    A genuine paraphrase with no shared words or stems does *not* surface the
    falsified hypothesis.  The test exists so the limitation stays a measured
    fact in the suite rather than a claim in a docstring — if a future embedder
    fixes it, this test fails and gets rewritten deliberately.
    """
    prog, falsified = _seed_program_memory(store)
    disjoint = "shrinking the void between the mirrors amplifies vacuum tension"
    matches = store.search_sage_memory(prog.id, disjoint, limit=10)
    assert falsified.id not in {m["id"] for m in matches}


# ------------------------------------------------------- negative results

def test_negative_results_outrank_equally_similar_positive_ones(store, memory):
    from forge_sage import Hypothesis
    from forge_sage.states import HypothesisStatus

    prog = _program(store)
    text = FALSIFIED_STATEMENT
    positive = Hypothesis(program_id=prog.id, statement=text,
                          status=HypothesisStatus.SUPPORTED)
    negative = Hypothesis(program_id=prog.id, statement=text,
                          status=HypothesisStatus.FALSIFIED)
    store.save_hypothesis(positive)
    store.save_hypothesis(negative)

    matches = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=5)
    assert [m["id"] for m in matches][:2] == [negative.id, positive.id]
    assert matches[0]["score"] > matches[1]["score"]
    assert matches[0]["negative_result"] and not matches[1]["negative_result"]


def test_every_kind_of_negative_result_stays_searchable(store, memory):
    from forge_sage import Claim, Critique, DecisionRecord, DecisionType, Hypothesis
    from forge_sage.claims import ClaimStatus
    from forge_sage.states import HypothesisStatus

    prog = _program(store)
    shared = ("negative energy density between the Casimir plates at reduced "
              "plate separation")
    store.save_hypothesis(Hypothesis(program_id=prog.id, statement=shared,
                                     status=HypothesisStatus.FALSIFIED))
    store.save_claim(Claim(program_id=prog.id, statement=shared,
                           status=ClaimStatus.RETRACTED))
    store.save_critique(Critique(
        program_id=prog.id, target_type="claim", target_id="c1",
        critique_type="energy_accounting", statement=shared, severity="veto"))
    store.save_decision(DecisionRecord(
        program_id=prog.id, decision_type=DecisionType.REJECT, summary=shared))

    matches = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10)
    assert {m["kind"] for m in matches} == {"hypothesis", "claim", "critique",
                                            "decision"}
    assert all(m["negative_result"] for m in matches)


# ------------------------------------------------------------ determinism

def test_embedding_is_deterministic_within_a_process(memory):
    a = memory.HashingEmbedder().embed([FALSIFIED_STATEMENT], kind="document")
    b = memory.HashingEmbedder().embed([FALSIFIED_STATEMENT], kind="document")
    assert a == b
    other = memory.HashingEmbedder().embed([REPHRASED_QUERY], kind="document")
    assert other != a


def test_embedding_is_deterministic_across_processes(memory):
    """Guards the classic bug: a ``hash()``-based bucket is salted per process.

    Two subprocesses with different ``PYTHONHASHSEED`` values must produce
    byte-identical vectors, or a restarted API process would silently disagree
    with its own cache about what "similar" means.
    """
    script = (
        "import hashlib, json, sys;"
        "from apps.coordinator.sage_memory import HashingEmbedder;"
        f"v = HashingEmbedder().embed([{FALSIFIED_STATEMENT!r}], kind='document')[0];"
        "print(hashlib.sha256(json.dumps(v).encode()).hexdigest())")
    digests = set()
    for seed in ("0", "1", "12345"):
        proc = subprocess.run([sys.executable, "-c", script], check=True,
                              capture_output=True, text=True,
                              env={**_subprocess_env(), "PYTHONHASHSEED": seed})
        digests.add(proc.stdout.strip())
    assert len(digests) == 1


def _subprocess_env():
    import os
    from pathlib import Path
    root = Path(__file__).resolve().parents[2]
    return {**os.environ,
            "PYTHONPATH": f"{root / 'packages'}{os.pathsep}{root}"}


def test_repeated_searches_are_stable(store, memory):
    prog, _ = _seed_program_memory(store)
    first = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10)
    second = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10)
    assert first == second


# ------------------------------------ the index never overrides the sources

def test_clearing_the_index_leaves_source_records_intact(store, memory):
    """Spec §16: "Search indexes never override source records"."""
    prog, falsified = _seed_program_memory(store)
    before = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10)
    assert memory.index_size() > 0
    sources_before = store.sage_memory_records(prog.id)

    memory.clear_index()

    assert memory.index_size() == 0
    # Not one record lost, and the falsified hypothesis is still readable.
    assert store.sage_memory_records(prog.id) == sources_before
    assert store.load_hypothesis(falsified.id)["statement"] == FALSIFIED_STATEMENT
    # Search rebuilds from the sources and returns exactly what it did before.
    assert store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10) == before


def test_corrupt_index_entry_is_discarded_loudly_and_rebuilt(store, memory, caplog):
    prog, falsified = _seed_program_memory(store)
    expected = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10)

    # Corrupt every cached vector: wrong dimension *and* non-finite values —
    # the two ways a stale or half-written cache poisons every comparison.
    for key in list(memory._VECTORS):
        memory._VECTORS[key] = np.array([np.nan, 1.0, 2.0])

    with caplog.at_level(logging.WARNING):
        after = store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=10)

    assert "index corrupt" in caplog.text          # loud, never swallowed
    assert after == expected                        # rebuilt from the sources
    assert store.load_hypothesis(falsified.id) is not None


def test_comparing_mismatched_vectors_fails_loud(memory):
    with pytest.raises(memory.IndexCorrupted):
        memory.cosine_similarity(np.zeros(4), np.zeros(8))


def test_non_finite_vectors_never_enter_the_index(memory):
    """A NaN in the index would poison every comparison against it silently."""

    class _BrokenEmbedder:
        name = "broken"

        def embed(self, texts, *, kind):
            return [[float("nan")] * 4 for _ in texts]

    with pytest.raises(memory.EmbedderUnavailable):
        memory.embed_texts(_BrokenEmbedder(), ["text"], kind="document")
    assert memory.index_size() == 0


# ----------------------------------------------------- pluggable + fail loud

def test_default_embedder_is_the_local_one(memory, monkeypatch):
    monkeypatch.delenv("FORGE_SAGE_EMBEDDER", raising=False)
    memory.reset_embedder_cache()
    assert memory.get_embedder().name == "local"


def test_unknown_embedder_fails_loud(memory, monkeypatch):
    monkeypatch.setenv("FORGE_SAGE_EMBEDDER", "word2vec-from-2013")
    memory.reset_embedder_cache()
    with pytest.raises(memory.EmbedderUnavailable) as exc:
        memory.get_embedder()
    assert "available" in str(exc.value)


def test_hosted_embedder_never_degrades_to_the_local_one(memory, monkeypatch):
    """Selecting an unavailable hosted embedder raises with an install hint.

    Silently answering with the local embedder would change what "similar"
    means without anyone being told — the archivist would keep working and
    keep being wrong.
    """
    try:
        import voyageai  # noqa: F401
        pytest.skip("voyageai installed; the missing-SDK path is not reachable")
    except ModuleNotFoundError:
        pass
    monkeypatch.setenv("FORGE_SAGE_EMBEDDER", "voyage")
    memory.reset_embedder_cache()
    with pytest.raises(memory.EmbedderUnavailable) as exc:
        memory.get_embedder()
    assert "forge-platform[embeddings]" in str(exc.value)


# ------------------------------------------------------- unchanged contract

def test_search_research_memory_tool_contract_unchanged(store, memory):
    from apps.coordinator.sage_tools import call_tool
    from forge_sage import ResearchProgram, Role

    prog, falsified = _seed_program_memory(store)
    program = ResearchProgram.model_validate(store.load_program(prog.id))
    out = call_tool(program, Role.ARCHIVIST, "search_research_memory",
                    {"query": REPHRASED_QUERY, "limit": 5})

    assert set(out) == {"matches"}
    matches = out["matches"]
    assert matches and all({"kind", "id", "record"} <= set(m) for m in matches)
    assert matches[0]["id"] == falsified.id
    # The call is audited exactly as before.
    calls = store.tool_calls_for_program(prog.id)
    assert [c["tool"] for c in calls] == ["search_research_memory"]
    assert calls[0]["allowed"]


def test_empty_query_and_zero_limit_return_nothing(store, memory):
    prog, _ = _seed_program_memory(store)
    assert store.search_sage_memory(prog.id, "   ") == []
    assert store.search_sage_memory(prog.id, REPHRASED_QUERY, limit=0) == []
    assert store.search_sage_memory("no-such-program", REPHRASED_QUERY) == []
