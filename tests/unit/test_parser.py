"""Security and correctness tests for the restricted expression parser."""

import pytest
import sympy as sp

from forge_sdk.expressions import (
    MAX_EXPRESSION_LENGTH, RestrictedParseError, parse_expression,
)

SYMS = {name: sp.Symbol(name, real=True) for name in ("t", "x", "y", "z", "r", "M", "v")}


def test_parses_valid_expressions():
    e = parse_expression("-(1 - 2*M/r)", SYMS)
    assert sp.simplify(e - (-(1 - 2 * SYMS["M"] / SYMS["r"]))) == 0


def test_parses_functions_and_pi():
    e = parse_expression("sin(x)**2 + cos(x)**2 + pi - pi", SYMS)
    assert sp.simplify(e) == 1


@pytest.mark.parametrize("payload", [
    "__import__('os').system('id')",
    "().__class__.__mro__",
    "open('/etc/passwd')",
    "lambda: 1",
    "x if x else x",
    "[1,2,3]",
    "x.real",
    "exec('1')",
    "eval('1')",
    "globals()",
    "unknown_symbol + 1",
    "x = 1",
    "x; y",
    "'string'",
    "f'{x}'",
])
def test_rejects_hostile_or_unknown_input(payload):
    with pytest.raises(RestrictedParseError):
        parse_expression(payload, SYMS)


def test_rejects_oversized_expression():
    with pytest.raises(RestrictedParseError, match="length"):
        parse_expression("x+" * (MAX_EXPRESSION_LENGTH // 2) + "x", SYMS)


def test_rejects_empty():
    with pytest.raises(RestrictedParseError):
        parse_expression("   ", SYMS)


def test_rejects_non_string():
    with pytest.raises(RestrictedParseError):
        parse_expression(1234, SYMS)  # type: ignore[arg-type]


def test_comparison_allowed_for_assumptions():
    e = parse_expression("r > 2*M", SYMS)
    assert isinstance(e, sp.logic.boolalg.Boolean)
