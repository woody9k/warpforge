"""The restricted parser is a platform security boundary (platform-split D3).

Its behavior suite is test_parser.py.  This file pins the packaging
property: the parser ships in the SDK, and importing the SDK does not drag
SymPy into a plugin that never parses an expression.
"""

from __future__ import annotations

import subprocess
import sys


def test_importing_forge_sdk_does_not_import_sympy():
    """Plugins that don't parse expressions must not pay for SymPy: only
    forge_sdk.expressions may pull it in, never `import forge_sdk` itself."""
    code = ("import sys; import forge_sdk; "
            "sys.exit(1 if 'sympy' in sys.modules else 0)")
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True)
    assert proc.returncode == 0, "import forge_sdk pulled in sympy"
