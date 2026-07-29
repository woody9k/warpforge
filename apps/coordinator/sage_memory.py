"""Similarity search over durable SAGE research memory (backlog S-7).

Architecture spec §16 asks for search over hypotheses, rationales, decisions,
critiques, claims and negative results, and states the rule that governs this
whole module: **"Search indexes never override source records."**  Everything
here is *derived*.  The rows in ``sage_hypotheses`` / ``sage_claims`` /
``sage_critiques`` / ``sage_decisions`` are authoritative; the vectors are a
cache that may be cleared, corrupted, or thrown away at any moment without
losing a single record, and are rebuilt from the sources on the next query.

Why this replaces the SQL ``LIKE`` scan
---------------------------------------
The acceptance criterion (plan §12) is *"similar future proposals surface
falsified work"*.  A ``LIKE '%query%'`` scan matches one contiguous substring,
so a hypothesis that was already falsified is invisible to any query that is
not a literal quotation of it — which is exactly the rephrased-duplicate case
the archivist exists to catch.  Ranking by vector similarity over the same
source rows catches the rephrasing while returning the same records.

What the default embedder actually is (read this before trusting it)
--------------------------------------------------------------------
:class:`HashingEmbedder` is a **lexical** embedder: hashed word unigrams plus
in-word character 4-grams, L2-normalized (the "hashing trick").  It is
deterministic, needs no network, no API key, and no dependency beyond the
numpy the platform already requires — which is what makes it the default and
the CI path.

It measures *shared vocabulary and shared morphology*, not meaning:

* it **does** match "reducing the separation between the plates" against
  "narrowing the gap between the Casimir plates" (shared: plate/plates,
  separation-ish stems, negative/energy/density), and it matches across
  inflections (falsify / falsified / falsification share character 4-grams);
* it **does not** match a true paraphrase with disjoint vocabulary — "shrinking
  the void between the mirrors deepens the vacuum tension" has no lexical
  overlap with the sentence above and will score ~0.  Nothing in this module
  understands that "gap" and "separation" are the same idea unless the words
  co-occur elsewhere in the same record.

So: strictly better recall than the substring scan, strictly weaker than an
embedding model trained on meaning.  Calling it "semantic" without that
caveat would overstate it; ``docs/limitations.md`` (S4) says the same thing.
A hosted embedder that *is* semantic can be selected with
``FORGE_SAGE_EMBEDDER`` — opt-in, never required, and never substituted for
silently (a missing SDK or credential raises; it does not fall back to the
local embedder, because silently changing what "similar" means would corrupt
the archivist's judgement invisibly).

Index shape (v0.1)
------------------
An in-process dict of unit vectors keyed by ``(embedder, kind, sha256(text))``
— no schema change, no migration, no persistence.  Cost is one full scan of a
program's memory rows per query, which is fine at the scale a research program
reaches and is the honest thing to ship before a real vector index; the
persistent-vector design (pgvector) is deliberately a later step.
"""

from __future__ import annotations

import hashlib
import logging
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol, Sequence

import numpy as np

from apps.coordinator import store

logger = logging.getLogger(__name__)


class MemorySearchError(RuntimeError):
    """Base class for memory-search failures (always loud, never a fallback)."""


class EmbedderUnavailable(MemorySearchError):
    """The configured embedder cannot be constructed or used.

    Raised for an unknown name, a missing optional SDK, or a missing
    credential.  Deliberately *not* caught anywhere: the caller must see that
    the configured notion of similarity is unavailable rather than receive
    results computed by a different one.
    """


class IndexCorrupted(MemorySearchError):
    """A cached vector failed its invariants.

    Recoverable by construction — the source record is authoritative, so the
    offending cache entry is dropped and recomputed — but it is always logged
    at WARNING, never swallowed silently.
    """


# --------------------------------------------------------------- record model

