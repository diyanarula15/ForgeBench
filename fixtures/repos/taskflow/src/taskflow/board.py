"""Board management service coordinating tasks, transitions, and audit entries."""

from __future__ import annotations

from taskflow.models import AuditEntry, TaskItem, TaskStatus
from taskflow.rules import can_transition, filter_tasks


class ValidationError(Exception):
    """Raised when task creation or update input is invalid."""


class TransitionError(Exception):
    """Raised when a workflow state transition violates policy."""


class BoardService:
    """In-memory project board with workflow transitions."""

    def __init__(self) -> None:
        self._tasks: dict[str, TaskItem] = {}
        self._audit: list[AuditEntry] = []
        self._counter = 0

    def create_task(
        self,
        title: str,
        owner: str,
        *,
        priority: int = 2,
        blocked_by: list[str] | None = None,
        tags: list[str] | None = None,
    ) -> TaskItem:
        clean_title = title.strip()
        clean_owner = owner.strip()
        if not clean_title:
            raise ValidationError("Task title must not be empty")
        if not clean_owner:
            raise ValidationError("Task owner must not be empty")
        if priority < 1 or priority > 5:
            raise ValidationError("Priority must be between 1 and 5")

        deps = list(blocked_by or [])
        for dep_id in deps:
            if dep_id not in self._tasks:
                raise ValidationError(f"Unknown dependency task: {dep_id}")

        self._counter += 1
        task_id = f"TASK-{self._counter:04d}"
        item = TaskItem(
            task_id=task_id,
            title=clean_title,
            owner=clean_owner,
            priority=priority,
            blocked_by=deps,
            tags=list(tags or []),
        )
        self._tasks[task_id] = item
        return item

    def get_task(self, task_id: str) -> TaskItem:
        if task_id not in self._tasks:
            raise ValidationError(f"Unknown task: {task_id}")
        return self._tasks[task_id]

    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        item = self.get_task(task_id)
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        previous = item.status
        item.status = target
        self._audit.append(
            AuditEntry(task_id=task_id, actor=actor, from_status=previous, to_status=target, note=note)
        )
        return item

    def list_tasks(
        self,
        *,
        status: TaskStatus | None = None,
        owner: str | None = None,
        tag: str | None = None,
    ) -> list[TaskItem]:
        return filter_tasks(list(self._tasks.values()), status=status, owner=owner, tag=tag)

    def audit_log(self, task_id: str | None = None) -> list[AuditEntry]:
        if task_id is None:
            return list(self._audit)
        return [entry for entry in self._audit if entry.task_id == task_id]
