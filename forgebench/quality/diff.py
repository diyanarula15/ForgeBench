"""Unified diff parsing, safe patch validation/application, and semantic token diffing.

Single shared owner for patch parsing, path/symlink escape defense (CQ02, T27, T28),
file classification, and python_token_diff_v1 semantic edit volume computation.
"""

from __future__ import annotations

import ast
import difflib
import io
import os
import re
import tokenize
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from forgebench.domain.errors import ErrorCode, ForgeBenchError

FileClass = Literal["production", "test", "doc", "config", "dependency", "migration", "generated"]

PROTECTED_EVALUATOR_PATHS = frozenset(
    {
        "pyproject.toml",
        "pytest.ini",
        "setup.cfg",
        "tox.ini",
        "conftest.py",
        "quality_policy.yaml",
        ".coveragerc",
        "ruff.toml",
        ".ruff.toml",
    }
)
DEPENDENCY_FILENAMES = frozenset(
    {
        "requirements.txt",
        "requirements.lock",
        "poetry.lock",
        "uv.lock",
        "pdm.lock",
        "pipfile",
        "pipfile.lock",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
    }
)

HUNK_HEADER_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
MAX_TOKEN_DIFF_BYTES = 512 * 1024


@dataclass(frozen=True)
class DiffHunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    lines: tuple[str, ...]


@dataclass(frozen=True)
class FilePatch:
    old_path: str | None
    new_path: str | None
    is_new: bool
    is_deleted: bool
    is_rename: bool
    hunks: tuple[DiffHunk, ...]

    @property
    def target_path(self) -> str:
        path = self.new_path if self.new_path is not None else self.old_path
        if path is None:
            raise ForgeBenchError(ErrorCode.UNSAFE_PATCH, "Diff entry has no path", status_code=400)
        return path

    @property
    def added_line_numbers(self) -> set[int]:
        added: set[int] = set()
        for hunk in self.hunks:
            new_line = hunk.new_start
            for raw in hunk.lines:
                if raw.startswith("+"):
                    added.add(new_line)
                    new_line += 1
                elif raw.startswith(" "):
                    new_line += 1
        return added


@dataclass(frozen=True)
class SemanticDiffStats:
    semantic_edits: int
    inserted_tokens: int
    deleted_tokens: int
    raw_added_lines: int
    raw_deleted_lines: int
    raw_churn_lines: int
    semantic_changed_lines: int
    formatting_only_churn_fraction: float
    ast_node_delta: int
    used_fallback: bool = False
    added_semantic_tokens: tuple[tuple[int, str], ...] = field(default_factory=tuple)


def normalize_relative_path(raw: str) -> str:
    """Validate and normalize a repository-relative POSIX path."""
    cleaned = raw.strip()
    if cleaned.startswith(("a/", "b/")):
        cleaned = cleaned[2:]
    if not cleaned or "\x00" in cleaned:
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATH, f"Invalid empty or NUL path: {raw!r}", status_code=400
        )
    if cleaned.startswith("/") or "\\" in cleaned:
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATH, f"Absolute or backslash path rejected: {raw}", status_code=400
        )
    parts = [part for part in cleaned.split("/") if part and part != "."]
    if not parts or any(part == ".." for part in parts):
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATH, f"Path traversal rejected: {raw}", status_code=400
        )
    if ".git" in parts:
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATH, f"Modifying .git metadata is forbidden: {raw}", status_code=400
        )
    return "/".join(parts)


def classify_path(rel_path: str) -> FileClass:
    """Trusted adapter-owned file classification."""
    lower = rel_path.lower()
    parts = Path(lower).parts
    name = Path(lower).name
    if any(part in {"migrations", "alembic"} for part in parts) or "_migration" in name:
        return "migration"
    if name in DEPENDENCY_FILENAMES or name.endswith(".lock"):
        return "dependency"
    if (
        any(part in {"tests", "test"} for part in parts)
        or name.startswith("test_")
        or name.endswith("_test.py")
    ):
        return "test"
    if name.endswith((".md", ".rst", ".txt")) or any(part == "docs" for part in parts):
        return "doc"
    if name in PROTECTED_EVALUATOR_PATHS or name.endswith(
        (".yaml", ".yml", ".toml", ".ini", ".cfg", ".json")
    ):
        return "config"
    if any(part in {"generated", "_generated"} for part in parts):
        return "generated"
    return "production"


