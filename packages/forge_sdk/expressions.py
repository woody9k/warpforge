"""Restricted symbolic expression parser.

Moved verbatim from ``forge_metrics.parser`` (platform-split Phase 2, D3):
the parser is a security boundary shared by the geometry and matter domains,
so it lives in the SDK under platform review rather than in either plugin.
``forge_metrics.parser`` remains a compat re-export until Phase 5.

Requires SymPy, which the platform core otherwise does not — import
``forge_sdk.expressions`` only from code that needs expression parsing
(``import forge_sdk`` alone must never pull in SymPy; tested).

Domain definition files are untrusted input.  This module is the only place
where strings from those files become SymPy expressions, and it enforces:

* a token-level allowlist (checked with Python's ``tokenize`` before SymPy
  ever sees the string) — attribute access, subscripts, assignments, lambdas,
  string literals, and every name outside the declared symbol set are
  rejected;
* an expression size limit;
* a restricted SymPy parse namespace (no implicit multiplication, empty
  global namespace, allowlisted functions only).

SymPy's ``parse_expr`` ultimately calls ``eval`` on a transformed token
stream, so the pre-tokenization filter is the load-bearing defense: by the
time ``parse_expr`` runs, the string can only contain allowlisted names,
numeric literals, arithmetic operators, parentheses, and commas.
"""

from __future__ import annotations

import io
import token as tk
import tokenize

import sympy as sp
from sympy.parsing.sympy_parser import parse_expr, standard_transformations

MAX_EXPRESSION_LENGTH = 20_000

#: Refuse an expression whose *evaluation* would materialize a rational whose
#: numerator or denominator exceeds this many bits (~6000 decimal digits) —
#: comfortably above any real metric constant, and far below the tens of
#: millions of digits an integer power-tower like ``9**9**9`` demands.
#:
#: The token allowlist permits ``**`` and numeric literals, and
#: ``MAX_EXPRESSION_LENGTH`` bounds only the *source* string, not the computed
#: value.  So a seven-character expression (``9**9**9``) that passes every
#: token check makes SymPy eagerly build a ~370-million-digit integer, pinning
#: CPU and memory — a denial of service on any worker that parses a hostile
#: metric/config file.  This cap closes that hole by bounding the result
#: *before* it is ever materialized.
MAX_EVAL_RESULT_BITS = 20_000

#: Functions metric authors may use.  Extending this list is a reviewed change.
ALLOWED_FUNCTIONS: dict[str, sp.Function] = {
    "sin": sp.sin, "cos": sp.cos, "tan": sp.tan,
    "asin": sp.asin, "acos": sp.acos, "atan": sp.atan, "atan2": sp.atan2,
    "sinh": sp.sinh, "cosh": sp.cosh, "tanh": sp.tanh,
    "exp": sp.exp, "log": sp.log, "sqrt": sp.sqrt,
    "Abs": sp.Abs, "abs": sp.Abs, "sign": sp.sign,
    "Min": sp.Min, "Max": sp.Max,
    "Rational": sp.Rational,
}

ALLOWED_CONSTANTS: dict[str, sp.Expr] = {
    "pi": sp.pi,
}

#: Operator tokens permitted in expressions (comparisons included so the same
#: parser can read assumption strings like "R > 0").
_ALLOWED_OPS = {
    "+", "-", "*", "/", "**", "(", ")", ",",
    "<", ">", "<=", ">=",
}

_ALLOWED_TOKEN_TYPES = {
    tk.NUMBER, tk.NEWLINE, tk.NL, tk.ENDMARKER, tk.ENCODING, tk.INDENT, tk.DEDENT,
}


class RestrictedParseError(ValueError):
    """Raised when an expression violates the restricted grammar."""


