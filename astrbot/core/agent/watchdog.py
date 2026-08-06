"""Bounded watchdog for Agent run observability and resource governance."""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Watchdog:
    """Track timing and resource metrics across one Agent run."""

    run_id: str = ""
    created_at: float = field(default_factory=time.monotonic)
    deadline_at: float = 0.0

    first_token_at: float = 0.0
    model_total_s: float = 0.0
    chunk_count: int = 0
    last_chunk_at: float = 0.0

    tool_count: int = 0
    tool_total_s: float = 0.0
    tool_max_s: float = 0.0

    queue_wait_s: float = 0.0
    lock_wait_s: float = 0.0

    finished_at: float = 0.0
    final_status: str = ""
    aborted: bool = False

    last_activity_at: float = field(default_factory=time.monotonic)

    def touch(self) -> None:
        self.last_activity_at = time.monotonic()

    def record_first_token(self) -> None:
        if self.first_token_at == 0.0:
            self.first_token_at = time.monotonic()

    def record_chunk(self) -> None:
        self.chunk_count += 1
        self.last_chunk_at = time.monotonic()
        self.touch()

    def record_tool_start(self) -> float:
        self.tool_count += 1
        self.touch()
        return time.monotonic()

    def record_tool_end(self, started_at: float) -> None:
        elapsed = time.monotonic() - started_at
        self.tool_total_s += elapsed
        self.tool_max_s = max(self.tool_max_s, elapsed)
        self.touch()

    def record_queue_wait(self, seconds: float) -> None:
        self.queue_wait_s += seconds

    def record_lock_wait(self, seconds: float) -> None:
        self.lock_wait_s += seconds

    def finish(self, status: str) -> None:
        self.finished_at = time.monotonic()
        self.final_status = status
        self.model_total_s = self.finished_at - self.created_at

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self.created_at

    @property
    def is_expired(self) -> bool:
        if self.deadline_at <= 0.0:
            return False
        return time.monotonic() >= self.deadline_at

    def is_stalled(self, idle_timeout: float = 30.0) -> bool:
        return time.monotonic() - self.last_activity_at > idle_timeout

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "elapsed_s": round(self.elapsed_s, 3),
            "first_token_s": (
                round(self.first_token_at - self.created_at, 3)
                if self.first_token_at > 0 else None
            ),
            "model_total_s": round(self.model_total_s, 3),
            "chunk_count": self.chunk_count,
            "tool_count": self.tool_count,
            "tool_total_s": round(self.tool_total_s, 3),
            "tool_max_s": round(self.tool_max_s, 3),
            "queue_wait_s": round(self.queue_wait_s, 3),
            "lock_wait_s": round(self.lock_wait_s, 3),
            "final_status": self.final_status,
            "aborted": self.aborted,
            "expired": self.is_expired,
        }