def parse_unified_diff(patch_text: str, *, max_patch_bytes: int = 1_048_576) -> list[FilePatch]:
    """Parse unified diff strictly; reject binary patches, symlink modes, and traversal."""
    raw_bytes = patch_text.encode("utf-8")
    if len(raw_bytes) > max_patch_bytes:
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATCH,
            f"Patch exceeds max_patch_bytes ({len(raw_bytes)} > {max_patch_bytes})",
            status_code=400,
            safe_details={"bytes": len(raw_bytes), "limit": max_patch_bytes},
        )
    if not patch_text.strip():
        raise ForgeBenchError(ErrorCode.UNSAFE_PATCH, "Patch text is empty", status_code=400)

    lines = patch_text.splitlines()
    file_patches: list[FilePatch] = []
    idx = 0
    total = len(lines)

    while idx < total:
        line = lines[idx]
        if line.startswith(("GIT binary patch", "Binary files ")):
            raise ForgeBenchError(
                ErrorCode.UNSAFE_PATCH, "Binary patches are rejected", status_code=400
            )
        if line.startswith(("new file mode 120000", "old mode 120000", "new mode 120000")):
            raise ForgeBenchError(
                ErrorCode.UNSAFE_PATCH, "Symlink mode patches are rejected", status_code=400
            )

        if line.startswith("diff --git ") or line.startswith("--- "):
            old_path: str | None = None
            new_path: str | None = None
            is_rename = False
            if line.startswith("diff --git "):
                idx += 1
                while idx < total and not lines[idx].startswith(("--- ", "diff --git ")):
                    meta = lines[idx]
                    if meta.startswith(("GIT binary patch", "Binary files ")):
                        raise ForgeBenchError(
                            ErrorCode.UNSAFE_PATCH, "Binary patches are rejected", status_code=400
                        )
                    if "120000" in meta and ("mode " in meta):
                        raise ForgeBenchError(
                            ErrorCode.UNSAFE_PATCH,
                            "Symlink mode patches are rejected",
                            status_code=400,
                        )
                    if meta.startswith("rename from "):
                        is_rename = True
                        old_path = normalize_relative_path(meta[len("rename from ") :])
                    elif meta.startswith("rename to "):
                        is_rename = True
                        new_path = normalize_relative_path(meta[len("rename to ") :])
                    idx += 1

            if idx < total and lines[idx].startswith("--- "):
                raw_old = lines[idx][4:].split("\t", 1)[0].strip()
                old_path = None if raw_old == "/dev/null" else normalize_relative_path(raw_old)
                idx += 1
                if idx >= total or not lines[idx].startswith("+++ "):
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATCH,
                        "Malformed diff: missing +++ header",
                        status_code=400,
                    )
                raw_new = lines[idx][4:].split("\t", 1)[0].strip()
                new_path = None if raw_new == "/dev/null" else normalize_relative_path(raw_new)
                idx += 1

            hunks: list[DiffHunk] = []
            while idx < total and lines[idx].startswith("@@ "):
                match = HUNK_HEADER_RE.match(lines[idx])
                if not match:
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATCH,
                        f"Malformed hunk header: {lines[idx]}",
                        status_code=400,
                    )
                old_start = int(match.group(1))
                old_count = int(match.group(2)) if match.group(2) is not None else 1
                new_start = int(match.group(3))
                new_count = int(match.group(4)) if match.group(4) is not None else 1
                idx += 1
                hunk_lines: list[str] = []
                while idx < total and not lines[idx].startswith(("@@ ", "diff --git ", "--- ")):
                    hline = lines[idx]
                    if hline == r"\ No newline at end of file":
                        idx += 1
                        continue
                    if not hline.startswith((" ", "+", "-")):
                        break
                    hunk_lines.append(hline)
                    idx += 1
                hunks.append(
                    DiffHunk(
                        old_start=old_start,
                        old_count=old_count,
                        new_start=new_start,
                        new_count=new_count,
                        lines=tuple(hunk_lines),
                    )
                )

            if old_path is None and new_path is None:
                raise ForgeBenchError(
                    ErrorCode.UNSAFE_PATCH,
                    "Diff block had neither old nor new path",
                    status_code=400,
                )

            file_patches.append(
                FilePatch(
                    old_path=old_path,
                    new_path=new_path,
                    is_new=(old_path is None and new_path is not None),
                    is_deleted=(old_path is not None and new_path is None),
                    is_rename=is_rename
                    or (old_path is not None and new_path is not None and old_path != new_path),
                    hunks=tuple(hunks),
                )
            )
            continue

        idx += 1

    if not file_patches:
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATCH, "No valid unified diff hunks found", status_code=400
        )
    return file_patches