def _validate_tokens(text: str, allowed_names: set[str]) -> None:
    try:
        tokens = list(tokenize.generate_tokens(io.StringIO(text).readline))
    except tokenize.TokenError as exc:
        raise RestrictedParseError(f"untokenizable expression: {exc}") from exc

    for t in tokens:
        if t.type == tk.NAME:
            if t.string not in allowed_names:
                raise RestrictedParseError(
                    f"name {t.string!r} is not an allowed symbol, parameter, or function"
                )
        elif t.type == tk.OP:
            if t.string not in _ALLOWED_OPS:
                raise RestrictedParseError(f"operator {t.string!r} is not allowed")
        elif t.type in _ALLOWED_TOKEN_TYPES:
            continue
        else:
            raise RestrictedParseError(
                f"token {tokenize.tok_name[t.type]} ({t.string!r}) is not allowed"
            )


def _too_large() -> None:
    raise RestrictedParseError(
        "expression would evaluate to an impractically large number "
        "(exceeds the magnitude limit)")


def _log2_magnitude(node: sp.Expr) -> float | None:
    """Upper bound on ``log2(|value|)`` for a subtree that reduces to a
    concrete rational, or ``None`` when it does not — a symbol, an irrational
    constant, a float, or a power with a non-integer exponent, none of which
    can materialize a giant integer/rational.

    Raises ``RestrictedParseError`` as soon as a power would exceed
    ``MAX_EVAL_RESULT_BITS``, *before* the oversized value is computed.  The
    exponent of a power is only turned into a Python ``int`` once its own
    magnitude is known to be under 2**63, so an exponent that is itself a tower
    (``9**9**9``) is refused during the recursion rather than materialized.
    """
    if isinstance(node, sp.Pow):
        # Compute the exponent's bound first: even a symbolic base
        # (``x**(9**9**9)``) still materializes the integer *exponent* at
        # evaluation, so a tower buried there must be refused during this
        # recursion regardless of the base.
        exp_bits = _log2_magnitude(node.exp)
        base_bits = _log2_magnitude(node.base)
        if base_bits is None or exp_bits is None:
            return None                                # symbolic/irrational operand
        if base_bits <= 0.0:
            return 0.0                                 # |base| in {0, 1}
        if exp_bits > 63.0:
            _too_large()                               # |exp| > 2**63, |base| > 1
        # |exp| < 2**63 now, so materializing it is safe and cheap.  Use the
        # concrete value (not the fuzzy ``is_integer``, which returns None or
        # raises PolynomialError on deep towers) to decide integer-ness.
        exp_val = node.exp.doit()
        if not getattr(exp_val, "is_Integer", False):
            return None                                # root / non-integer power
        magnitude = abs(int(exp_val)) * base_bits
        if magnitude > MAX_EVAL_RESULT_BITS:
            _too_large()
        return magnitude
    if isinstance(node, sp.Mul):
        # log2 of a product is the sum of its factors' log2 magnitudes.
        # Bounding it here refuses an oversized coefficient (a long product of
        # capped powers) without ever materializing the product, and keeps a
        # product consistent with the single power of the same value.
        total, seen_number = 0.0, False
        for arg in node.args:
            bits = _log2_magnitude(arg)
            if bits is not None:
                total += bits
                seen_number = True
        if total > MAX_EVAL_RESULT_BITS:
            _too_large()
        return total if seen_number else None
    if isinstance(node, sp.Add):
        # A sum's magnitude is that of its largest term (plus a lower-order
        # carry), so it cannot blow up beyond a term the recursion has already
        # bounded — no separate refusal, and nothing is materialized.
        mags = [b for b in (_log2_magnitude(a) for a in node.args)
                if b is not None]
        return max(mags) if mags else None
    # An atomic node (or a function call): recurse so a tower buried in an
    # argument is still caught, then report a concrete rational leaf's own
    # magnitude.  Mul/Add are handled above, so ``abs(node)`` here only ever
    # touches an atomic number — never a product it would have to materialize.
    for arg in node.args:
        _log2_magnitude(arg)
    if node.is_number and node.is_rational:
        value = abs(node)
        if value == 0 or value == 1:
            return 0.0
        # Conservative upper bound on |log2(p/q)|: it never exceeds the bit
        # length of the larger of numerator and denominator.
        p, q = sp.fraction(value)
        return float(max(int(p).bit_length(), int(q).bit_length()))
    return None


