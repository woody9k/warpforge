"""Versioned role-prompt metadata.

Prompts are repository files (spec §17: "Prompts are versioned repository
files").  This module holds the pure model for a prompt template and computes
its content hash; the coordinator loads the file bytes and builds the template
so that the exact prompt path and hash are recorded on every ModelRun.  Keeping
the loader in the app layer keeps this package free of filesystem assumptions.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from forge_domain.entities import content_hash
from forge_sage.policies import Role


class PromptTemplate(BaseModel):
    name: str
    role: Role
    path: str  # repo-relative, e.g. "prompts/sage/planner.md"
    version: str
    content_hash: str = ""

    def compute_hash(self, content: str) -> str:
        return content_hash({"path": self.path, "version": self.version, "content": content})


#: Canonical prompt file for each role (architecture spec §13 prompts list).
ROLE_PROMPT_PATHS: dict[Role, str] = {
    Role.PLANNER: "prompts/sage/planner.md",
    Role.DESIGNER: "prompts/sage/designer.md",
    Role.ANALYST: "prompts/sage/analyst.md",
    Role.SKEPTIC: "prompts/sage/skeptic.md",
    Role.MANAGER: "prompts/sage/manager.md",
    Role.ARCHIVIST: "prompts/sage/archivist.md",
}


def build_prompt_template(role: Role, content: str, version: str = "1") -> PromptTemplate:
    """Construct a template for ``role`` and pin its content hash."""

    tmpl = PromptTemplate(
        name=f"sage-{role.value}",
        role=role,
        path=ROLE_PROMPT_PATHS[role],
        version=version,
    )
    return tmpl.model_copy(update={"content_hash": tmpl.compute_hash(content)})