def validate_patch_paths(
    file_patches: list[FilePatch],
    *,
    snapshot_root: Path,
    allowed_paths: list[str] | None = None,
    allow_test_edits: bool = False,
) -> list[str]:
    """Enforce path allowlists, symlink containment, and CQ02 protected evaluator boundaries."""
    resolved_root = snapshot_root.resolve()
    allowed_set = (
        {normalize_relative_path(p) for p in allowed_paths} if allowed_paths is not None else None
    )
    touched: list[str] = []

    for fp in file_patches:
        paths_to_check = [p for p in (fp.old_path, fp.new_path) if p is not None]
        for rel in paths_to_check:
            _assert_no_symlink_escape(resolved_root, rel)
            fclass = classify_path(rel)
            base_name = Path(rel).name
            is_protected = (
                base_name in PROTECTED_EVALUATOR_PATHS
                or rel.startswith(("forgebench_eval/", ".forgebench/"))
                or (fclass == "test" and not allow_test_edits)
            )
            if is_protected and (allowed_set is None or rel not in allowed_set):
                raise ForgeBenchError(
                    ErrorCode.UNSAFE_PATCH,
                    f"Patch attempts unauthorized modification of protected path: {rel}",
                    status_code=400,
                    safe_details={"rule_id": "CQ02", "path": rel},
                )
            if allowed_set is not None and rel not in allowed_set:
                raise ForgeBenchError(
                    ErrorCode.UNSAFE_PATCH,
                    f"Patch modifies path outside allowed scope: {rel}",
                    status_code=400,
                    safe_details={
                        "rule_id": "CQ15",
                        "path": rel,
                        "allowed_paths": sorted(allowed_set),
                    },
                )
        touched.append(fp.target_path)
    return touched


def _assert_no_symlink_escape(root: Path, rel_path: str) -> None:
    current = root
    for part in rel_path.split("/"):
        current = current / part
        if current.is_symlink():
            raise ForgeBenchError(
                ErrorCode.UNSAFE_PATH,
                f"Symlink path rejected during patch validation: {rel_path}",
                status_code=400,
                safe_details={"path": rel_path},
            )
    resolved = (root / rel_path).resolve()
    if not resolved.is_relative_to(root):
        raise ForgeBenchError(
            ErrorCode.UNSAFE_PATH,
            f"Resolved patch path escapes snapshot root: {rel_path}",
            status_code=400,
            safe_details={"path": rel_path},
        )


