"""Budgets are counted, not felt (W5 metric scaffolding)."""

from __future__ import annotations

from dataclasses import dataclass, field


class BudgetExceeded(RuntimeError):
    """The current plan's budget is exhausted; stop instead of guessing."""


@dataclass
class Budget:
    max_calls: int | None = None
    max_seconds: float | None = None
    calls: int = 0
    seconds: float = 0.0
    tags: list[str] = field(default_factory=list)

    def consume(self, seconds: float, *, tag: str = "") -> None:
        self.calls += 1
        self.seconds += max(0.0, float(seconds))
        if tag:
            self.tags.append(tag)
        if self.max_calls is not None and self.calls > self.max_calls:
            raise BudgetExceeded(f"调用预算耗尽：{self.calls}/{self.max_calls}")
        if self.max_seconds is not None and self.seconds > self.max_seconds:
            raise BudgetExceeded(f"时间预算耗尽：{self.seconds:.1f}/{self.max_seconds:.1f} s")

    def snapshot(self) -> dict:
        return {
            "max_calls": self.max_calls,
            "max_seconds": self.max_seconds,
            "calls": self.calls,
            "seconds": round(self.seconds, 3),
            "tags": list(self.tags),
        }
