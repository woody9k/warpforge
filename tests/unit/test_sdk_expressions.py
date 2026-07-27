"""Relocation tests for the restricted parser (platform-split D3).

The parser's behavior suite lives in test_parser.py and still imports the
forge_metrics.parser compat path, so the shim stays exercised.  These tests
pin the relocation itself.
"""

from __future__ import annotations

import subprocess
import sys


def test_compat_shim_reexports_identical_objects():
    import forge_metrics.parser as shim
    import forge_sdk.expressions as sdk

    assert shim.parse_expression is sdk.parse_expression
    assert shim.RestrictedParseError is sdk.RestrictedParseError
    assert shim.ALLOWED_FUNCTIONS is sdk.ALLOWED_FUNCTIONS
    assert shim.ALLOWED_CONSTANTS is sdk.ALLOWED_CONSTANTS
    assert shim.MAX_EXPRESSION_LENGTH == sdk.MAX_EXPRESSION_LENGTH


def test_importing_forge_sdk_does_not_import_sympy():
    """Plugins that don't parse expressions must not pay for SymPy: only
    forge_sdk.expressions may pull it in, never `import forge_sdk` itself."""
    code = ("import sys; import forge_sdk; "
            "sys.exit(1 if 'sympy' in sys.modules else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True)
    assert proc.returncode == 0, "import forge_sdk pulled in sympy"
