"""IRT difficulty calibration and AST identifier-renaming memorization control."""

from __future__ import annotations

import ast
import keyword
import math
import shutil
from pathlib import Path

_SKIP_RENAME_NAMES = frozenset(
    {
        "self",
        "cls",
        "pytest",
        "unittest",
        "main",
        "setup",
        "teardown",
        "__init__",
        "__name__",
        "__file__",
        "__all__",
    }
)


def _sigmoid(x: float) -> float:
    if x >= 0:
        z = math.exp(-min(x, 35.0))
        return 1.0 / (1.0 + z)
    z = math.exp(max(x, -35.0))
    return z / (1.0 + z)


def fit_irt_calibration(pass_matrix: dict[str, dict[str, bool]]) -> dict[str, object]:
    """Fit a regularized Rasch/2PL IRT model over model x task pass/fail outcomes.

    Reports per-model ability (theta), per-task difficulty (beta) and discrimination (alpha),
    and identifies zero-variance or non-separating tasks that fail to discriminate agents.
    """
    models = sorted(pass_matrix.keys())
    task_set: set[str] = set()
    for row in pass_matrix.values():
        task_set.update(row.keys())
    tasks = sorted(task_set)
    if not models or not tasks:
        return {
            "models": {},
            "tasks": {},
            "separating_tasks": [],
            "non_separating_tasks": [],
        }

    # Regularized Newton-Raphson for 1PL Rasch ability theta_i and difficulty beta_j (L2 reg=0.25).
    reg = 0.25
    theta: dict[str, float] = {m: 0.0 for m in models}
    beta: dict[str, float] = {t: 0.0 for t in tasks}

    for _ in range(40):
        # Update model abilities theta_i.
        for m in models:
            row = pass_matrix[m]
            grad = -reg * theta[m]
            hess = -reg
            for t, passed in row.items():
                p = _sigmoid(theta[m] - beta[t])
                y = 1.0 if passed else 0.0
                grad += y - p
                hess -= p * (1.0 - p)
            if abs(hess) > 1e-9:
                theta[m] = max(-5.0, min(5.0, theta[m] - grad / hess))
        # Center mean ability at 0 for identifiability.
        mean_th = sum(theta.values()) / len(theta)
        for m in models:
            theta[m] -= mean_th

        # Update task difficulties beta_j.
        for t in tasks:
            grad = -reg * beta[t]
            hess = -reg
            for m in models:
                if t not in pass_matrix[m]:
                    continue
                p = _sigmoid(theta[m] - beta[t])
                y = 1.0 if pass_matrix[m][t] else 0.0
                grad += p - y
                hess -= p * (1.0 - p)
            if abs(hess) > 1e-9:
                beta[t] = max(-5.0, min(5.0, beta[t] - grad / hess))

    # Compute empirical discrimination (point-biserial correlation with model ability) per task.
    task_stats: dict[str, dict[str, object]] = {}
    separating: list[str] = []
    non_separating: list[str] = []

    for t in tasks:
        obs = [(theta[m], 1.0 if pass_matrix[m][t] else 0.0) for m in models if t in pass_matrix[m]]
        n = len(obs)
        pass_rate = sum(y for _, y in obs) / n if n else 0.0
        ys = [y for _, y in obs]
        xs = [x for x, _ in obs]
        mean_y = sum(ys) / n if n else 0.0
        mean_x = sum(xs) / n if n else 0.0
        var_y = sum((y - mean_y) ** 2 for y in ys)
        var_x = sum((x - mean_x) ** 2 for x in xs)
        if var_y > 1e-9 and var_x > 1e-9:
            cov = sum((x - mean_x) * (y - mean_y) for x, y in obs)
            disc = round(cov / math.sqrt(var_x * var_y), 4)
        else:
            disc = 0.0
        is_sep = (0.0 < pass_rate < 1.0) and disc > 0.0
        if is_sep:
            separating.append(t)
        else:
            non_separating.append(t)
        task_stats[t] = {
            "difficulty_beta": round(beta[t], 4),
            "discrimination_alpha": disc,
            "pass_rate": round(pass_rate, 4),
            "observations": n,
            "separating": is_sep,
        }

    is_preliminary = len(models) < 10 or len(tasks) < 20
    return {
        "statistical_reliability": (
            "preliminary_insufficient_sample" if is_preliminary else "standard"
        ),
        "sample_caveat": (
            f"Preliminary estimate only ({len(models)} models x {len(tasks)} tasks; "
            "statistically reliable IRT calibration requires >=10 models and >=20 tasks)."
            if is_preliminary
            else "Sample size meets minimum threshold for 1PL/empirical discrimination calibration."
        ),
        "models": {
            m: {
                "ability_theta": round(theta[m], 4),
                "solve_rate": round(
                    sum(1 for v in pass_matrix[m].values() if v) / max(1, len(pass_matrix[m])), 4
                ),
            }
            for m in models
        },
        "tasks": task_stats,
        "separating_tasks": separating,
        "non_separating_tasks": non_separating,
    }


