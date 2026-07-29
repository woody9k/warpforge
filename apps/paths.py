"""Runtime data-root resolution (platform-split Phase 3).

Prompts, bundled metric definitions, JSON Schemas, and installer sources are
*files*, not importable modules, and several of them are plugin-owned and
destined for the forge-experiments repository.  Until that move completes
they live at the repository root, so code that reads them must work in two
situations:

* **Source checkout / editable install** (the supported development mode,
  and what the compose image uses): the repo root is the data root.
* **Non-editable wheel install**: the wheel carries importable packages
  only, so the data root must be supplied explicitly via ``FORGE_DATA_ROOT``.

``data_root()`` resolves the override first, then the source-checkout
location.  A caller asking for a directory that does not exist gets a loud,
actionable error instead of a bare ``FileNotFoundError`` five frames deep —
this is the failure that disabled both plugins the first time the platform
was installed from a wheel.
"""

from __future__ import annotations

import os
from pathlib import Path

#: Points at a directory holding prompts/, metrics/, schemas/ and scripts/.
#: Only needed when the platform is installed from a wheel rather than an
#: editable/source checkout.
DATA_ROOT_ENV = "FORGE_DATA_ROOT"


class DataRootMissing(RuntimeError):
    """A required runtime data directory could not be located."""


def data_root() -> Path:
    override = os.environ.get(DATA_ROOT_ENV)
    if override:
        return Path(override)
    # apps/paths.py -> apps/ -> repo root (or site-packages, when installed
    # from a wheel — in which case the directories below will not exist and
    # data_dir() raises with instructions).
    return Path(__file__).resolve().parents[1]


def data_dir(name: str) -> Path:
    """Return the data directory ``name`` under the data root, or fail loud."""
    path = data_root() / name
    if not path.is_dir():
        raise DataRootMissing(
            f"runtime data directory {name!r} not found at {path}. "
            f"The platform is running from a location without its data files "
            f"(a non-editable wheel install). Set {DATA_ROOT_ENV} to a "
            f"checkout of the platform repository, or install it editable "
            f"(pip install -e). See docs/limitations.md P8."
        )
    return path
