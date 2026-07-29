"""SAGE domain-pack contract (platform-split Phase 2, plan §5.3).

A domain pack is expertise loaded into SAGE Core, not an agent platform:
markdown a plugin contributes (terminology, approved procedures, safety
constraints, interpretation guidance, known failure modes) that the gateway
composes into the role prompt's *instruction* half — after the role's own
rules, before the fenced untrusted context.  Packs ride the same trust
boundary as the role prompt itself: installing a plugin is an operator act,
and pack content is versioned and covered by the recorded prompt hash so a
changed pack is visible in every ModelRun's provenance.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class SagePack:
    #: Pack identifier, unique across plugins (e.g. "geometry").
    name: str
    version: str
    #: Markdown appended to role prompts under a labeled heading.
    content: str
    #: Role values (e.g. {"planner", "designer"}) this pack applies to;
    #: None means every role.
    roles: frozenset[str] | None = None

    def applies_to(self, role_value: str) -> bool:
        return self.roles is None or role_value in self.roles