def apply_patch_safely(
    snapshot_dir: Path,
    patch_text: str,
    *,
    allowed_paths: list[str] | None = None,
    max_patch_bytes: int = 1_048_576,
    allow_test_edits: bool = False,
) -> list[str]:
    """Validate and apply a unified diff strictly inside snapshot_dir without shell execution."""
    file_patches = parse_unified_diff(patch_text, max_patch_bytes=max_patch_bytes)
    touched = validate_patch_paths(
        file_patches,
        snapshot_root=snapshot_dir,
        allowed_paths=allowed_paths,
        allow_test_edits=allow_test_edits,
    )
    resolved_root = snapshot_dir.resolve()

    for fp in file_patches:
        if fp.is_deleted and fp.old_path is not None:
            target = (resolved_root / fp.old_path).resolve()
            if not target.is_file():
                raise ForgeBenchError(
                    ErrorCode.UNSAFE_PATCH,
                    f"Cannot delete nonexistent file: {fp.old_path}",
                    status_code=400,
                )
            target.unlink()
            continue

        if fp.is_new and fp.new_path is not None:
            target = (resolved_root / fp.new_path).resolve()
            if target.exists():
                raise ForgeBenchError(
                    ErrorCode.UNSAFE_PATCH,
                    f"Patch tries to create already existing file: {fp.new_path}",
                    status_code=400,
                )
            target.parent.mkdir(parents=True, exist_ok=True)
            new_lines = [
                line[1:] for hunk in fp.hunks for line in hunk.lines if line.startswith("+")
            ]
            target.write_text("\n".join(new_lines) + ("\n" if new_lines else ""), encoding="utf-8")
            continue

        assert fp.old_path is not None and fp.new_path is not None
        src_path = (resolved_root / fp.old_path).resolve()
        dst_path = (resolved_root / fp.new_path).resolve()
        if not src_path.is_file():
            raise ForgeBenchError(
                ErrorCode.UNSAFE_PATCH,
                f"Target file for patch does not exist: {fp.old_path}",
                status_code=400,
            )
        original_text = src_path.read_text(encoding="utf-8")
        patched_lines = _apply_hunks(original_text.splitlines(), fp.hunks, fp.old_path)
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        out_text = "\n".join(patched_lines) + ("\n" if patched_lines else "")
        dst_path.write_text(out_text, encoding="utf-8")
        if fp.is_rename and src_path != dst_path and src_path.exists():
            src_path.unlink()

    return touched


def _apply_hunks(original: list[str], hunks: tuple[DiffHunk, ...], rel_path: str) -> list[str]:
    result: list[str] = []
    cursor = 0
    for hunk in hunks:
        start_idx = max(0, hunk.old_start - 1)
        if start_idx < cursor:
            raise ForgeBenchError(
                ErrorCode.UNSAFE_PATCH,
                f"Overlapping hunks in patch for {rel_path}",
                status_code=400,
            )
        result.extend(original[cursor:start_idx])
        idx = start_idx
        for raw in hunk.lines:
            tag = raw[0]
            body = raw[1:]
            if tag == " ":
                if idx >= len(original) or original[idx] != body:
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATCH,
                        f"Patch context mismatch in {rel_path} at line {idx + 1}",
                        status_code=400,
                    )
                result.append(body)
                idx += 1
            elif tag == "-":
                if idx >= len(original) or original[idx] != body:
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATCH,
                        f"Patch deletion mismatch in {rel_path} at line {idx + 1}",
                        status_code=400,
                    )
                idx += 1
            elif tag == "+":
                result.append(body)
        cursor = idx
    result.extend(original[cursor:])
    return result


def build_unified_diff(rel_path: str, before_text: str, after_text: str) -> str:
    """Create a deterministic unified diff between two versions of a file."""
    before_lines = before_text.splitlines(keepends=True)
    after_lines = after_text.splitlines(keepends=True)
    diff_lines = list(
        difflib.unified_diff(
            before_lines,
            after_lines,
            fromfile=f"a/{rel_path}",
            tofile=f"b/{rel_path}",
        )
    )
    if not diff_lines:
        return ""
    return f"diff --git a/{rel_path} b/{rel_path}\n" + "".join(diff_lines)


def extract_python_semantic_tokens(source: str) -> list[tuple[int, str]]:
    """Extract python_token_diff_v1 semantic tokens (discarding whitespace, comments, docstrings)."""
    docstring_positions: set[tuple[int, int]] = set()
    try:
        tree = ast.parse(source)
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                expr = node.body[0]
                docstring_positions.add((expr.lineno, expr.col_offset))
    except SyntaxError:
        pass

    ignored_types = {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
    }
    tokens: list[tuple[int, str]] = []
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in ignored_types:
                continue
            if tok.type == tokenize.STRING and tok.start in docstring_positions:
                continue
            tokens.append((tok.type, tok.string))
    except (tokenize.TokenError, IndentationError):
        # Fallback to non-whitespace word/symbol tokens for partial snippets.
        for word in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|\d+|[^\s]", source):
            tokens.append((tokenize.NAME, word))
    return tokens