#: ``evaluate=False`` lowers operators to explicit constructor calls
#: (``a**b`` → ``Pow(a, b)``, ``a+b`` → ``Add(...)``, a comparison → a
#: relational), so the structural parse needs those names in scope even though
#: the evaluating parse does not.  The text has already passed the token
#: allowlist by the time this is used, so a permissive *structural* namespace
#: is safe: nothing is evaluated here.
_GUARD_GLOBALS = {
    n: getattr(sp, n) for n in (
        "Integer", "Float", "Rational", "Pow", "Add", "Mul", "Symbol",
        "StrictLessThan", "StrictGreaterThan", "LessThan", "GreaterThan",
        "Lt", "Gt", "Le", "Ge",
    )
}


def _guard_eval_magnitude(text: str, local_dict: dict) -> None:
    """Reject an expression whose evaluation would materialize an oversized
    number, parsing once with ``evaluate=False`` (cheap — no arithmetic runs)
    to inspect the power structure before the real evaluating parse."""
    try:
        tree = parse_expr(text, local_dict=local_dict, global_dict=_GUARD_GLOBALS,
                          transformations=standard_transformations, evaluate=False)
    except Exception:
        return  # structural parse failed; the real parse below raises cleanly
    try:
        _log2_magnitude(tree)
    except RestrictedParseError:
        raise
    except Exception as exc:
        # Fail closed: if the magnitude of a power cannot be bounded, refuse it
        # rather than hand it to the evaluating parse that this guard protects.
        raise RestrictedParseError(
            "could not bound the magnitude of this expression") from exc


def parse_expression(
    text: str,
    symbols: dict[str, sp.Symbol],
) -> sp.Expr:
    """Parse ``text`` into a SymPy expression using only declared ``symbols``
    plus the function/constant allowlists.  Raises ``RestrictedParseError``
    on any violation."""
    if not isinstance(text, str):
        raise RestrictedParseError(f"expression must be a string, got {type(text).__name__}")
    if len(text) > MAX_EXPRESSION_LENGTH:
        raise RestrictedParseError(
            f"expression length {len(text)} exceeds limit {MAX_EXPRESSION_LENGTH}"
        )
    if not text.strip():
        raise RestrictedParseError("empty expression")

    allowed_names = set(symbols) | set(ALLOWED_FUNCTIONS) | set(ALLOWED_CONSTANTS)
    _validate_tokens(text, allowed_names)

    local_dict: dict[str, object] = {**ALLOWED_FUNCTIONS, **ALLOWED_CONSTANTS, **symbols}
    global_dict = {"Integer": sp.Integer, "Float": sp.Float, "Rational": sp.Rational}

    # Bound the magnitude of the *evaluated* result before the evaluating parse
    # runs.  The token allowlist permits ``**`` and numeric literals, so a
    # short, allowlist-clean power tower (``9**9**9``) would otherwise make the
    # parse below materialize an astronomically large integer and hang.
    _guard_eval_magnitude(text, local_dict)

    try:
        # parse_expr's number transformation emits Integer(...)/Float(...)
        # constructor calls; those names must resolve in the eval namespace.
        expr = parse_expr(
            text,
            local_dict=local_dict,
            global_dict=global_dict,
            transformations=standard_transformations,
            evaluate=True,
        )
    except RecursionError as exc:
        raise RestrictedParseError("expression exceeds recursion limits") from exc
    except Exception as exc:  # sympy raises many exception types on bad input
        raise RestrictedParseError(f"failed to parse expression: {exc}") from exc

    if not isinstance(expr, (sp.Expr, sp.logic.boolalg.Boolean)):
        raise RestrictedParseError(f"expression parsed to unsupported object {type(expr)}")
    return expr
