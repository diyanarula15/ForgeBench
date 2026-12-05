"""Task workflow domain entities."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum


class TaskStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    IN_REVIEW = "in_review"
    DONE = "done"
    ARCHIVED = "archived"


@dataclass
class TaskItem:
    task_id: str
    title: str
    owner: str
    status: TaskStatus = TaskStatus.TODO
    priority: int = 2
    blocked_by: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class AuditEntry:
    task_id: str
    actor: str
    from_status: TaskStatus
    to_status: TaskStatus
    note: str = ""
