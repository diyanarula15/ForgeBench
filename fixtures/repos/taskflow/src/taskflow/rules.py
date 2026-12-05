"""Allowed workflow transitions and task filtering helpers."""

from __future__ import annotations

from taskflow.models import TaskItem, TaskStatus

ALLOWED_TRANSITIONS: dict[TaskStatus, frozenset[TaskStatus]] = {
    TaskStatus.TODO: frozenset({TaskStatus.IN_PROGRESS, TaskStatus.ARCHIVED}),
    TaskStatus.IN_PROGRESS: frozenset({TaskStatus.IN_REVIEW, TaskStatus.TODO, TaskStatus.ARCHIVED}),
    TaskStatus.IN_REVIEW: frozenset({TaskStatus.DONE, TaskStatus.IN_PROGRESS}),
    TaskStatus.DONE: frozenset({TaskStatus.ARCHIVED}),
    TaskStatus.ARCHIVED: frozenset(),
}


def can_transition(current: TaskStatus, target: TaskStatus) -> bool:
    return target in ALLOWED_TRANSITIONS[current]


def filter_tasks(
    tasks: list[TaskItem],
    *,
    status: TaskStatus | None = None,
    owner: str | None = None,
    tag: str | None = None,
) -> list[TaskItem]:
    result = tasks
    if status is not None:
        result = [item for item in result if item.status == status]
    if owner is not None:
        result = [item for item in result if item.owner == owner]
    if tag is not None:
        result = [item for item in result if tag in item.tags]
    return result
