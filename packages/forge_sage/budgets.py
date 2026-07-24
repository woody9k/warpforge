"""Hard budget accounting for research programs.

Budgets are *hard constraints enforced by the coordinator* (spec §8).  A model
can never override a budget; these pure functions decide affordability and
apply idempotent charges.  Every quantity is cumulative and monotonic — usage
only goes up, and ``charge`` never mutates in place (returns a new usage).
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class BudgetExceeded(RuntimeError):
    """Raised when a charge would exceed a declared limit."""


class BudgetLimits(BaseModel):
    """Ceilings.  ``None`` means unconstrained for that dimension."""

    cpu_core_hours: float | None = None
    gpu_hours: dict[str, float] = Field(default_factory=dict)  # by GPU class
    wall_time_s: float | None = None
    storage_bytes: int | None = None
    model_tokens: int | None = None
    model_cost_usd: float | None = None
    experiment_count: int | None = None
    max_concurrency: int | None = None
    max_single_job_cost_usd: float | None = None
    max_loop_iterations: int | None = None


class BudgetUsage(BaseModel):
    """Cumulative consumption; mirrors the dimensions of :class:`BudgetLimits`."""

    cpu_core_hours: float = 0.0
    gpu_hours: dict[str, float] = Field(default_factory=dict)
    wall_time_s: float = 0.0
    storage_bytes: int = 0
    model_tokens: int = 0
    model_cost_usd: float = 0.0
    experiment_count: int = 0
    loop_iterations: int = 0


class Budget(BaseModel):
    limits: BudgetLimits = Field(default_factory=BudgetLimits)
    usage: BudgetUsage = Field(default_factory=BudgetUsage)


def _over(limit: float | int | None, used: float | int) -> bool:
    return limit is not None and used > limit


def exceeded(budget: Budget) -> list[str]:
    """Return the names of every limit currently exceeded (empty == within)."""

    lim, use = budget.limits, budget.usage
    breaches: list[str] = []
    if _over(lim.cpu_core_hours, use.cpu_core_hours):
        breaches.append("cpu_core_hours")
    if _over(lim.wall_time_s, use.wall_time_s):
        breaches.append("wall_time_s")
    if _over(lim.storage_bytes, use.storage_bytes):
        breaches.append("storage_bytes")
    if _over(lim.model_tokens, use.model_tokens):
        breaches.append("model_tokens")
    if _over(lim.model_cost_usd, use.model_cost_usd):
        breaches.append("model_cost_usd")
    if _over(lim.experiment_count, use.experiment_count):
        breaches.append("experiment_count")
    if _over(lim.max_loop_iterations, use.loop_iterations):
        breaches.append("max_loop_iterations")
    for gpu_class, used in use.gpu_hours.items():
        if _over(lim.gpu_hours.get(gpu_class), used):
            breaches.append(f"gpu_hours[{gpu_class}]")
    return breaches


def can_afford(
    budget: Budget,
    *,
    cpu_core_hours: float = 0.0,
    model_tokens: int = 0,
    model_cost_usd: float = 0.0,
    experiments: int = 0,
    single_job_cost_usd: float = 0.0,
) -> bool:
    """True if applying the given deltas would stay within every limit."""

    lim, use = budget.limits, budget.usage
    if _over(lim.max_single_job_cost_usd, single_job_cost_usd):
        return False
    if _over(lim.cpu_core_hours, use.cpu_core_hours + cpu_core_hours):
        return False
    if _over(lim.model_tokens, use.model_tokens + model_tokens):
        return False
    if _over(lim.model_cost_usd, use.model_cost_usd + model_cost_usd):
        return False
    if _over(lim.experiment_count, use.experiment_count + experiments):
        return False
    return True


def charge(
    budget: Budget,
    *,
    cpu_core_hours: float = 0.0,
    model_tokens: int = 0,
    model_cost_usd: float = 0.0,
    experiments: int = 0,
    loop_iterations: int = 0,
    single_job_cost_usd: float = 0.0,
) -> Budget:
    """Return a new :class:`Budget` with the deltas applied.

    Raises :class:`BudgetExceeded` if the charge would breach a limit — the
    caller must have reconciled/checked first.  Enforcing here as well means a
    coordinator bug fails loud rather than silently overspending.
    """

    if not can_afford(
        budget,
        cpu_core_hours=cpu_core_hours,
        model_tokens=model_tokens,
        model_cost_usd=model_cost_usd,
        experiments=experiments,
        single_job_cost_usd=single_job_cost_usd,
    ):
        raise BudgetExceeded("charge would exceed a declared budget limit")
    use = budget.usage
    new_usage = use.model_copy(
        update={
            "cpu_core_hours": use.cpu_core_hours + cpu_core_hours,
            "model_tokens": use.model_tokens + model_tokens,
            "model_cost_usd": use.model_cost_usd + model_cost_usd,
            "experiment_count": use.experiment_count + experiments,
            "loop_iterations": use.loop_iterations + loop_iterations,
        }
    )
    return budget.model_copy(update={"usage": new_usage})
