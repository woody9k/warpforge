"""The skeptic veto gate must rank severity over *all* findings.

Reading only ``findings[0]`` let a ``veto`` finding a model happened to list
second slip past the veto gate — one of SAGE's two governance gates — while
the quorum path (``routing._project_skeptic``) correctly took the max. A
single-skeptic run and a quorum'd one disagreed about the identical output.
"""

from __future__ import annotations

from apps.coordinator.sage_runtime import _skeptic_critique_fields


def test_veto_is_caught_when_it_is_not_the_first_finding():
    out = {
        "verdict": "concerns",
        "findings": [
            {"category": "resolution", "statement": "minor", "severity": "minor"},
            {"category": "proxy_exploit", "statement": "FATAL: proxy exploited",
             "severity": "veto"},
        ],
    }
    fields = _skeptic_critique_fields(out)
    assert fields["severity"] == "veto"
    # The recorded critique names the finding that actually mattered.
    assert fields["statement"] == "FATAL: proxy exploited"
    assert fields["critique_type"] == "proxy_exploit"


def test_verdict_veto_vetoes_even_with_no_findings():
    assert _skeptic_critique_fields(
        {"verdict": "veto", "findings": []})["severity"] == "veto"


def test_severity_is_casefolded():
    # An unconstrained local model answering "Veto" still vetoes.
    assert _skeptic_critique_fields(
        {"verdict": "Veto", "findings": []})["severity"] == "veto"
    assert _skeptic_critique_fields(
        {"verdict": "concerns",
         "findings": [{"category": "x", "statement": "s",
                       "severity": "VETO"}]})["severity"] == "veto"


def test_worst_of_several_non_veto_findings_wins():
    out = {
        "verdict": "concerns",
        "findings": [
            {"category": "a", "statement": "s", "severity": "minor"},
            {"category": "b", "statement": "t", "severity": "major"},
        ],
    }
    assert _skeptic_critique_fields(out)["severity"] == "major"


def test_clear_verdict_with_no_findings_is_none():
    assert _skeptic_critique_fields(
        {"verdict": "clear", "findings": []})["severity"] == "none"