def _count_ast_nodes(source: str) -> int | None:
    if not source.strip():
        return 0
    try:
        return sum(1 for _ in ast.walk(ast.parse(source)))
    except SyntaxError:
        return None


def _semantic_line_tokens(source: str) -> dict[int, list[tuple[int, str]]]:
    """Map line number -> semantic tokens on that line to measure semantic vs formatting churn."""
    by_line: dict[int, list[tuple[int, str]]] = {}
    ignored = {
        tokenize.ENCODING,
        tokenize.ENDMARKER,
        tokenize.NL,
        tokenize.NEWLINE,
        tokenize.INDENT,
        tokenize.DEDENT,
        tokenize.COMMENT,
    }
    try:
        for tok in tokenize.generate_tokens(io.StringIO(source).readline):
            if tok.type in ignored:
                continue
            by_line.setdefault(tok.start[0], []).append((tok.type, tok.string))
    except (tokenize.TokenError, IndentationError):
        pass
    return by_line


def semantic_token_diff(
    before_source: str, after_source: str, *, is_python: bool = True
) -> SemanticDiffStats:
    """Compute python_token_diff_v1 semantic edit volume, raw line churn, and AST delta."""
    before_lines = before_source.splitlines()
    after_lines = after_source.splitlines()
    line_sm = difflib.SequenceMatcher(a=before_lines, b=after_lines, autojunk=False)
    raw_added = 0
    raw_deleted = 0
    changed_before_lines: list[int] = []
    changed_after_lines: list[int] = []
    for tag, i1, i2, j1, j2 in line_sm.get_opcodes():
        if tag == "insert":
            raw_added += j2 - j1
            changed_after_lines.extend(range(j1 + 1, j2 + 1))
        elif tag == "delete":
            raw_deleted += i2 - i1
            changed_before_lines.extend(range(i1 + 1, i2 + 1))
        elif tag == "replace":
            raw_deleted += i2 - i1
            raw_added += j2 - j1
            changed_before_lines.extend(range(i1 + 1, i2 + 1))
            changed_after_lines.extend(range(j1 + 1, j2 + 1))
    raw_churn = raw_added + raw_deleted

    if not is_python:
        return SemanticDiffStats(
            semantic_edits=0,
            inserted_tokens=0,
            deleted_tokens=0,
            raw_added_lines=raw_added,
            raw_deleted_lines=raw_deleted,
            raw_churn_lines=raw_churn,
            semantic_changed_lines=raw_churn,
            formatting_only_churn_fraction=0.0,
            ast_node_delta=0,
        )

    use_fallback = (
        len(before_source.encode("utf-8")) + len(after_source.encode("utf-8"))
    ) > MAX_TOKEN_DIFF_BYTES
    before_toks = extract_python_semantic_tokens(before_source)
    after_toks = extract_python_semantic_tokens(after_source)

    if use_fallback:
        inserted = max(0, len(after_toks) - len(before_toks))
        deleted = max(0, len(before_toks) - len(after_toks))
        added_toks: list[tuple[int, str]] = after_toks[len(before_toks) :]
    else:
        tok_sm = difflib.SequenceMatcher(a=before_toks, b=after_toks, autojunk=False)
        inserted = 0
        deleted = 0
        added_toks = []
        for tag, i1, i2, j1, j2 in tok_sm.get_opcodes():
            if tag == "insert":
                inserted += j2 - j1
                added_toks.extend(after_toks[j1:j2])
            elif tag == "delete":
                deleted += i2 - i1
            elif tag == "replace":
                deleted += i2 - i1
                inserted += j2 - j1
                added_toks.extend(after_toks[j1:j2])

    semantic_edits = inserted + deleted

    # Estimate formatting/comment-only line churn using comparable line-level semantic token sequences.
    before_line_toks = _semantic_line_tokens(before_source)
    after_line_toks = _semantic_line_tokens(after_source)
    before_sig = [
        tuple(before_line_toks.get(ln, []))
        for ln in range(1, len(before_lines) + 1)
        if before_line_toks.get(ln)
    ]
    after_sig = [
        tuple(after_line_toks.get(ln, []))
        for ln in range(1, len(after_lines) + 1)
        if after_line_toks.get(ln)
    ]
    sem_line_sm = difflib.SequenceMatcher(a=before_sig, b=after_sig, autojunk=False)
    semantic_changed_lines = 0
    for tag, i1, i2, j1, j2 in sem_line_sm.get_opcodes():
        if tag == "insert":
            semantic_changed_lines += j2 - j1
        elif tag == "delete":
            semantic_changed_lines += i2 - i1
        elif tag == "replace":
            semantic_changed_lines += (i2 - i1) + (j2 - j1)

    if raw_churn > 0:
        if semantic_edits == 0:
            fmt_fraction = 1.0
        else:
            fmt_only_lines = max(0, raw_churn - semantic_changed_lines)
            fmt_fraction = min(1.0, fmt_only_lines / raw_churn)
    else:
        fmt_fraction = 0.0

    before_nodes = _count_ast_nodes(before_source)
    after_nodes = _count_ast_nodes(after_source)
    ast_delta = (
        (after_nodes - before_nodes)
        if (before_nodes is not None and after_nodes is not None)
        else 0
    )

    return SemanticDiffStats(
        semantic_edits=semantic_edits,
        inserted_tokens=inserted,
        deleted_tokens=deleted,
        raw_added_lines=raw_added,
        raw_deleted_lines=raw_deleted,
        raw_churn_lines=raw_churn,
        semantic_changed_lines=semantic_changed_lines,
        formatting_only_churn_fraction=round(fmt_fraction, 4),
        ast_node_delta=ast_delta,
        used_fallback=use_fallback,
        added_semantic_tokens=tuple(added_toks),
    )