def create_identifier_renamed_repo(
    snapshot_dir: Path,
    dest_dir: Path,
    *,
    prefix: str = "fb_ctrl_",
) -> dict[str, object]:
    """Create a semantics-preserving identifier-renamed copy of a repository as a memorization control.

    Renames top-level user-defined production functions/classes consistently across production and test
    files using Python's AST + token positions, leaving keywords, builtins, dunders, and pytest test_* names intact.
    """
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    shutil.copytree(
        snapshot_dir,
        dest_dir,
        ignore=shutil.ignore_patterns(".git", "__pycache__", ".pytest_cache"),
    )

    builtins_set = (
        frozenset(dir(__builtins__))
        if not isinstance(__builtins__, dict)
        else frozenset(__builtins__.keys())
    )
    rename_map: dict[str, str] = {}
    py_files = sorted(dest_dir.rglob("*.py"))

    # Pass 1: Discover user-defined top-level production function and class names.
    for p in py_files:
        rel = p.relative_to(dest_dir).as_posix()
        parts = set(Path(rel).parts)
        is_test = (
            "tests" in parts
            or "test" in parts
            or p.name.startswith("test_")
            or p.name.endswith("_test.py")
            or p.name == "conftest.py"
        )
        if is_test:
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = node.name
                if (
                    name.startswith("_")
                    or name in _SKIP_RENAME_NAMES
                    or name in builtins_set
                    or keyword.iskeyword(name)
                ):
                    continue
                if name not in rename_map:
                    rename_map[name] = f"{prefix}{len(rename_map):02d}_{name}"

    if not rename_map:
        return {"renamed_symbols": {}, "files_updated": 0}

    # Pass 2: Token-accurate identifier replacement (never alters strings, comments, or keywords).
    import io
    import tokenize

    updated_files = 0
    for p in py_files:
        src = p.read_text(encoding="utf-8", errors="replace")
        lines = src.splitlines(keepends=True)
        try:
            toks = list(tokenize.generate_tokens(io.StringIO(src).readline))
        except (tokenize.TokenError, IndentationError):
            continue
        replacements: list[tuple[int, int, int, str]] = []
        for tok in toks:
            if tok.type == tokenize.NAME and tok.string in rename_map:
                replacements.append(
                    (tok.start[0], tok.start[1], tok.end[1], rename_map[tok.string])
                )
        if not replacements:
            continue
        by_line: dict[int, list[tuple[int, int, str]]] = {}
        for ln, cs, ce, new_name in replacements:
            by_line.setdefault(ln, []).append((cs, ce, new_name))
        for ln, items in by_line.items():
            line_str = lines[ln - 1]
            for cs, ce, new_name in sorted(items, reverse=True):
                line_str = line_str[:cs] + new_name + line_str[ce:]
            lines[ln - 1] = line_str
        new_src = "".join(lines)
        try:
            ast.parse(new_src)
        except SyntaxError:
            continue
        p.write_text(new_src, encoding="utf-8")
        updated_files += 1

    return {
        "renamed_symbols": dict(sorted(rename_map.items())),
        "files_updated": updated_files,
    }
