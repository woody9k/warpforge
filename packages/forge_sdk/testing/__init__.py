"""Plugin conformance harness.

One command tells a plugin author whether their plugin satisfies the Forge
contract:

    python -m forge_sdk.testing --all           # every installed plugin
    python -m forge_sdk.testing my-plugin       # one, by manifest id

The checks are deliberately about the *contract*, not the science: does the
manifest validate, does registration succeed in isolation, are contributions
well formed, does the plugin withdraw cleanly when disabled.  A plugin's own
tests remain responsible for whether its physics is right.

Every check reports one of three outcomes, and the distinction matters:

* **fail** — the contract is broken; the platform will disable this plugin or
  behave unpredictably.
* **warn** — allowed but likely a mistake (no contributions at all, an
  unpinned compatibility range).
* **pass**.

Exit status is non-zero only for failures, so warnings can be adopted
gradually without blocking a plugin's CI.
"""

from forge_sdk.testing.conformance import (
    CheckResult,
    ConformanceReport,
    check_plugin,
    check_installed,
)

__all__ = ["CheckResult", "ConformanceReport", "check_plugin", "check_installed"]