#: (row kind, searchable fields).  Ordered so the most specific statement of
#: the record comes first; the text is concatenated, so order only affects
#: readability of the debug text, not the vector.
_SEARCHABLE_FIELDS: dict[str, tuple[str, ...]] = {
    "hypothesis": ("statement", "rationale", "predictions",
                   "falsification_conditions", "observables", "assumptions"),
    "claim": ("statement", "limitations", "required_next_validation"),
    "critique": ("statement", "critique_type", "proposed_counter_test"),
    "decision": ("summary", "rationale", "selected_action", "alternatives"),
}

#: Statuses/severities that make a record a *negative result* — falsified
#: hypotheses, retracted or contested claims, upheld or vetoing critiques,
#: and decisions that stopped or rejected a line of work.  Spec §9 ("Durable
#: negative results") and the §12 acceptance criterion both hang on these:
#: they are the highest-value memories, so they are weighted up in the
#: ranking rather than merely tolerated.
_NEGATIVE_HYPOTHESIS_STATUSES = frozenset({
    "falsified", "rejected", "weakened", "inconclusive"})
_NEGATIVE_CLAIM_STATUSES = frozenset({"retracted", "contested"})
_NEGATIVE_CRITIQUE_SEVERITIES = frozenset({"veto", "major"})
_NEGATIVE_CRITIQUE_STATUSES = frozenset({"accepted"})
_NEGATIVE_DECISION_TYPES = frozenset({
    "reject", "pause", "stop", "challenge_result", "revise_hypothesis"})

#: Multiplier applied to a negative result's similarity when ranking.  Small
#: and explicit: it reorders records that already cleared the relevance floor
#: (so it can never inject an irrelevant record), and the factor is visible in
#: the returned ``score`` next to ``negative_result`` so the ranking is
#: inspectable rather than a hidden thumb on the scale.
NEGATIVE_RESULT_WEIGHT = 1.25

#: Raw cosine below which a record is not a match at all.  Hashed lexical
#: vectors give near-zero similarity to unrelated text, so this mostly keeps
#: coincidental single-token overlaps out of the archivist's context.
MIN_SIMILARITY = 0.05


@dataclass(frozen=True)
class MemoryRecord:
    """One durable-memory row, flattened for search.  ``record`` is the source
    payload and is returned untouched — search never rewrites it."""

    kind: str
    id: str
    text: str
    negative_result: bool
    record: dict


