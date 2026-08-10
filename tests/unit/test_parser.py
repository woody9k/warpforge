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


# --- power-tower / oversized-magnitude denial of service -----------------
#
# ``**`` and numeric literals are allowlisted and only the *source length* is
# capped, so a short, allowlist-clean expression can still force SymPy to
# materialize an astronomically large integer and hang the parsing process.
# These are the untrusted-input denial of service the magnitude guard closes.

@pytest.mark.parametrize("payload", [
    "9**9**9",                 # ~370-million-digit integer
    "2**2**2**2**2**2",        # power tower
    "9**9**8",
    "(-9)**9**9",              # negative rational base
    "2**-100000",              # huge denominator via negative exponent
    "(1/2)**-100000",          # reciprocal of a sub-unit base
    "10**10000",               # single large explicit exponent
    "r + 9**9**9",             # tower buried in a sum
    "9**9**9 > 0",             # tower inside an assumption comparison
    "x**(9**9**9)",            # symbolic base still materializes the exponent
    "10**5000 * 10**5000 * 10**5000",   # product of capped powers over the cap
    "(" + "9**999*" * 2857 + "9)",  # ~20k-char product, bounded without materializing
])
def test_rejects_oversized_integer_magnitude(payload):
    # Must raise quickly rather than hang; a wall-clock ceiling is the point.
    with pytest.raises(RestrictedParseError):
        parse_expression(payload, SYMS)


@pytest.mark.parametrize("payload", [
    "2**10",
    "10**100",              # a 101-digit integer is fine
    "10**5000",             # right up against the magnitude cap, still allowed
    "sin(x)**2 + cos(x)**2",
    "Rational(1, 2)",
    "pi*r**2",
    "sqrt(2)",
    "2**2**2**2",           # 65536 — a legitimate small tower
    "10**5000 + 10**5000",  # a sum does not multiply, so it stays under the cap
])
def test_allows_reasonable_magnitudes(payload):
    assert parse_expression(payload, SYMS) is not None