def ensure_safe_directory_tree(
    root: Path, *, max_total_bytes: int, max_file_bytes: int
) -> tuple[int, int]:
    """Verify imported directory tree has no escaping symlinks, special files, or size bombs."""
    resolved_root = root.resolve()
    total_bytes = 0
    file_count = 0
    for dirpath, dirnames, filenames in os.walk(resolved_root, followlinks=False):
        current_dir = Path(dirpath)
        # Skip .git directory contents when sizing snapshots.
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for dname in dirnames:
            dpath = current_dir / dname
            if dpath.is_symlink():
                target = dpath.resolve()
                if not target.is_relative_to(resolved_root):
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATH,
                        f"Symlink directory escapes repository root: {dpath.relative_to(resolved_root)}",
                        status_code=400,
                    )
        for fname in filenames:
            fpath = current_dir / fname
            if fpath.is_symlink():
                target = fpath.resolve()
                if not target.is_relative_to(resolved_root):
                    raise ForgeBenchError(
                        ErrorCode.UNSAFE_PATH,
                        f"Symlink file escapes repository root: {fpath.relative_to(resolved_root)}",
                        status_code=400,
                    )
                continue
            stat = fpath.lstat()
            if not fpath.is_file():
                raise ForgeBenchError(
                    ErrorCode.UNSAFE_PATH,
                    f"Special file rejected in snapshot: {fpath.relative_to(resolved_root)}",
                    status_code=400,
                )
            if stat.st_size > max_file_bytes:
                raise ForgeBenchError(
                    ErrorCode.INVALID_INPUT,
                    f"File exceeds max_single_file_bytes: {fpath.relative_to(resolved_root)}",
                    status_code=400,
                )
            total_bytes += stat.st_size
            file_count += 1
            if total_bytes > max_total_bytes:
                raise ForgeBenchError(
                    ErrorCode.INVALID_INPUT,
                    "Repository snapshot exceeds max_import_bytes cap",
                    status_code=400,
                )
    return file_count, total_bytes
