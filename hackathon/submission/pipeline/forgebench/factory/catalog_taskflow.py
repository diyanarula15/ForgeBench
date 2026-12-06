"""Recorded deterministic task blueprints grounded in fixtures/repos/taskflow."""

from __future__ import annotations

from pathlib import Path

from forgebench.domain.models import (
    ConstraintSpec,
    DifficultyEstimate,
    InvariantSpec,
    RequirementSpec,
    TaskCategory,
    TaskContract,
)
from forgebench.quality.diff import build_unified_diff


def _replace_snippet(snapshot_dir: Path, rel_path: str, old: str, new: str) -> str:
    before = (snapshot_dir / rel_path).read_text(encoding="utf-8")
    if old not in before:
        raise ValueError(f"Expected snippet not found in {rel_path}")
    return build_unified_diff(rel_path, before, before.replace(old, new, 1))


def _append_to_file(snapshot_dir: Path, rel_path: str, addition: str) -> str:
    before = (snapshot_dir / rel_path).read_text(encoding="utf-8")
    after = before.rstrip() + "\n\n" + addition.lstrip("\n")
    return build_unified_diff(rel_path, before, after)


def build_taskflow_blueprint(
    opportunity_id: str,
    *,
    snapshot_dir: Path,
    base_commit: str,
    policy_hash: str,
) -> dict[str, object] | None:
    if opportunity_id == "taskflow-dependency-blocker-guard":
        return _blocker_guard(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-tag-normalization-validation":
        return _tag_normalization(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-transition-bug-repair":
        return _transition_bug(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-board-snapshot-persistence":
        return _board_snapshot(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-priority-sort-api":
        return _priority_sort(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-wip-limit-feature":
        return _wip_limit(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-actor-validation":
        return _actor_validation(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-cycle-check-validation":
        return _cycle_check(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "taskflow-missing-symbol-invalid":
        return _missing_symbol(base_commit, policy_hash)
    if opportunity_id == "taskflow-duplicate-blocker-check":
        return _duplicate_blocker(snapshot_dir, base_commit, policy_hash)
    return None


def _blocker_guard(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="dependency-blocker-guard",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Prevent transitioning a task to DONE while any blocked_by dependency is not DONE",
        allowed_paths=["src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="BoardService.transition raises TransitionError when target is TaskStatus.DONE and any task in item.blocked_by is not in TaskStatus.DONE, without mutating status or audit log.",
                oracle="TransitionError raised, item.status unchanged, audit_log unchanged",
                evidence=["src/taskflow/board.py:BoardService.transition"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="Once all blocked_by dependencies reach TaskStatus.DONE, transitioning the dependent task to DONE succeeds and appends an audit entry.",
                oracle="item.status == TaskStatus.DONE and audit entry recorded",
                evidence=["src/taskflow/board.py:BoardService.transition"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Transitions to non-DONE states and tasks without blockers work as before.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Keep BoardService.transition signature unchanged.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old = """    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        item = self.get_task(task_id)
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        previous = item.status"""
    new_a = """    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        item = self.get_task(task_id)
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        if target == TaskStatus.DONE:
            open_blockers = [
                dep_id for dep_id in item.blocked_by if self.get_task(dep_id).status != TaskStatus.DONE
            ]
            if open_blockers:
                raise TransitionError(
                    f"Task {task_id} is blocked by unfinished dependencies: {', '.join(open_blockers)}"
                )
        previous = item.status"""
    new_b = """    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        item = self.get_task(task_id)
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        if target is TaskStatus.DONE:
            for dep_id in item.blocked_by:
                blocker = self._tasks[dep_id]
                if blocker.status is not TaskStatus.DONE:
                    raise TransitionError(f"Dependency {dep_id} must be DONE before completing {task_id}")
        previous = item.status"""
    qa = '''"""Acceptance tests for dependency-blocker-guard."""

import pytest
from taskflow.board import BoardService, TransitionError
from taskflow.models import TaskStatus


def test_r01_r02_blocker_prevents_done_until_resolved() -> None:
    board = BoardService()
    dep = board.create_task("Dep", "alice")
    child = board.create_task("Child", "bob", blocked_by=[dep.task_id])
    board.transition(child.task_id, TaskStatus.IN_PROGRESS, actor="bob")
    board.transition(child.task_id, TaskStatus.IN_REVIEW, actor="bob")

    before_audit = len(board.audit_log(child.task_id))
    with pytest.raises(TransitionError):
        board.transition(child.task_id, TaskStatus.DONE, actor="alice")
    assert board.get_task(child.task_id).status == TaskStatus.IN_REVIEW
    assert len(board.audit_log(child.task_id)) == before_audit

    board.transition(dep.task_id, TaskStatus.IN_PROGRESS, actor="alice")
    board.transition(dep.task_id, TaskStatus.IN_REVIEW, actor="alice")
    board.transition(dep.task_id, TaskStatus.DONE, actor="bob")

    board.transition(child.task_id, TaskStatus.DONE, actor="alice")
    assert board.get_task(child.task_id).status == TaskStatus.DONE
    assert len(board.audit_log(child.task_id)) == before_audit + 1
'''
    holdout = '''"""Holdout tests for dependency-blocker-guard."""

import pytest
from taskflow.board import BoardService, TransitionError
from taskflow.models import TaskStatus


def test_holdout_multiple_blockers_require_all_done() -> None:
    board = BoardService()
    d1 = board.create_task("D1", "a")
    d2 = board.create_task("D2", "a")
    t = board.create_task("T", "b", blocked_by=[d1.task_id, d2.task_id])
    for x in (d1, t):
        board.transition(x.task_id, TaskStatus.IN_PROGRESS, actor="a")
        board.transition(x.task_id, TaskStatus.IN_REVIEW, actor="a")
    board.transition(d1.task_id, TaskStatus.DONE, actor="b")
    # d2 still TODO -> must still block
    with pytest.raises(TransitionError):
        board.transition(t.task_id, TaskStatus.DONE, actor="b")
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/taskflow/board.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/taskflow/board.py", old, new_b),
        "qa_test_path": "tests/test_generated_blocker_guard.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_blocker_guard.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_blocker_prevents_done_until_resolved"],
            "R02": ["test_r01_r02_blocker_prevents_done_until_resolved"],
            "I01": ["test_r01_r02_blocker_prevents_done_until_resolved"],
            "C01": ["test_r01_r02_blocker_prevents_done_until_resolved"],
        },
        "semantic_mutants": [
            {
                "operator_name": "skip_blocker_check",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Ignore open_blockers check",
                "find": "if open_blockers:",
                "replace": "if False:",
                "witness": "Blocked task transitions to DONE.",
            },
            {
                "operator_name": "wrong_target_state",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Check IN_PROGRESS instead of DONE",
                "find": "if target == TaskStatus.DONE:",
                "replace": "if target == TaskStatus.IN_PROGRESS:",
                "witness": "Blocks IN_PROGRESS instead of DONE.",
            },
            {
                "operator_name": "invert_dep_status",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Block when dep IS DONE",
                "find": "!= TaskStatus.DONE",
                "replace": "== TaskStatus.DONE",
                "witness": "Completed dep blocks child.",
            },
            {
                "operator_name": "always_block_done",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Always block DONE when blockers exist",
                "find": "if self.get_task(dep_id).status != TaskStatus.DONE",
                "replace": "if True",
                "witness": "Never allows DONE even after dep finishes.",
            },
            {
                "operator_name": "skip_transition_guard",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Bypass can_transition check",
                "find": "if not can_transition(item.status, target):",
                "replace": "if False:",
                "witness": "Illegal transitions succeed.",
            },
        ],
    }


def _tag_normalization(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="tag-normalization-validation",
        category=TaskCategory.INPUT_VALIDATION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Normalize task tags to lowercase stripped unique values and reject blank tags",
        allowed_paths=["src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="create_task strips and lowercases tags, deduplicating while preserving first-seen order.",
                oracle="returned TaskItem.tags",
                evidence=["src/taskflow/board.py:BoardService.create_task"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="create_task raises ValidationError if any provided tag is empty or whitespace-only.",
                oracle="ValidationError raised on blank tag",
                evidence=["src/taskflow/board.py:BoardService.create_task"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="Existing valid lowercase unique tags behave identically."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01", behavior="Keep create_task signature unchanged.", kind="compatibility"
            )
        ],
        quality_policy=policy_hash,
    )
    old = "            tags=list(tags or []),"
    helper_a = """
    def _normalize_tags(self, tags: list[str] | None) -> list[str]:
        normalized_tags: list[str] = []
        for raw_tag in tags or []:
            cleaned = raw_tag.strip().lower()
            if not cleaned:
                raise ValidationError("Task tags must not be blank")
            if cleaned not in normalized_tags:
                normalized_tags.append(cleaned)
        return normalized_tags
"""
    helper_b = """
    def _clean_tags(self, raw_tags: list[str] | None) -> list[str]:
        cleaned_tags: list[str] = []
        seen_tags: set[str] = set()
        for entry in raw_tags or []:
            token = entry.strip().lower()
            if len(token) == 0:
                raise ValidationError("Blank task tag is not allowed")
            if token not in seen_tags:
                seen_tags.add(token)
                cleaned_tags.append(token)
        return cleaned_tags
"""
    src = (snapshot_dir / "src/taskflow/board.py").read_text(encoding="utf-8")
    after_a = (
        src.replace(old, "            tags=self._normalize_tags(tags),", 1).rstrip()
        + "\n"
        + helper_a
    )
    after_b = (
        src.replace(old, "            tags=self._clean_tags(tags),", 1).rstrip() + "\n" + helper_b
    )
    qa = '''"""Acceptance tests for tag-normalization-validation."""

import pytest
from taskflow.board import BoardService, ValidationError


def test_r01_r02_tag_normalization() -> None:
    board = BoardService()
    item = board.create_task("Task", "alice", tags=[" Core ", "DOCS", "core", "api"])
    assert item.tags == ["core", "docs", "api"]
    with pytest.raises(ValidationError):
        board.create_task("Bad", "alice", tags=["ok", "   "])
'''
    holdout = '''"""Holdout tests for tag-normalization-validation."""

import pytest
from taskflow.board import BoardService, ValidationError


def test_holdout_empty_tag_rejected_and_order_kept() -> None:
    board = BoardService()
    t = board.create_task("Work", "bob", tags=["Zeta", "alpha", "ZETA"])
    assert t.tags == ["zeta", "alpha"]
    with pytest.raises(ValidationError):
        board.create_task("Work", "bob", tags=[""])
'''
    return {
        "contract": contract,
        "reference_a": build_unified_diff("src/taskflow/board.py", src, after_a),
        "reference_b": build_unified_diff("src/taskflow/board.py", src, after_b),
        "qa_test_path": "tests/test_generated_tag_norm.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_tag_norm.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_tag_normalization"],
            "R02": ["test_r01_r02_tag_normalization"],
            "I01": ["test_r01_r02_tag_normalization"],
            "C01": ["test_r01_r02_tag_normalization"],
        },
        "semantic_mutants": [
            {
                "operator_name": "no_lowercase",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Skip lowercase normalization",
                "find": "cleaned = raw_tag.strip().lower()",
                "replace": "cleaned = raw_tag.strip()",
                "witness": "DOCS not lowercased.",
            },
            {
                "operator_name": "no_strip",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Skip stripping whitespace",
                "find": "cleaned = raw_tag.strip().lower()",
                "replace": "cleaned = raw_tag.lower()",
                "witness": "Whitespace preserved.",
            },
            {
                "operator_name": "allow_blank_tag",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Ignore blank tag check",
                "find": 'if not cleaned:\n                raise ValidationError("Task tags must not be blank")',
                "replace": "if False:\n                raise ValidationError('blank')",
                "witness": "Blank tag accepted.",
            },
            {
                "operator_name": "allow_duplicates",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Keep duplicate tags",
                "find": "if cleaned not in normalized_tags:",
                "replace": "if True:",
                "witness": "Duplicate tags kept.",
            },
            {
                "operator_name": "drop_all_tags",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Ignore tags completely",
                "find": "tags=self._normalize_tags(tags),",
                "replace": "tags=[],",
                "witness": "Tags dropped.",
            },
        ],
    }


def _transition_bug(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    old_clean = "    TaskStatus.IN_REVIEW: frozenset({TaskStatus.DONE, TaskStatus.IN_PROGRESS}),"
    mutated = "    TaskStatus.IN_REVIEW: frozenset({TaskStatus.DONE}),"
    mutated_base_patch = _replace_snippet(snapshot_dir, "src/taskflow/rules.py", old_clean, mutated)
    before_mut = (
        (snapshot_dir / "src/taskflow/rules.py")
        .read_text(encoding="utf-8")
        .replace(old_clean, mutated, 1)
    )
    ref_a = build_unified_diff(
        "src/taskflow/rules.py", before_mut, before_mut.replace(mutated, old_clean, 1)
    )
    ref_b_str = before_mut.replace(
        mutated,
        "    TaskStatus.IN_REVIEW: frozenset((TaskStatus.IN_PROGRESS, TaskStatus.DONE)),",
        1,
    )
    ref_b = build_unified_diff("src/taskflow/rules.py", before_mut, ref_b_str)
    contract = TaskContract(
        family_id="transition-bug-repair",
        category=TaskCategory.BUG_REPAIR,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        mutated_base_patch=mutated_base_patch,
        objective="Restore IN_REVIEW -> IN_PROGRESS rework transition in workflow rules (synthetic defect)",
        allowed_paths=["src/taskflow/rules.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="can_transition(TaskStatus.IN_REVIEW, TaskStatus.IN_PROGRESS) returns True while keeping DONE -> TODO False.",
                oracle="can_transition boolean results",
                evidence=["src/taskflow/rules.py:can_transition"],
            )
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="All other workflow transitions remain unchanged.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01", behavior="Keep can_transition signature unchanged.", kind="compatibility"
            )
        ],
        quality_policy=policy_hash,
    )
    qa = '''"""Acceptance tests for transition-bug-repair."""

from taskflow.models import TaskStatus
from taskflow.rules import can_transition


def test_r01_in_review_rework_allowed() -> None:
    assert can_transition(TaskStatus.IN_REVIEW, TaskStatus.IN_PROGRESS) is True
    assert can_transition(TaskStatus.IN_REVIEW, TaskStatus.DONE) is True
    assert can_transition(TaskStatus.IN_REVIEW, TaskStatus.TODO) is False
    assert can_transition(TaskStatus.DONE, TaskStatus.IN_PROGRESS) is False
'''
    holdout = '''"""Holdout tests for transition-bug-repair."""

from taskflow.board import BoardService
from taskflow.models import TaskStatus


def test_holdout_board_rework_roundtrip() -> None:
    board = BoardService()
    t = board.create_task("Fix", "alice")
    board.transition(t.task_id, TaskStatus.IN_PROGRESS, actor="alice")
    board.transition(t.task_id, TaskStatus.IN_REVIEW, actor="alice")
    board.transition(t.task_id, TaskStatus.IN_PROGRESS, actor="bob", note="changes requested")
    assert board.get_task(t.task_id).status == TaskStatus.IN_PROGRESS
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_transition_bug.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_transition_bug.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_in_review_rework_allowed"],
            "I01": ["test_r01_in_review_rework_allowed"],
            "C01": ["test_r01_in_review_rework_allowed"],
        },
        "semantic_mutants": [
            {
                "operator_name": "drop_rework",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Drop IN_PROGRESS from IN_REVIEW",
                "find": "frozenset({TaskStatus.DONE, TaskStatus.IN_PROGRESS})",
                "replace": "frozenset({TaskStatus.DONE})",
                "witness": "IN_REVIEW->IN_PROGRESS returns False.",
            },
            {
                "operator_name": "drop_done",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Drop DONE from IN_REVIEW",
                "find": "frozenset({TaskStatus.DONE, TaskStatus.IN_PROGRESS})",
                "replace": "frozenset({TaskStatus.IN_PROGRESS})",
                "witness": "IN_REVIEW->DONE returns False.",
            },
            {
                "operator_name": "allow_todo_from_review",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Allow IN_REVIEW->TODO",
                "find": "frozenset({TaskStatus.DONE, TaskStatus.IN_PROGRESS})",
                "replace": "frozenset({TaskStatus.DONE, TaskStatus.IN_PROGRESS, TaskStatus.TODO})",
                "witness": "IN_REVIEW->TODO returns True.",
            },
            {
                "operator_name": "always_true",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Return True unconditionally",
                "find": "return target in ALLOWED_TRANSITIONS[current]",
                "replace": "return True",
                "witness": "DONE->IN_PROGRESS returns True.",
            },
            {
                "operator_name": "always_false",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Return False unconditionally",
                "find": "return target in ALLOWED_TRANSITIONS[current]",
                "replace": "return False",
                "witness": "Valid transition returns False.",
            },
        ],
    }


def _board_snapshot(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="board-snapshot-persistence",
        category=TaskCategory.PERSISTENCE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Add export_snapshot and load_snapshot classmethod on BoardService for JSON persistence",
        allowed_paths=["src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="BoardService.export_snapshot() returns a JSON string capturing all tasks, statuses, dependencies, tags, counter, and audit entries.",
                oracle="JSON string returned by export_snapshot()",
                evidence=["src/taskflow/board.py:BoardService.create_task"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="BoardService.from_snapshot(payload) restores an equivalent BoardService whose subsequent create_task continues task ID numbering without collision.",
                oracle="restored tasks, audit_log, and next created task_id",
                evidence=["src/taskflow/board.py:BoardService.create_task"],
            ),
        ],
        invariants=[InvariantSpec(id="I01", behavior="Existing board methods work identically.")],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Raise ValidationError on malformed JSON snapshot.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    src = (snapshot_dir / "src/taskflow/board.py").read_text(encoding="utf-8")
    with_json = src.replace(
        "from __future__ import annotations\n",
        "from __future__ import annotations\n\nimport json\n",
        1,
    )
    add_a = """
    def export_snapshot(self) -> str:
        \"\"\"Serialize tasks, audit entries, and counter to JSON.\"\"\"
        payload = {
            "counter": self._counter,
            "tasks": [
                {
                    "task_id": t.task_id,
                    "title": t.title,
                    "owner": t.owner,
                    "status": t.status.value,
                    "priority": t.priority,
                    "blocked_by": list(t.blocked_by),
                    "tags": list(t.tags),
                }
                for t in self._tasks.values()
            ],
            "audit": [
                {
                    "task_id": a.task_id,
                    "actor": a.actor,
                    "from_status": a.from_status.value,
                    "to_status": a.to_status.value,
                    "note": a.note,
                }
                for a in self._audit
            ],
        }
        return json.dumps(payload, sort_keys=True)

    @classmethod
    def from_snapshot(cls, raw_json: str) -> BoardService:
        \"\"\"Restore a BoardService from an exported JSON snapshot.\"\"\"
        try:
            data = json.loads(raw_json)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"Malformed snapshot JSON: {exc}") from exc
        if not isinstance(data, dict) or "tasks" not in data:
            raise ValidationError("Snapshot JSON missing tasks field")
        board = cls()
        board._counter = int(data.get("counter", len(data["tasks"])))
        for entry in data["tasks"]:
            item = TaskItem(
                task_id=str(entry["task_id"]),
                title=str(entry["title"]),
                owner=str(entry["owner"]),
                status=TaskStatus(entry["status"]),
                priority=int(entry["priority"]),
                blocked_by=list(entry.get("blocked_by", [])),
                tags=list(entry.get("tags", [])),
            )
            board._tasks[item.task_id] = item
        for a in data.get("audit", []):
            board._audit.append(
                AuditEntry(
                    task_id=str(a["task_id"]),
                    actor=str(a["actor"]),
                    from_status=TaskStatus(a["from_status"]),
                    to_status=TaskStatus(a["to_status"]),
                    note=str(a.get("note", "")),
                )
            )
        return board
"""
    add_b = """
    def export_snapshot(self) -> str:
        \"\"\"Return JSON representation of board state.\"\"\"
        tasks_data = []
        for tid in sorted(self._tasks):
            item = self._tasks[tid]
            tasks_data.append(
                {
                    "task_id": item.task_id,
                    "title": item.title,
                    "owner": item.owner,
                    "status": item.status.value,
                    "priority": item.priority,
                    "blocked_by": item.blocked_by,
                    "tags": item.tags,
                }
            )
        audit_data = [
            {
                "task_id": e.task_id,
                "actor": e.actor,
                "from_status": e.from_status.value,
                "to_status": e.to_status.value,
                "note": e.note,
            }
            for e in self._audit
        ]
        return json.dumps({"counter": self._counter, "tasks": tasks_data, "audit": audit_data})

    @classmethod
    def from_snapshot(cls, raw_json: str) -> BoardService:
        \"\"\"Construct a BoardService from JSON produced by export_snapshot.\"\"\"
        try:
            obj = json.loads(raw_json)
        except Exception as exc:
            raise ValidationError("Invalid snapshot JSON") from exc
        if not isinstance(obj, dict) or not isinstance(obj.get("tasks"), list):
            raise ValidationError("Snapshot must contain a tasks list")
        svc = cls()
        svc._counter = int(obj.get("counter", 0))
        for rec in obj["tasks"]:
            t = TaskItem(
                task_id=rec["task_id"],
                title=rec["title"],
                owner=rec["owner"],
                status=TaskStatus(rec["status"]),
                priority=int(rec["priority"]),
                blocked_by=list(rec.get("blocked_by", [])),
                tags=list(rec.get("tags", [])),
            )
            svc._tasks[t.task_id] = t
        svc._counter = max(svc._counter, len(svc._tasks))
        for rec in obj.get("audit", []):
            svc._audit.append(
                AuditEntry(
                    task_id=rec["task_id"],
                    actor=rec["actor"],
                    from_status=TaskStatus(rec["from_status"]),
                    to_status=TaskStatus(rec["to_status"]),
                    note=rec.get("note", ""),
                )
            )
        return svc
"""
    qa = '''"""Acceptance tests for board-snapshot-persistence."""

import pytest
from taskflow.board import BoardService, ValidationError
from taskflow.models import TaskStatus


def test_r01_r02_snapshot_roundtrip() -> None:
    board = BoardService()
    t1 = board.create_task("First", "alice", priority=1, tags=["core"])
    board.transition(t1.task_id, TaskStatus.IN_PROGRESS, actor="alice", note="go")
    raw = board.export_snapshot()

    restored = BoardService.from_snapshot(raw)
    assert restored.get_task(t1.task_id).status == TaskStatus.IN_PROGRESS
    assert restored.get_task(t1.task_id).tags == ["core"]
    assert len(restored.audit_log(t1.task_id)) == 1
    t2 = restored.create_task("Second", "bob")
    assert t2.task_id == "TASK-0002"

    with pytest.raises(ValidationError):
        BoardService.from_snapshot("{not valid json")
'''
    holdout = '''"""Holdout tests for board-snapshot-persistence."""

import pytest
from taskflow.board import BoardService, ValidationError


def test_holdout_snapshot_missing_tasks_and_deps_preserved() -> None:
    board = BoardService()
    a = board.create_task("A", "u1")
    b = board.create_task("B", "u2", blocked_by=[a.task_id])
    restored = BoardService.from_snapshot(board.export_snapshot())
    assert restored.get_task(b.task_id).blocked_by == [a.task_id]
    with pytest.raises(ValidationError):
        BoardService.from_snapshot("{}")
'''
    return {
        "contract": contract,
        "reference_a": build_unified_diff(
            "src/taskflow/board.py", src, with_json.rstrip() + "\n" + add_a
        ),
        "reference_b": build_unified_diff(
            "src/taskflow/board.py", src, with_json.rstrip() + "\n" + add_b
        ),
        "qa_test_path": "tests/test_generated_snapshot.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_snapshot.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_snapshot_roundtrip"],
            "R02": ["test_r01_r02_snapshot_roundtrip"],
            "I01": ["test_r01_r02_snapshot_roundtrip"],
            "C01": ["test_r01_r02_snapshot_roundtrip"],
        },
        "semantic_mutants": [
            {
                "operator_name": "reset_counter",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Forget restoring counter",
                "find": 'board._counter = int(data.get("counter", len(data["tasks"])))',
                "replace": "board._counter = 0",
                "witness": "Next task_id collides with TASK-0001.",
            },
            {
                "operator_name": "drop_audit",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Skip restoring audit entries",
                "find": 'for a in data.get("audit", []):',
                "replace": "for a in []:",
                "witness": "Audit log lost on restore.",
            },
            {
                "operator_name": "drop_status",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Reset restored task status to TODO",
                "find": 'status=TaskStatus(entry["status"]),',
                "replace": "status=TaskStatus.TODO,",
                "witness": "IN_PROGRESS lost.",
            },
            {
                "operator_name": "skip_json_validation",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Return empty board on bad JSON",
                "find": 'raise ValidationError(f"Malformed snapshot JSON: {exc}") from exc',
                "replace": "return cls()",
                "witness": "Malformed JSON silently returns empty board.",
            },
            {
                "operator_name": "drop_tags",
                "requirement_id": "R01",
                "critical": False,
                "path": "src/taskflow/board.py",
                "description": "Omit tags from export",
                "find": '"tags": list(t.tags),',
                "replace": '"tags": [],',
                "witness": "Tags not exported.",
            },
        ],
    }


def _priority_sort(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="priority-sort-api",
        category=TaskCategory.API_EVOLUTION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Support deterministic priority sorting in filter_tasks and BoardService.list_tasks",
        allowed_paths=["src/taskflow/rules.py", "src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="list_tasks(..., sort_by_priority=True) returns tasks ordered by ascending priority (1 highest) then ascending task_id.",
                oracle="ordered list of TaskItem from list_tasks",
                evidence=[
                    "src/taskflow/rules.py:filter_tasks",
                    "src/taskflow/board.py:BoardService.list_tasks",
                ],
            )
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="Default sort_by_priority=False preserves insertion order."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="sort_by_priority defaults to False for backward compatibility.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    rules_old = """def filter_tasks(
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
    return result"""
    rules_a = """def _order_tasks(items: list[TaskItem], sort_by_priority: bool) -> list[TaskItem]:
    if sort_by_priority:
        return sorted(items, key=lambda item: (item.priority, item.task_id))
    return items


def filter_tasks(
    tasks: list[TaskItem],
    *,
    status: TaskStatus | None = None,
    owner: str | None = None,
    tag: str | None = None,
    sort_by_priority: bool = False,
) -> list[TaskItem]:
    result = tasks
    if status is not None:
        result = [item for item in result if item.status == status]
    if owner is not None:
        result = [item for item in result if item.owner == owner]
    if tag is not None:
        result = [item for item in result if tag in item.tags]
    return _order_tasks(result, sort_by_priority)"""
    rules_b = """def _sort_by_priority(items: list[TaskItem], enabled: bool) -> list[TaskItem]:
    if not enabled:
        return items
    ordered = list(items)
    ordered.sort(key=lambda t: (t.priority, t.task_id))
    return ordered


def filter_tasks(
    tasks: list[TaskItem],
    *,
    status: TaskStatus | None = None,
    owner: str | None = None,
    tag: str | None = None,
    sort_by_priority: bool = False,
) -> list[TaskItem]:
    result = tasks
    if status is not None:
        result = [item for item in result if item.status == status]
    if owner is not None:
        result = [item for item in result if item.owner == owner]
    if tag is not None:
        result = [item for item in result if tag in item.tags]
    return _sort_by_priority(result, sort_by_priority)"""
    board_old = """    def list_tasks(
        self,
        *,
        status: TaskStatus | None = None,
        owner: str | None = None,
        tag: str | None = None,
    ) -> list[TaskItem]:
        return filter_tasks(list(self._tasks.values()), status=status, owner=owner, tag=tag)"""
    board_new = """    def list_tasks(
        self,
        *,
        status: TaskStatus | None = None,
        owner: str | None = None,
        tag: str | None = None,
        sort_by_priority: bool = False,
    ) -> list[TaskItem]:
        return filter_tasks(
            list(self._tasks.values()),
            status=status,
            owner=owner,
            tag=tag,
            sort_by_priority=sort_by_priority,
        )"""
    qa = '''"""Acceptance tests for priority-sort-api."""

from taskflow.board import BoardService


def test_r01_sort_by_priority_and_tiebreak() -> None:
    board = BoardService()
    t1 = board.create_task("Low", "a", priority=4)
    t2 = board.create_task("High1", "a", priority=1)
    t3 = board.create_task("High2", "a", priority=1)
    assert [t.task_id for t in board.list_tasks()] == [t1.task_id, t2.task_id, t3.task_id]
    assert [t.task_id for t in board.list_tasks(sort_by_priority=True)] == [t2.task_id, t3.task_id, t1.task_id]
'''
    holdout = '''"""Holdout tests for priority-sort-api."""

from taskflow.board import BoardService


def test_holdout_priority_sort_with_owner_filter() -> None:
    board = BoardService()
    board.create_task("B1", "bob", priority=5)
    a1 = board.create_task("A1", "alice", priority=3)
    a2 = board.create_task("A2", "alice", priority=2)
    assert [t.task_id for t in board.list_tasks(owner="alice", sort_by_priority=True)] == [a2.task_id, a1.task_id]
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/taskflow/rules.py", rules_old, rules_a)
        + _replace_snippet(snapshot_dir, "src/taskflow/board.py", board_old, board_new),
        "reference_b": _replace_snippet(snapshot_dir, "src/taskflow/rules.py", rules_old, rules_b)
        + _replace_snippet(snapshot_dir, "src/taskflow/board.py", board_old, board_new),
        "qa_test_path": "tests/test_generated_priority_sort.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_priority_sort.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_sort_by_priority_and_tiebreak"],
            "I01": ["test_r01_sort_by_priority_and_tiebreak"],
            "C01": ["test_r01_sort_by_priority_and_tiebreak"],
        },
        "semantic_mutants": [
            {
                "operator_name": "ignore_sort_flag",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Skip sorting when True",
                "find": "if sort_by_priority:",
                "replace": "if False:",
                "witness": "Unsorted order returned.",
            },
            {
                "operator_name": "reverse_priority",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Sort descending priority",
                "find": "(item.priority, item.task_id)",
                "replace": "(-item.priority, item.task_id)",
                "witness": "Lowest priority returned first.",
            },
            {
                "operator_name": "always_sort",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Sort even when flag is False",
                "find": "if sort_by_priority:",
                "replace": "if True:",
                "witness": "Insertion order broken when False.",
            },
            {
                "operator_name": "reverse_tiebreak",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/rules.py",
                "description": "Invert task_id tiebreak",
                "find": "(item.priority, item.task_id)",
                "replace": "(item.priority, -int(item.task_id.split('-')[1]))",
                "witness": "Tiebreak reversed.",
            },
            {
                "operator_name": "drop_flag_forward",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Do not forward sort_by_priority",
                "find": "sort_by_priority=sort_by_priority,",
                "replace": "sort_by_priority=False,",
                "witness": "BoardService ignores flag.",
            },
        ],
    }


def _wip_limit(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="wip-limit-feature",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Support optional per-owner in-progress WIP limit in BoardService",
        allowed_paths=["src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="BoardService(max_wip_per_owner=N) blocks transitioning another task of the same owner into IN_PROGRESS when they already have N IN_PROGRESS tasks, raising TransitionError.",
                oracle="TransitionError raised when owner WIP limit reached",
                evidence=[
                    "src/taskflow/board.py:BoardService.__init__",
                    "src/taskflow/board.py:BoardService.transition",
                ],
            )
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="Default max_wip_per_owner=None imposes no WIP limit.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="max_wip_per_owner <= 0 raises ValidationError.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old_init = """    def __init__(self) -> None:
        self._tasks: dict[str, TaskItem] = {}
        self._audit: list[AuditEntry] = []
        self._counter = 0"""
    old_tr = """        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")"""
    init_a = """    def __init__(self, *, max_wip_per_owner: int | None = None) -> None:
        if max_wip_per_owner is not None and max_wip_per_owner <= 0:
            raise ValidationError("max_wip_per_owner must be positive")
        self._max_wip_per_owner = max_wip_per_owner
        self._tasks: dict[str, TaskItem] = {}
        self._audit: list[AuditEntry] = []
        self._counter = 0"""
    tr_a = (
        old_tr
        + """
        if target == TaskStatus.IN_PROGRESS and self._max_wip_per_owner is not None:
            active = sum(
                1
                for t in self._tasks.values()
                if t.owner == item.owner and t.status == TaskStatus.IN_PROGRESS
            )
            if active >= self._max_wip_per_owner:
                raise TransitionError(
                    f"Owner {item.owner} reached WIP limit of {self._max_wip_per_owner}"
                )"""
    )
    tr_b = (
        old_tr
        + """
        if self._max_wip_per_owner is not None and target is TaskStatus.IN_PROGRESS:
            in_prog = [
                t for t in self._tasks.values() if t.owner == item.owner and t.status is TaskStatus.IN_PROGRESS
            ]
            if len(in_prog) >= self._max_wip_per_owner:
                raise TransitionError("WIP limit exceeded for owner")"""
    )
    src = (snapshot_dir / "src/taskflow/board.py").read_text(encoding="utf-8")
    ref_a = build_unified_diff(
        "src/taskflow/board.py", src, src.replace(old_init, init_a, 1).replace(old_tr, tr_a, 1)
    )
    ref_b = build_unified_diff(
        "src/taskflow/board.py", src, src.replace(old_init, init_a, 1).replace(old_tr, tr_b, 1)
    )
    qa = '''"""Acceptance tests for wip-limit-feature."""

import pytest
from taskflow.board import BoardService, TransitionError, ValidationError
from taskflow.models import TaskStatus


def test_r01_wip_limit_enforced_per_owner() -> None:
    with pytest.raises(ValidationError):
        BoardService(max_wip_per_owner=0)

    board = BoardService(max_wip_per_owner=1)
    t1 = board.create_task("A1", "alice")
    t2 = board.create_task("A2", "alice")
    b1 = board.create_task("B1", "bob")
    board.transition(t1.task_id, TaskStatus.IN_PROGRESS, actor="alice")
    with pytest.raises(TransitionError):
        board.transition(t2.task_id, TaskStatus.IN_PROGRESS, actor="alice")
    # Different owner unaffected.
    board.transition(b1.task_id, TaskStatus.IN_PROGRESS, actor="bob")
'''
    holdout = '''"""Holdout tests for wip-limit-feature."""

from taskflow.board import BoardService
from taskflow.models import TaskStatus


def test_holdout_wip_slot_freed_when_moved_to_review() -> None:
    board = BoardService(max_wip_per_owner=1)
    t1 = board.create_task("A1", "alice")
    t2 = board.create_task("A2", "alice")
    board.transition(t1.task_id, TaskStatus.IN_PROGRESS, actor="alice")
    board.transition(t1.task_id, TaskStatus.IN_REVIEW, actor="alice")
    board.transition(t2.task_id, TaskStatus.IN_PROGRESS, actor="alice")
    assert board.get_task(t2.task_id).status == TaskStatus.IN_PROGRESS
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_wip_limit.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_wip_limit.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_wip_limit_enforced_per_owner"],
            "I01": ["test_r01_wip_limit_enforced_per_owner"],
            "C01": ["test_r01_wip_limit_enforced_per_owner"],
        },
        "semantic_mutants": [
            {
                "operator_name": "off_by_one_wip",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Use > instead of >=",
                "find": "if active >= self._max_wip_per_owner:",
                "replace": "if active > self._max_wip_per_owner:",
                "witness": "Allows N+1 tasks in progress.",
            },
            {
                "operator_name": "global_wip",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Ignore owner filter",
                "find": "if t.owner == item.owner and t.status == TaskStatus.IN_PROGRESS",
                "replace": "if t.status == TaskStatus.IN_PROGRESS",
                "witness": "Blocks other owners.",
            },
            {
                "operator_name": "allow_zero_wip",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Allow max_wip_per_owner=0",
                "find": "max_wip_per_owner <= 0",
                "replace": "max_wip_per_owner < 0",
                "witness": "0 accepted.",
            },
            {
                "operator_name": "disable_wip",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Skip WIP check",
                "find": "if active >= self._max_wip_per_owner:",
                "replace": "if False:",
                "witness": "WIP never blocks.",
            },
            {
                "operator_name": "wrong_status_count",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Count TODO instead of IN_PROGRESS",
                "find": "t.status == TaskStatus.IN_PROGRESS",
                "replace": "t.status == TaskStatus.TODO",
                "witness": "Counts TODO tasks.",
            },
        ],
    }


def _actor_validation(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="actor-validation",
        category=TaskCategory.INPUT_VALIDATION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Require non-empty trimmed actor name on BoardService.transition",
        allowed_paths=["src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="transition() rejects blank/whitespace actor with ValidationError without mutating task status or audit log, and stores stripped actor in AuditEntry.",
                oracle="ValidationError on blank actor; AuditEntry.actor stripped",
                evidence=["src/taskflow/board.py:BoardService.transition"],
            )
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="Valid transitions with non-empty actor work as before."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01", behavior="Keep transition() signature unchanged.", kind="compatibility"
            )
        ],
        quality_policy=policy_hash,
    )
    old = """    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        item = self.get_task(task_id)
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        previous = item.status
        item.status = target
        self._audit.append(
            AuditEntry(task_id=task_id, actor=actor, from_status=previous, to_status=target, note=note)
        )"""
    new_a = """    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        clean_actor = actor.strip()
        if not clean_actor:
            raise ValidationError("Transition actor must not be empty")
        item = self.get_task(task_id)
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        previous = item.status
        item.status = target
        self._audit.append(
            AuditEntry(task_id=task_id, actor=clean_actor, from_status=previous, to_status=target, note=note)
        )"""
    new_b = """    def transition(self, task_id: str, target: TaskStatus, *, actor: str, note: str = "") -> TaskItem:
        item = self.get_task(task_id)
        actor_name = actor.strip()
        if len(actor_name) == 0:
            raise ValidationError("Actor cannot be blank")
        if not can_transition(item.status, target):
            raise TransitionError(f"Transition {item.status.value} -> {target.value} is not allowed")
        previous = item.status
        item.status = target
        self._audit.append(
            AuditEntry(task_id=task_id, actor=actor_name, from_status=previous, to_status=target, note=note)
        )"""
    qa = '''"""Acceptance tests for actor-validation."""

import pytest
from taskflow.board import BoardService, ValidationError
from taskflow.models import TaskStatus


def test_r01_blank_actor_rejected_and_trimmed() -> None:
    board = BoardService()
    t = board.create_task("Task", "alice")
    with pytest.raises(ValidationError):
        board.transition(t.task_id, TaskStatus.IN_PROGRESS, actor="   ")
    assert board.get_task(t.task_id).status == TaskStatus.TODO
    assert board.audit_log(t.task_id) == []
    board.transition(t.task_id, TaskStatus.IN_PROGRESS, actor=" alice ")
    assert board.audit_log(t.task_id)[0].actor == "alice"
'''
    holdout = '''"""Holdout tests for actor-validation."""

import pytest
from taskflow.board import BoardService, ValidationError
from taskflow.models import TaskStatus


def test_holdout_empty_string_actor_rejected() -> None:
    board = BoardService()
    t = board.create_task("X", "u")
    with pytest.raises(ValidationError):
        board.transition(t.task_id, TaskStatus.ARCHIVED, actor="")
    assert board.get_task(t.task_id).status == TaskStatus.TODO
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/taskflow/board.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/taskflow/board.py", old, new_b),
        "qa_test_path": "tests/test_generated_actor_val.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_actor_val.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_blank_actor_rejected_and_trimmed"],
            "I01": ["test_r01_blank_actor_rejected_and_trimmed"],
            "C01": ["test_r01_blank_actor_rejected_and_trimmed"],
        },
        "semantic_mutants": [
            {
                "operator_name": "skip_actor_check",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Disable blank actor validation",
                "find": 'if not clean_actor:\n            raise ValidationError("Transition actor must not be empty")',
                "replace": "if False:\n            raise ValidationError('x')",
                "witness": "Blank actor allowed.",
            },
            {
                "operator_name": "store_untrimmed",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Store raw untrimmed actor",
                "find": "actor=clean_actor,",
                "replace": "actor=actor,",
                "witness": "Untrimmed spaces stored.",
            },
            {
                "operator_name": "no_strip_check",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Do not strip before check",
                "find": "clean_actor = actor.strip()",
                "replace": "clean_actor = actor",
                "witness": "Whitespace-only actor accepted.",
            },
            {
                "operator_name": "skip_audit",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Skip appending audit entry",
                "find": "self._audit.append(",
                "replace": "if False: self._audit.append(",
                "witness": "Audit entry missing.",
            },
            {
                "operator_name": "skip_status_set",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Do not update status",
                "find": "item.status = target",
                "replace": "pass",
                "witness": "Status never updates.",
            },
        ],
    }


def _cycle_check(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="cycle-check-validation",
        category=TaskCategory.API_EVOLUTION,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Add BoardService.add_dependency rejecting self-dependencies and transitive cycles",
        allowed_paths=["src/taskflow/board.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="BoardService.add_dependency(task_id, blocker_id) links blocker_id into task.blocked_by without duplicates.",
                oracle="task.blocked_by contains blocker_id",
                evidence=["src/taskflow/board.py:BoardService.create_task"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="add_dependency raises ValidationError for unknown IDs, self-dependency, or any cycle (direct or transitive).",
                oracle="ValidationError raised and blocked_by unchanged",
                evidence=["src/taskflow/board.py:BoardService.get_task"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="Existing task creation and transitions remain unchanged."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Do not mutate blocked_by when rejecting a cycle.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    add_a = """    def add_dependency(self, task_id: str, blocker_id: str) -> TaskItem:
        \"\"\"Add blocker_id as a dependency of task_id after verifying acyclicity.\"\"\"
        task = self.get_task(task_id)
        self.get_task(blocker_id)
        if task_id == blocker_id:
            raise ValidationError(f"Task {task_id} cannot depend on itself")
        stack = [blocker_id]
        visited: set[str] = set()
        while stack:
            curr = stack.pop()
            if curr == task_id:
                raise ValidationError(f"Dependency {task_id} -> {blocker_id} creates a cycle")
            if curr in visited:
                continue
            visited.add(curr)
            stack.extend(self._tasks[curr].blocked_by)
        if blocker_id not in task.blocked_by:
            task.blocked_by.append(blocker_id)
        return task
"""
    add_b = """    def _reaches(self, start_id: str, target_id: str, seen: set[str]) -> bool:
        if start_id == target_id:
            return True
        if start_id in seen:
            return False
        seen.add(start_id)
        return any(self._reaches(nxt, target_id, seen) for nxt in self._tasks[start_id].blocked_by)

    def add_dependency(self, task_id: str, blocker_id: str) -> TaskItem:
        \"\"\"Register a dependency edge while preventing circular references.\"\"\"
        task = self.get_task(task_id)
        self.get_task(blocker_id)
        if task_id == blocker_id or self._reaches(blocker_id, task_id, set()):
            raise ValidationError("Circular dependency detected")
        if blocker_id not in task.blocked_by:
            task.blocked_by.append(blocker_id)
        return task
"""
    qa = '''"""Acceptance tests for cycle-check-validation."""

import pytest
from taskflow.board import BoardService, ValidationError


def test_r01_r02_add_dependency_and_reject_cycles() -> None:
    board = BoardService()
    a = board.create_task("A", "u")
    b = board.create_task("B", "u")
    c = board.create_task("C", "u")
    board.add_dependency(b.task_id, a.task_id)
    board.add_dependency(b.task_id, a.task_id)
    assert board.get_task(b.task_id).blocked_by == [a.task_id]
    board.add_dependency(c.task_id, b.task_id)

    with pytest.raises(ValidationError):
        board.add_dependency(a.task_id, a.task_id)
    with pytest.raises(ValidationError):
        board.add_dependency(a.task_id, c.task_id)
    with pytest.raises(ValidationError):
        board.add_dependency(a.task_id, "TASK-9999")
    assert board.get_task(a.task_id).blocked_by == []
'''
    holdout = '''"""Holdout tests for cycle-check-validation."""

import pytest
from taskflow.board import BoardService, ValidationError


def test_holdout_unknown_id_and_direct_cycle() -> None:
    board = BoardService()
    x = board.create_task("X", "u")
    y = board.create_task("Y", "u")
    board.add_dependency(y.task_id, x.task_id)
    with pytest.raises(ValidationError):
        board.add_dependency(x.task_id, y.task_id)
    with pytest.raises(ValidationError):
        board.add_dependency(x.task_id, "TASK-9999")
'''
    return {
        "contract": contract,
        "reference_a": _append_to_file(snapshot_dir, "src/taskflow/board.py", add_a),
        "reference_b": _append_to_file(snapshot_dir, "src/taskflow/board.py", add_b),
        "qa_test_path": "tests/test_generated_cycle_check.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_cycle_check.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_add_dependency_and_reject_cycles"],
            "R02": ["test_r01_r02_add_dependency_and_reject_cycles"],
            "I01": ["test_r01_r02_add_dependency_and_reject_cycles"],
            "C01": ["test_r01_r02_add_dependency_and_reject_cycles"],
        },
        "semantic_mutants": [
            {
                "operator_name": "skip_self_check",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Skip cycle check completely",
                "find": "if curr == task_id:",
                "replace": "if False:",
                "witness": "Transitive cycle accepted.",
            },
            {
                "operator_name": "allow_duplicate_dep",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Duplicate blocker appended",
                "find": "if blocker_id not in task.blocked_by:",
                "replace": "if True:",
                "witness": "Duplicate blocker added.",
            },
            {
                "operator_name": "skip_dfs_expand",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Do not traverse transitive blockers",
                "find": "stack.extend(self._tasks[curr].blocked_by)",
                "replace": "pass",
                "witness": "Transitive cycle A->C->B->A accepted.",
            },
            {
                "operator_name": "skip_blocker_lookup",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Do not validate blocker exists",
                "find": "self.get_task(blocker_id)",
                "replace": "pass",
                "witness": "Unknown blocker causes KeyError instead of ValidationError.",
            },
            {
                "operator_name": "skip_append",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/taskflow/board.py",
                "description": "Never append blocker_id",
                "find": "task.blocked_by.append(blocker_id)",
                "replace": "pass",
                "witness": "Dependency not saved.",
            },
        ],
    }


def _missing_symbol(base_commit: str, policy_hash: str) -> dict[str, object]:
    return {
        "contract": TaskContract(
            family_id="taskflow-missing-symbol",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.HARD,
            base_commit=base_commit,
            objective="Emit webhook events on task status updates",
            allowed_paths=["src/taskflow/webhooks.py"],
            requirements=[
                RequirementSpec(
                    id="R01",
                    priority="mandatory",
                    behavior="Send HTTP webhooks via WebhookDispatcher.emit.",
                    oracle="webhook delivery",
                    evidence=["src/taskflow/webhooks.py:WebhookDispatcher.emit"],
                )
            ],
            quality_policy=policy_hash,
        )
    }


def _duplicate_blocker(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    bp = _blocker_guard(snapshot_dir, base_commit, policy_hash)
    c = bp["contract"]
    assert isinstance(c, TaskContract)
    bp["contract"] = c.model_copy(
        update={
            "family_id": "dependency-blocker-reworded",
            "objective": "Block completing tasks to DONE while blocked_by dependencies are unfinished",
        }
    )
    return bp
