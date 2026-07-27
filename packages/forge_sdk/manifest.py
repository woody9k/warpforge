"""Forge plugin manifest.

The manifest is the plugin contract's data half: a validated declaration of
identity, compatibility, dependencies, and provided capabilities.  The code
half — what a plugin actually contributes (routers, tools, pipeline stages,
selftest suites, UI views) — is registered through
``forge_sdk.registry.PluginRegistry`` from the plugin's ``register`` hook.

Deliberately small: fields exist only once something consumes them.  New
extension categories (SAGE tools, selftest suites, UI views, …) add their
typed declarations here as the corresponding registry hooks land — see
docs/platform-split-plan.md §5.2 for the target field set.
"""

from __future__ import annotations

import re

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, Field, field_validator

_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")


class CapabilityDecl(BaseModel):
    """A named, versioned API surface this plugin provides for other plugins
    (e.g. the geometry capability API that matter consumes)."""

    name: str
    version: int = 1

    @field_validator("name")
    @classmethod
    def _check_name(cls, v: str) -> str:
        if not _ID_PATTERN.match(v):
            raise ValueError(f"capability name must match {_ID_PATTERN.pattern}, got {v!r}")
        return v


class PluginManifest(BaseModel):
    id: str
    display_name: str
    version: str
    description: str = ""
    owner: str = ""
    #: PEP 440 specifier set the platform version must satisfy, e.g.
    #: ">=0.4,<0.5".  Empty string means no constraint.
    compatible_forge: str = ""
    #: Plugin ids that must be registered and active for this plugin to run.
    requires: list[str] = Field(default_factory=list)
    optional_requires: list[str] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list)
    capabilities: list[CapabilityDecl] = Field(default_factory=list)
    #: Human-readable safety invariants the plugin promises to keep (e.g. the
    #: matter campaign endpoint stays 501-gated).  Declarative and auditable;
    #: enforcement lives in the plugin's own tests and Forge policy.
    safety_policies: list[str] = Field(default_factory=list)
    config_schema: dict | None = None

    @field_validator("id")
    @classmethod
    def _check_id(cls, v: str) -> str:
        if not _ID_PATTERN.match(v):
            raise ValueError(f"plugin id must match {_ID_PATTERN.pattern}, got {v!r}")
        return v

    @field_validator("version")
    @classmethod
    def _check_version(cls, v: str) -> str:
        try:
            Version(v)
        except InvalidVersion as exc:
            raise ValueError(f"plugin version {v!r} is not PEP 440: {exc}") from exc
        return v

    @field_validator("compatible_forge")
    @classmethod
    def _check_specifier(cls, v: str) -> str:
        if v:
            try:
                SpecifierSet(v)
            except InvalidSpecifier as exc:
                raise ValueError(
                    f"compatible_forge {v!r} is not a PEP 440 specifier set: {exc}"
                ) from exc
        return v

    def is_compatible_with(self, forge_version: str) -> bool:
        if not self.compatible_forge:
            return True
        # prereleases=True so a dev/rc platform build still matches its range
        return SpecifierSet(self.compatible_forge).contains(
            Version(forge_version), prereleases=True
        )