def _flatten(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(_flatten(v) for v in value)
    if isinstance(value, dict):
        return " ".join(_flatten(v) for v in value.values())
    if value is None:
        return ""
    return str(value)


def searchable_text(kind: str, record: dict) -> str:
    """The text of a memory record, as the index sees it.

    Only the fields a researcher would actually search are included; ids,
    hashes, timestamps and numeric bookkeeping are excluded because hashed
    hex strings are pure noise in a lexical vector.
    """

    fields = _SEARCHABLE_FIELDS.get(kind, ())
    return " ".join(part for part in
                    (_flatten(record.get(field)) for field in fields) if part)


def is_negative_result(kind: str, record: dict) -> bool:
    """True if this record is a negative result (see the frozensets above)."""

    if kind == "hypothesis":
        return record.get("status") in _NEGATIVE_HYPOTHESIS_STATUSES
    if kind == "claim":
        return record.get("status") in _NEGATIVE_CLAIM_STATUSES
    if kind == "critique":
        return (record.get("severity") in _NEGATIVE_CRITIQUE_SEVERITIES
                or record.get("status") in _NEGATIVE_CRITIQUE_STATUSES)
    if kind == "decision":
        return record.get("decision_type") in _NEGATIVE_DECISION_TYPES
    return False


# ------------------------------------------------------------ embedder interface

class Embedder(Protocol):
    """The pluggable boundary.  Mirrors the model gateway's ``ModelProvider``:
    one neutral shape, a deterministic keyless default, hosted implementations
    opt-in behind the same interface."""

    name: str

    def embed(self, texts: Sequence[str], *, kind: str) -> list[list[float]]:
        """Embed ``texts`` (``kind`` is ``"document"`` or ``"query"``).

        Must return one vector per input, in order, all the same length.
        """


#: Dimension of the local embedder's output.  A module constant, not an env
#: knob: changing it changes every vector, and a deployment that could vary it
#: per process would compare vectors that mean different things.
LOCAL_DIMENSION = 512

#: Relative weight of character n-grams against whole words.  Words carry the
#: signal; the n-grams exist to survive inflection ("plate"/"plates") and are
#: down-weighted so a long word cannot outvote a matching short one.
_CHAR_NGRAM_WEIGHT = 0.5
_CHAR_NGRAM_N = 4

_WORD_RE = re.compile(r"[a-z0-9]+")

#: Function words carry no research signal and would dominate a raw count
#: vector.  A fixed list (not a corpus-derived IDF) keeps the embedder
#: deterministic and independent of what happens to be in the database.
_STOPWORDS = frozenset("""
a an the and or but if then than that this these those there here of in on at
to for from by with without within into over under between among across is are
was were be been being do does did doing done have has had having it its as so
such not no nor only also very more most much many some any each other same
we our us you your they their them he she his her i me my which who whom whose
when where why how what while during about after before again further both
can could should would may might must will shall
""".split())


def _features(text: str) -> Counter[str]:
    """Weighted feature counts for one text (words + in-word 4-grams)."""

    feats: Counter[str] = Counter()
    for word in _WORD_RE.findall(text.lower()):
        if word in _STOPWORDS:
            continue
        feats[f"w:{word}"] += 1
        padded = f" {word} "
        for i in range(len(padded) - _CHAR_NGRAM_N + 1):
            feats[f"c:{padded[i:i + _CHAR_NGRAM_N]}"] += 1
    return feats


def _bucket(feature: str, dimension: int) -> tuple[int, float]:
    """Stable (index, sign) for a feature.

    ``blake2b`` rather than :func:`hash`: Python's string hash is salted per
    process (``PYTHONHASHSEED``), so a ``hash``-based bucket would silently
    produce different vectors in different processes — a determinism bug that
    a single-process test would never catch.
    """

    digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % dimension, (1.0 if (value >> 32) & 1 else -1.0)


class HashingEmbedder:
    """Deterministic, dependency-free lexical embedder — the default and CI path.

    Sublinear term weighting (``1 + log tf``) keeps a word repeated ten times
    from swamping ten distinct words, and the result is L2-normalized so
    similarity is a plain dot product bounded in [-1, 1].
    """

    name = "local"
    dimension = LOCAL_DIMENSION

    def embed(self, texts: Sequence[str], *, kind: str) -> list[list[float]]:
        # `kind` is irrelevant to a lexical embedder: a query and a document
        # are embedded identically.  It is in the signature because hosted
        # embedders distinguish them, and the interface is theirs too.
        del kind
        out: list[list[float]] = []
        for text in texts:
            vec = np.zeros(self.dimension, dtype=np.float64)
            for feature, count in _features(text).items():
                index, sign = _bucket(feature, self.dimension)
                weight = 1.0 + math.log(count)
                if feature.startswith("c:"):
                    weight *= _CHAR_NGRAM_WEIGHT
                vec[index] += sign * weight
            out.append(vec.tolist())
        return out


class VoyageEmbedder:
    """Hosted embedding provider (opt-in; ``FORGE_SAGE_EMBEDDER=voyage``).

    Present so the interface has a second implementation and the plug point is
    real, not so that anything depends on it.  It requires the optional
    ``voyageai`` SDK (``pip install 'forge-platform[embeddings]'``), a
    ``VOYAGE_API_KEY``, and an explicit ``FORGE_SAGE_EMBED_MODEL`` — there is
    deliberately no default model id, because a guessed default would silently
    pick the similarity semantics for the operator.

    Every failure raises :class:`EmbedderUnavailable` with an install/config
    hint.  It never degrades to :class:`HashingEmbedder`.

    **Unverified against the live service** (no key, no network in CI) — see
    ``docs/limitations.md`` S4a.
    """

    name = "voyage"

    def __init__(self) -> None:
        try:
            import voyageai  # noqa: PLC0415 — optional dep, imported lazily
        except ModuleNotFoundError as exc:
            raise EmbedderUnavailable(
                "embedder 'voyage' requires the optional 'voyageai' SDK; "
                "install it with: pip install 'forge-platform[embeddings]' "
                "(the default keyless embedder is FORGE_SAGE_EMBEDDER=local)"
            ) from exc
        self.model = os.environ.get("FORGE_SAGE_EMBED_MODEL", "").strip()
        if not self.model:
            raise EmbedderUnavailable(
                "embedder 'voyage' requires FORGE_SAGE_EMBED_MODEL to name a "
                "model explicitly; there is no default (the model decides what "
                "'similar' means, so it is the operator's choice)")
        try:
            self._client = voyageai.Client()
        except Exception as exc:  # missing/invalid credential, bad config
            raise EmbedderUnavailable(
                "could not construct the Voyage client (is VOYAGE_API_KEY "
                f"set?): {type(exc).__name__}") from exc

    def embed(self, texts: Sequence[str], *, kind: str) -> list[list[float]]:
        try:
            result = self._client.embed(list(texts), model=self.model,
                                        input_type=kind)
            vectors = list(result.embeddings)
        except Exception as exc:
            # Deliberately broad: any hosted failure is an unavailable
            # embedder, never a reason to compute similarity some other way.
            raise EmbedderUnavailable(
                f"voyage embedding request failed: {type(exc).__name__}") from exc
        if len(vectors) != len(texts):
            raise EmbedderUnavailable(
                f"voyage returned {len(vectors)} vectors for {len(texts)} inputs")
        return [[float(x) for x in vec] for vec in vectors]


_EMBEDDERS: dict[str, type] = {"local": HashingEmbedder, "voyage": VoyageEmbedder}
_embedder_cache: dict[str, Embedder] = {}


def get_embedder() -> Embedder:
    """Resolve the configured embedder (memoized); unknown names fail loud.

    Same contract as :func:`sage_gateway.get_provider`: an embedder that fails
    to construct is not cached and never substituted.
    """

    name = os.environ.get("FORGE_SAGE_EMBEDDER", "local")
    if name not in _embedder_cache:
        factory = _EMBEDDERS.get(name)
        if factory is None:
            raise EmbedderUnavailable(
                f"unknown embedder {name!r}; available: {sorted(_EMBEDDERS)}")
        _embedder_cache[name] = factory()
    return _embedder_cache[name]


def reset_embedder_cache() -> None:
    """Test/ops hook: drop memoized embedders (and their vectors with them)."""

    _embedder_cache.clear()
    clear_index()


# ------------------------------------------------------------------- the index

#: (embedder name, kind, sha256(text)) -> unit vector.  Derived data only.
_VECTORS: dict[tuple[str, str, str], np.ndarray] = {}
#: embedder name -> vector length observed first in this process.  Hosted
#: embedders do not declare a dimension up front, so it is learned and then
#: enforced: a provider that changes length mid-process is a corrupt index.
_DIMENSIONS: dict[str, int] = {}

#: Cap on cached vectors.  A crude bound, not an LRU: the cache is derived and
#: rebuilding is cheap, so when it is full it is dropped wholesale rather than
#: growing without limit inside a long-lived API process.
MAX_CACHED_VECTORS = 20_000


def clear_index(embedder_name: str | None = None) -> None:
    """Drop cached vectors (all, or one embedder's).

    Safe by construction: source records are untouched and the next search
    recomputes from them.  This is the operation the "index deletion does not
    delete source records" acceptance criterion exercises.
    """

    if embedder_name is None:
        _VECTORS.clear()
        _DIMENSIONS.clear()
        return
    for key in [k for k in _VECTORS if k[0] == embedder_name]:
        del _VECTORS[key]
    _DIMENSIONS.pop(embedder_name, None)


def index_size() -> int:
    """Number of cached vectors (diagnostics/tests)."""

    return len(_VECTORS)


def _validate(vec: np.ndarray, embedder_name: str) -> np.ndarray:
    """Enforce the cache invariants; raise :class:`IndexCorrupted` otherwise."""

    if not isinstance(vec, np.ndarray) or vec.ndim != 1 or vec.size == 0:
        raise IndexCorrupted(f"cached vector for {embedder_name!r} is not a "
                             "non-empty 1-D array")
    expected = _DIMENSIONS.get(embedder_name)
    if expected is not None and vec.size != expected:
        raise IndexCorrupted(
            f"cached vector for {embedder_name!r} has dimension {vec.size}, "
            f"expected {expected}")
    if not np.all(np.isfinite(vec)):
        raise IndexCorrupted(f"cached vector for {embedder_name!r} contains "
                             "non-finite values")
    return vec


def _normalize(raw: Sequence[float], embedder_name: str) -> np.ndarray:
    """Validate a freshly produced vector and L2-normalize it.

    Normalizing here (rather than trusting the provider) is what lets cosine
    similarity be a dot product for *every* embedder, local or hosted.  A
    provider that returns a non-finite or ragged vector fails loud: a NaN that
    reached the index would silently poison every comparison against it, and
    "fail loudly" is a platform principle, not a preference.
    """

    vec = np.asarray(raw, dtype=np.float64)
    if vec.ndim != 1 or vec.size == 0:
        raise EmbedderUnavailable(
            f"embedder {embedder_name!r} returned a malformed vector "
            f"(shape {getattr(vec, 'shape', None)})")
    if not np.all(np.isfinite(vec)):
        raise EmbedderUnavailable(
            f"embedder {embedder_name!r} returned non-finite components")
    expected = _DIMENSIONS.setdefault(embedder_name, int(vec.size))
    if vec.size != expected:
        raise EmbedderUnavailable(
            f"embedder {embedder_name!r} returned dimension {vec.size}; "
            f"{expected} seen earlier in this process")
    norm = float(np.linalg.norm(vec))
    if norm == 0.0:
        return vec  # empty/stopword-only text: similarity 0 against everything
    return vec / norm


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def embed_texts(embedder: Embedder, texts: Sequence[str], *,
                kind: str) -> list[np.ndarray]:
    """Unit vectors for ``texts``, using and filling the cache.

    Cache misses are embedded in one batched call (which matters for a hosted
    embedder).  A cached entry that fails its invariants is dropped, logged at
    WARNING, and recomputed from the source text — the index is derived, so
    corruption costs work, never data.
    """

    keys = [(embedder.name, kind, _digest(text)) for text in texts]
    out: list[np.ndarray | None] = [None] * len(texts)
    missing: list[int] = []
    for i, key in enumerate(keys):
        cached = _VECTORS.get(key)
        if cached is None:
            missing.append(i)
            continue
        try:
            out[i] = _validate(cached, embedder.name)
        except IndexCorrupted as exc:
            logger.warning(
                "sage memory index corrupt (%s); discarding the cached vector "
                "and rebuilding it from the source record", exc)
            _VECTORS.pop(key, None)
            missing.append(i)

    if missing:
        vectors = embedder.embed([texts[i] for i in missing], kind=kind)
        if len(vectors) != len(missing):
            raise EmbedderUnavailable(
                f"embedder {embedder.name!r} returned {len(vectors)} vectors "
                f"for {len(missing)} inputs")
        if len(_VECTORS) + len(missing) > MAX_CACHED_VECTORS:
            clear_index()
        for i, raw in zip(missing, vectors):
            vec = _normalize(raw, embedder.name)
            out[i] = vec
            _VECTORS[keys[i]] = vec

    return [vec for vec in out if vec is not None]


def cosine_similarity(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity of two unit vectors (a dot product, by construction)."""

    if a.shape != b.shape:
        raise IndexCorrupted(
            f"cannot compare vectors of shape {a.shape} and {b.shape}")
    return float(np.dot(a, b))


# ------------------------------------------------------------------- the search

def load_records(program_id: str) -> list[MemoryRecord]:
    """Read a program's durable memory from the authoritative source rows."""

    return [MemoryRecord(kind=row["kind"], id=row["id"],
                         text=searchable_text(row["kind"], row["record"]),
                         negative_result=is_negative_result(row["kind"],
                                                            row["record"]),
                         record=row["record"])
            for row in store.sage_memory_records(program_id)]


def search(program_id: str, query: str, limit: int = 20) -> list[dict]:
    """Rank a program's durable memory against ``query`` by vector similarity.

    Returns the tool-contract shape ``{"kind", "id", "record"}`` — ``record``
    is the source payload, byte-for-byte — plus two additive fields that make
    the ranking auditable rather than magic:

    ``score``
        weighted similarity actually used for the ordering.
    ``negative_result``
        whether this is a falsified hypothesis / retracted or contested claim /
        upheld critique / rejecting decision, i.e. why it may outrank a
        marginally more similar positive record.

    Failures are loud: an unavailable embedder raises rather than quietly
    returning substring matches under a different notion of similarity.
    """

    text = str(query or "").strip()
    if not text:
        return []
    limit = max(int(limit), 0)
    if limit == 0:
        return []

    records = load_records(program_id)
    if not records:
        return []

    embedder = get_embedder()
    doc_vectors = embed_texts(embedder, [r.text for r in records],
                              kind="document")
    query_vector = embed_texts(embedder, [text], kind="query")[0]

    scored: list[tuple[float, MemoryRecord, float]] = []
    for record, vector in zip(records, doc_vectors):
        raw = cosine_similarity(query_vector, vector)
        if raw < MIN_SIMILARITY:
            continue
        weight = NEGATIVE_RESULT_WEIGHT if record.negative_result else 1.0
        scored.append((raw * weight, record, raw))

    # Deterministic total order: score desc, then kind/id so equal scores never
    # depend on dict or row ordering.
    scored.sort(key=lambda item: (-item[0], item[1].kind, item[1].id))
    return [{"kind": r.kind, "id": r.id, "record": r.record,
             "score": round(score, 6), "negative_result": r.negative_result}
            for score, r, _raw in scored[:limit]]


def debug_index(program_id: str, query: str) -> dict:
    """Diagnostics for the runbook: what the index sees for one program.

    Never used by the loop; exists so an operator can answer "why did/didn't
    this surface?" without guessing at the vectors.
    """

    embedder = get_embedder()
    records = load_records(program_id)
    vectors = embed_texts(embedder, [r.text for r in records], kind="document")
    query_vector = embed_texts(embedder, [str(query)], kind="query")[0]
    return {
        "embedder": embedder.name,
        "records": len(records),
        "cached_vectors": index_size(),
        "scores": [
            {"kind": r.kind, "id": r.id,
             "negative_result": r.negative_result,
             "similarity": round(cosine_similarity(query_vector, v), 6),
             "text": r.text[:200]}
            for r, v in zip(records, vectors)],
    }


__all__ = [
    "Embedder", "EmbedderUnavailable", "HashingEmbedder", "IndexCorrupted",
    "MemoryRecord", "MemorySearchError", "VoyageEmbedder", "clear_index",
    "cosine_similarity", "debug_index", "embed_texts", "get_embedder",
    "index_size", "is_negative_result", "load_records", "reset_embedder_cache",
    "search", "searchable_text",
]
