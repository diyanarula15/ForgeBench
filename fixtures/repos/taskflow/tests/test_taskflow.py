"""Baseline test suite for taskflow."""

from __future__ import annotations

import pytest

from taskflow.board import BoardService, TransitionError, ValidationError
from taskflow.models import TaskStatus


def test_create_and_filter_tasks() -> None:
    board = BoardService()
    t1 = board.create_task("Write spec", "alice", priority=1, tags=["docs"])
    t2 = board.create_task("Build parser", "bob", priority=2, blocked_by=[t1.task_id], tags=["core"])
    assert len(board.list_tasks()) == 2
    assert [t.task_id for t in board.list_tasks(owner="alice")] == [t1.task_id]
    assert [t.task_id for t in board.list_tasks(tag="core")] == [t2.task_id]


def test_validation_errors() -> None:
    board = BoardService()
    with pytest.raises(ValidationError):
        board.create_task("   ", "alice")
    with pytest.raises(ValidationError):
        board.create_task("Valid", "alice", priority=9)
    with pytest.raises(ValidationError):
        board.create_task("Valid", "alice", blocked_by=["TASK-9999"])


def test_valid_and_invalid_transitions_with_audit() -> None:
    board = BoardService()
    task = board.create_task("Ship v1", "alice")
    board.transition(task.task_id, TaskStatus.IN_PROGRESS, actor="alice", note="starting")
    board.transition(task.task_id, TaskStatus.IN_REVIEW, actor="alice")
    board.transition(task.task_id, TaskStatus.DONE, actor="bob")
    assert board.get_task(task.task_id).status == TaskStatus.DONE
    assert len(board.audit_log(task.task_id)) == 3
    with pytest.raises(TransitionError):
        board.transition(task.task_id, TaskStatus.TODO, actor="alice")
