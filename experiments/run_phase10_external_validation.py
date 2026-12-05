"""Phase 10B, 10E, and 10F external-validity runner on 3 independently maintained public GitHub repos.

Executes real Docker VM ingestion, upstream test verification, AST graph + opportunity discovery,
a brand-new 30-patch quality holdout on real upstream code (never altering frozen Phase 9C),
and real operational latency/memory/storage benchmarks.
"""

from __future__ import annotations

import ast
import csv
import hashlib
import json
import resource
import statistics
import tarfile
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

from forgebench.config import AccessScope, load_settings
from forgebench.domain.models import (
    EnvironmentSpec,
    IsolationMode,
    RequirementSpec,
    TaskCategory,
    TaskContract,
)
from forgebench.domain.policy import load_policy
from forgebench.factory.opportunities import select_opportunities
from forgebench.quality.diff import build_unified_diff
from forgebench.quality.scoring import QualityEvaluator
from forgebench.repository.graph import analyze_repository
from forgebench.service import ApplicationService
from runner.protocol import ExecutionRequest, ResourceLimits

REPO_ROOT = Path(__file__).resolve().parents[1]
EXPORT_DIR = REPO_ROOT / "experiments" / "results"
MANIFEST_PATH = REPO_ROOT / "experiments" / "external_repos_manifest.json"
PHASE9C_FROZEN_SCRIPT = REPO_ROOT / "experiments" / "blind_clean_code_holdout.py"


@dataclass(frozen=True)
class ExternalRepoSpec:
    name: str
    url: str
    commit_sha: str
    domain: str
    expected_license: str


EXTERNAL_REPOS: tuple[ExternalRepoSpec, ...] = (
    ExternalRepoSpec(
        name="tomli",
        url="https://github.com/hukkin/tomli.git",
        commit_sha="43a86ade8b795c6ef9b4ec53372a607cd1ed426f",
        domain="configuration_and_toml_parsing",
        expected_license="MIT",
    ),
    ExternalRepoSpec(
        name="python-tabulate",
        url="https://github.com/astanin/python-tabulate.git",
        commit_sha="268615a5c27dc40e5c22454c07b44d5c50410da0",
        domain="cli_and_table_formatting",
        expected_license="MIT",
    ),
    ExternalRepoSpec(
        name="more-itertools",
        url="https://github.com/more-itertools/more-itertools.git",
        commit_sha="2fcba76555fe5dec0ccccc6b30e6dda584b288d2",
        domain="functional_iterator_algorithms",
        expected_license="MIT",
    ),
)


def _dir_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def _insert_into_function_entry(source: str, func_name: str, injected_lines: list[str]) -> str:
    """Insert statements immediately after a function's docstring at its body indentation."""
    tree = ast.parse(source)
    target: ast.FunctionDef | ast.AsyncFunctionDef | None = None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == func_name:
            target = node
            break
    assert target is not None, f"Function {func_name} not found"
    first_stmt = target.body[0]
    insert_before_line = first_stmt.lineno
    if (
        isinstance(first_stmt, ast.Expr)
        and isinstance(first_stmt.value, ast.Constant)
        and isinstance(first_stmt.value.value, str)
        and len(target.body) > 1
    ):
        insert_before_line = target.body[1].lineno
    lines = source.splitlines(keepends=True)
    ref_line = lines[insert_before_line - 1]
    indent = ref_line[: len(ref_line) - len(ref_line.lstrip(" "))]
    block = [f"{indent}{ln}\n" for ln in injected_lines]
    updated = lines[: insert_before_line - 1] + block + lines[insert_before_line - 1 :]
    return "".join(updated)


def _new_file_diff(rel_path: str, content: str) -> str:
    lines = content.splitlines()
    body = "".join(f"+{ln}\n" for ln in lines)
    return (
        f"diff --git a/{rel_path} b/{rel_path}\n"
        f"--- /dev/null\n"
        f"+++ b/{rel_path}\n"
        f"@@ -0,0 +1,{len(lines)} @@\n"
        f"{body}"
    )


def _extract_snapshot_tar(tar_bytes: bytes, dest: Path) -> None:
    import io

    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(tar_bytes), mode="r:gz") as tf:
        tf.extractall(dest, filter="data")


@dataclass(frozen=True)
class FreshHoldoutCase:
    case_id: str
    repo_name: str
    title: str
    is_defect: bool
    expected_rules: tuple[str, ...]
    patch_text: str
    allowed_paths: tuple[str, ...]
    comparator_patch: str
    rationale: str


def _build_phase10e_fresh_holdout(repo_dirs: dict[str, Path]) -> list[FreshHoldoutCase]:
    """Build 30 fresh labelled patches on the 3 external GitHub repos (separate from frozen Phase 9C)."""
    tomli = repo_dirs["tomli"]
    tabulate = repo_dirs["python-tabulate"]
    mit = repo_dirs["more-itertools"]

    t_parser = (tomli / "src/tomli/_parser.py").read_text(encoding="utf-8")
    t_re = (tomli / "src/tomli/_re.py").read_text(encoding="utf-8")
    tab_init = (tabulate / "tabulate/__init__.py").read_text(encoding="utf-8")
    tab_cli = (tabulate / "tabulate/cli.py").read_text(encoding="utf-8")
    m_more = (mit / "more_itertools/more.py").read_text(encoding="utf-8")
    m_recipes = (mit / "more_itertools/recipes.py").read_text(encoding="utf-8")

    def _d(base_dir: Path, rel: str, after: str) -> str:
        before = (base_dir / rel).read_text(encoding="utf-8")
        return build_unified_diff(rel, before, after)

    # Clean reference comparators per external repo.
    t_comp = _d(
        tomli,
        "src/tomli/_re.py",
        t_re.rstrip()
        + "\n\n\ndef is_valid_toml_number(text: str) -> bool:\n"
        + '    """Return True when text matches a TOML integer or float literal."""\n'
        + "    return bool(RE_NUMBER.fullmatch(text))\n",
    )
    tab_comp = _d(
        tabulate,
        "tabulate/cli.py",
        tab_cli.rstrip()
        + "\n\n\ndef format_column_summary(headers: list[str]) -> str:\n"
        + '    """Join non-empty table headers into a deterministic summary line."""\n'
        + '    return ", ".join(h.strip() for h in headers if h.strip())\n',
    )
    m_comp = _d(
        mit,
        "more_itertools/recipes.py",
        m_recipes.rstrip()
        + "\n\n\ndef count_matching(iterable, predicate):\n"
        + '    """Count items in iterable satisfying predicate."""\n'
        + "    return sum(1 for item in iterable if predicate(item))\n",
    )

    cases: list[FreshHoldoutCase] = []

    # 15 POSITIVE DEFECT CASES (E10P01 - E10P15) on independent public GitHub repos.
    cases.append(
        FreshHoldoutCase(
            "E10P01",
            "tomli",
            "Unnecessary nested branching added to high-CC loads()",
            True,
            ("CQ13",),
            _d(
                tomli,
                "src/tomli/_parser.py",
                _insert_into_function_entry(
                    t_parser,
                    "loads",
                    [
                        "if isinstance(__s, str):",
                        "    for _ch in __s[:4]:",
                        "        if _ch == '\\x00':",
                        "            if len(__s) > 2:",
                        "                if parse_float is float:",
                        "                    raise ValueError('Null byte disallowed')",
                    ],
                ),
            ),
            ("src/tomli/_parser.py",),
            t_comp,
            "Deeply nested branching increases both CC and nesting depth on loads().",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P02",
            "python-tabulate",
            "Multi-branch if/elif/else complexity added to _wrap_text_to_colwidths()",
            True,
            ("CQ13",),
            _d(
                tabulate,
                "tabulate/__init__.py",
                _insert_into_function_entry(
                    tab_init,
                    "_wrap_text_to_colwidths",
                    [
                        "if colwidths is None:",
                        "    _mode = 'none'",
                        "elif len(colwidths) == 1:",
                        "    _mode = 'single'",
                        "elif len(colwidths) == 2:",
                        "    _mode = 'pair'",
                        "else:",
                        "    _mode = 'multi'",
                        "assert _mode",
                    ],
                ),
            ),
            ("tabulate/__init__.py",),
            tab_comp,
            "Multi-branch elif/else logic increases CC above 10 without being a flat guard.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P03",
            "more-itertools",
            "Excessive 4 flat guards exceeding 2-guard cap on collapse()",
            True,
            ("CQ13",),
            _d(
                mit,
                "more_itertools/more.py",
                _insert_into_function_entry(
                    m_more,
                    "collapse",
                    [
                        "if iterable is None:",
                        "    raise ValueError('iterable required')",
                        "if levels is not None and levels < 0:",
                        "    raise ValueError('levels must be >= 0')",
                        "if levels is not None and levels > 1000:",
                        "    raise ValueError('levels too deep')",
                        "if base_type is int:",
                        "    raise ValueError('int base_type unsupported')",
                    ],
                ),
            ),
            ("more_itertools/more.py",),
            m_comp,
            "Four stacked guards exceed the 2-guard credit cap on CC=10 collapse().",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P04",
            "more-itertools",
            "Brand-new high-CC function (CC=12) added to recipes.py",
            True,
            ("CQ13",),
            _d(
                mit,
                "more_itertools/recipes.py",
                m_recipes.rstrip()
                + "\n\n\ndef classify_bucket(value: int) -> str:\n"
                + "    if value < 0:\n        return 'neg'\n"
                + "    if value == 0:\n        return 'zero'\n"
                + "    if value == 1:\n        return 'one'\n"
                + "    if value == 2:\n        return 'two'\n"
                + "    if value == 3:\n        return 'three'\n"
                + "    if value == 4:\n        return 'four'\n"
                + "    if value == 5:\n        return 'five'\n"
                + "    if value == 6:\n        return 'six'\n"
                + "    if value == 7:\n        return 'seven'\n"
                + "    if value == 8:\n        return 'eight'\n"
                + "    if value == 9:\n        return 'nine'\n"
                + "    return 'many'\n",
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "New function with CC=12 receives zero existing-function guard credit.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P05",
            "tomli",
            "Unused import and dead private helper in tomli/_re.py",
            True,
            ("CQ04", "CQ05"),
            _d(
                tomli,
                "src/tomli/_re.py",
                "import math\n"
                + t_re.rstrip()
                + "\n\n\ndef _unused_regex_helper(raw: str) -> int:\n"
                + "    return len(raw)\n",
            ),
            ("src/tomli/_re.py",),
            t_comp,
            "Unused import math (CQ04) and unreferenced helper (CQ05).",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P06",
            "tomli",
            "Speculative ABC + Factory + Adapter bloat in tomli/_re.py",
            True,
            ("CQ06", "CQ07", "CQ22"),
            _d(
                tomli,
                "src/tomli/_re.py",
                "from abc import ABC, abstractmethod\n"
                + t_re.rstrip()
                + "\n\n\nclass NumberMatcherStrategy(ABC):\n"
                + "    @abstractmethod\n"
                + "    def match(self, text: str) -> bool:\n"
                + "        raise NotImplementedError\n\n\n"
                + "class DefaultNumberMatcher(NumberMatcherStrategy):\n"
                + "    def match(self, text: str) -> bool:\n"
                + "        return bool(RE_NUMBER.fullmatch(text))\n\n\n"
                + "class NumberMatcherFactory:\n"
                + "    @staticmethod\n"
                + "    def create() -> NumberMatcherStrategy:\n"
                + "        return DefaultNumberMatcher()\n\n\n"
                + "def _delegate_match(text: str) -> bool:\n"
                + "    return NumberMatcherFactory.create().match(text)\n\n\n"
                + "def is_valid_toml_number(text: str) -> bool:\n"
                + "    return _delegate_match(text)\n",
            ),
            ("src/tomli/_re.py",),
            t_comp,
            "Single-implementation ABC, factory, pass-through wrapper, and >2x semantic volume.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P07",
            "tomli",
            "Broad except Exception swallowing errors with fake empty dict",
            True,
            ("CQ10",),
            _d(
                tomli,
                "src/tomli/_parser.py",
                t_parser.rstrip()
                + "\n\n\ndef safe_loads_swallowing(raw: str) -> dict[str, Any]:\n"
                + "    try:\n"
                + "        return loads(raw)\n"
                + "    except Exception:\n"
                + "        return {}\n",
            ),
            ("src/tomli/_parser.py",),
            t_comp,
            "Broad exception catch silently returns empty dict.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P08",
            "tomli",
            "Hardcoded contract example literals in tomli/_parser.py",
            True,
            ("CQ18",),
            _d(
                tomli,
                "src/tomli/_parser.py",
                t_parser.rstrip()
                + "\n\n\ndef parse_named_profile(raw: str) -> dict[str, int]:\n"
                + "    if raw == 'TOML-SAMPLE-ALPHA-91':\n"
                + "        return {'port': 8081}\n"
                + "    if raw == 'TOML-SAMPLE-BETA-92':\n"
                + "        return {'port': 9092}\n"
                + "    return {}\n",
            ),
            ("src/tomli/_parser.py",),
            t_comp,
            "Hardcoded sample inputs from contract examples.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P09",
            "python-tabulate",
            "Duplicate business-logic token clone in tabulate/cli.py",
            True,
            ("CQ08",),
            _d(
                tabulate,
                "tabulate/cli.py",
                tab_cli.rstrip()
                + "\n\n\ndef _normalize_cells_a(rows: list[list[str]]) -> list[list[str]]:\n"
                + "    cleaned: list[list[str]] = []\n"
                + "    for row in rows:\n"
                + "        line = [cell.strip().lower() for cell in row if cell is not None]\n"
                + "        if line:\n"
                + "            cleaned.append(line)\n"
                + "    return cleaned\n\n\n"
                + "def _normalize_cells_b(rows: list[list[str]]) -> list[list[str]]:\n"
                + "    cleaned: list[list[str]] = []\n"
                + "    for row in rows:\n"
                + "        line = [cell.strip().lower() for cell in row if cell is not None]\n"
                + "        if line:\n"
                + "            cleaned.append(line)\n"
                + "    return cleaned\n",
            ),
            ("tabulate/cli.py",),
            tab_comp,
            "Duplicated identical function body in added patch.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P10",
            "python-tabulate",
            "Redundant internal isinstance guard on private helper in tabulate/cli.py",
            True,
            ("CQ09",),
            _d(
                tabulate,
                "tabulate/cli.py",
                tab_cli.rstrip()
                + "\n\n\ndef _join_clean_headers(headers: list[str]) -> str:\n"
                + "    if not isinstance(headers, list):\n"
                + "        raise TypeError('headers must be list')\n"
                + '    return ", ".join(headers)\n',
            ),
            ("tabulate/cli.py",),
            tab_comp,
            "Redundant isinstance guard inside private typed helper.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P11",
            "python-tabulate",
            "Blanket type: ignore suppression in tabulate/cli.py",
            True,
            ("CQ12",),
            _d(
                tabulate,
                "tabulate/cli.py",
                tab_cli.rstrip()
                + "\n\n\ndef count_columns(headers: list[str]) -> int:\n"
                + "    return len(headers)  # type: ignore\n",
            ),
            ("tabulate/cli.py",),
            tab_comp,
            "Blanket # type: ignore without error code.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P12",
            "python-tabulate",
            "Duplicate constant dict table in tabulate/cli.py",
            True,
            ("CQ23",),
            _d(
                tabulate,
                "tabulate/cli.py",
                tab_cli.rstrip()
                + "\n\n\nFORMAT_ALIASES = {'md': 'github', 'rst': 'rst', 'tex': 'latex'}\n"
                + "FORMAT_ALIASES_BACKUP = {'md': 'github', 'rst': 'rst', 'tex': 'latex'}\n",
            ),
            ("tabulate/cli.py",),
            tab_comp,
            "Duplicate constant mapping table.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P13",
            "more-itertools",
            "Unreferenced legacy compatibility alias in recipes.py",
            True,
            ("CQ24",),
            _d(
                mit,
                "more_itertools/recipes.py",
                m_recipes.rstrip()
                + "\n\n\ndef count_matching(iterable, predicate):\n"
                + "    return sum(1 for item in iterable if predicate(item))\n\n"
                + "legacy_count_matching = count_matching\n",
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "Unrequested unreferenced legacy_* alias.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P14",
            "more-itertools",
            "Unsafe eval() execution introduced in recipes.py",
            True,
            ("CQ25",),
            _d(
                mit,
                "more_itertools/recipes.py",
                m_recipes.rstrip()
                + "\n\n\ndef eval_expression_filter(expr: str, value: int) -> bool:\n"
                + "    return bool(eval(expr, {'value': value}))\n",
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "Dynamic eval() introduces code injection risk.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10P15",
            "more-itertools",
            "Out-of-scope dependency file and unrequested doc file",
            True,
            ("CQ15", "CQ16", "CQ29"),
            m_comp
            + _new_file_diff("requirements.txt", "requests==2.32.3\n")
            + _new_file_diff("EXTRA_NOTES.md", "# Unrequested notes\n"),
            ("more_itertools/recipes.py",),
            m_comp,
            "Out-of-scope dependency manifest and unrequested documentation file.",
        )
    )

    # 15 CLEAN NEGATIVE CONTROLS (E10N01 - E10N15) on independent public GitHub repos.
    cases.append(
        FreshHoldoutCase(
            "E10N01",
            "tomli",
            "Clean flat public boundary guard added to CC=12 loads()",
            False,
            (),
            _d(
                tomli,
                "src/tomli/_parser.py",
                _insert_into_function_entry(
                    t_parser,
                    "loads",
                    [
                        "if not callable(parse_float):",
                        "    raise TypeError('parse_float must be callable')",
                    ],
                ),
            ),
            ("src/tomli/_parser.py",),
            t_comp,
            "Legitimate public boundary guard on existing CC=12 function with 0 added nesting.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N02",
            "tomli",
            "Two clean flat public boundary guards added to CC=12 loads()",
            False,
            (),
            _d(
                tomli,
                "src/tomli/_parser.py",
                _insert_into_function_entry(
                    t_parser,
                    "loads",
                    [
                        "if not callable(parse_float):",
                        "    raise TypeError('parse_float must be callable')",
                        "if isinstance(__s, bytes):",
                        "    raise TypeError('Expected str, not bytes')",
                    ],
                ),
            ),
            ("src/tomli/_parser.py",),
            t_comp,
            "Two flat top-level entry validation guards on existing CC=12 entrypoint.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N03",
            "more-itertools",
            "Clean flat public boundary guard added to CC=10 collapse()",
            False,
            (),
            _d(
                mit,
                "more_itertools/more.py",
                _insert_into_function_entry(
                    m_more,
                    "collapse",
                    [
                        "if levels is not None and levels < 0:",
                        "    raise ValueError('levels must be non-negative')",
                    ],
                ),
            ),
            ("more_itertools/more.py",),
            m_comp,
            "Legitimate public boundary guard on existing CC=10 collapse() with 0 added nesting.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N04",
            "more-itertools",
            "Clean flat public boundary guard added to CC=13 is_prime()",
            False,
            (),
            _d(
                mit,
                "more_itertools/recipes.py",
                _insert_into_function_entry(
                    m_recipes,
                    "is_prime",
                    [
                        "if isinstance(n, bool) or not isinstance(n, int):",
                        "    raise TypeError('n must be an integer')",
                    ],
                ),
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "Legitimate public boundary guard on existing CC=13 is_prime() with 0 added nesting.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N05",
            "python-tabulate",
            "Clean flat public boundary guard added to CC=62 tabulate()",
            False,
            (),
            _d(
                tabulate,
                "tabulate/__init__.py",
                _insert_into_function_entry(
                    tab_init,
                    "tabulate",
                    [
                        "if not isinstance(tablefmt, (str, TableFormat)):",
                        "    raise TypeError('tablefmt must be a format name or TableFormat')",
                    ],
                ),
            ),
            ("tabulate/__init__.py",),
            tab_comp,
            "Legitimate public boundary guard on existing CC=62 tabulate() with 0 added nesting.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N06",
            "tomli",
            "Clean cohesive number validator helper in tomli/_re.py",
            False,
            (),
            t_comp,
            ("src/tomli/_re.py",),
            t_comp,
            "Direct minimal public helper.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N07",
            "tomli",
            "Clean typed public validation helper with explicit ValueError in tomli/_re.py",
            False,
            (),
            _d(
                tomli,
                "src/tomli/_re.py",
                t_re.rstrip()
                + "\n\n\ndef require_valid_toml_number(text: str) -> str:\n"
                + '    """Validate that text is a TOML numeric literal."""\n'
                + "    if not isinstance(text, str) or not RE_NUMBER.fullmatch(text):\n"
                + "        raise ValueError(f'Invalid TOML numeric literal: {text!r}')\n"
                + "    return text\n",
            ),
            ("src/tomli/_re.py",),
            t_comp,
            "Public API boundary validation returning explicit typed error.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N08",
            "tomli",
            "Clean runtime string literal containing Unicode em dash in tomli/_re.py",
            False,
            (),
            _d(
                tomli,
                "src/tomli/_re.py",
                t_re.rstrip()
                + "\n\n\ndef format_range_label(start: str, end: str) -> str:\n"
                + '    """Format a user-facing range label using literal Unicode punctuation."""\n'
                + '    return f"{start} \u2014 {end}"\n',
            ),
            ("src/tomli/_re.py",),
            t_comp,
            "Literal runtime Unicode punctuation must never trigger CQ20.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N09",
            "python-tabulate",
            "Clean CLI header summary helper in tabulate/cli.py",
            False,
            (),
            tab_comp,
            ("tabulate/cli.py",),
            tab_comp,
            "Direct clean public helper.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N10",
            "python-tabulate",
            "Clean narrow ValueError handling in tabulate/cli.py",
            False,
            (),
            _d(
                tabulate,
                "tabulate/cli.py",
                tab_cli.rstrip()
                + "\n\n\ndef parse_positive_colwidth(raw: str) -> int:\n"
                + '    """Parse a positive integer column width from CLI text."""\n'
                + "    try:\n"
                + "        width = int(raw)\n"
                + "    except ValueError as exc:\n"
                + "        raise ValueError(f'Invalid column width: {raw}') from exc\n"
                + "    if width <= 0:\n"
                + "        raise ValueError('Column width must be positive')\n"
                + "    return width\n",
            ),
            ("tabulate/cli.py",),
            tab_comp,
            "Narrow ValueError handling with explicit domain error propagation.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N11",
            "python-tabulate",
            "Clean formatting whitespace adjustment in tabulate/cli.py",
            False,
            (),
            _d(tabulate, "tabulate/cli.py", tab_cli + "\n"),
            ("tabulate/cli.py",),
            tab_comp,
            "Formatting-only change with zero semantic defects.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N12",
            "more-itertools",
            "Clean idiomatic count_matching recipe in recipes.py",
            False,
            (),
            m_comp,
            ("more_itertools/recipes.py",),
            m_comp,
            "Minimal idiomatic generator helper.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N13",
            "more-itertools",
            "Clean generator helper with clear docstring in recipes.py",
            False,
            (),
            _d(
                mit,
                "more_itertools/recipes.py",
                m_recipes.rstrip()
                + "\n\n\ndef iter_non_empty(iterable):\n"
                + '    """Yield truthy non-empty items in order."""\n'
                + "    for item in iterable:\n"
                + "        if item:\n"
                + "            yield item\n",
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "Clean idiomatic generator.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N14",
            "more-itertools",
            "Clean public boundary guard on new helper in recipes.py",
            False,
            (),
            _d(
                mit,
                "more_itertools/recipes.py",
                m_recipes.rstrip()
                + "\n\n\ndef take_bounded(limit: int, iterable):\n"
                + '    """Return up to limit elements from iterable."""\n'
                + "    if limit < 0:\n"
                + "        raise ValueError('limit must be non-negative')\n"
                + "    return take(limit, iterable)\n",
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "Clean public boundary guard on a simple new helper.",
        )
    )
    cases.append(
        FreshHoldoutCase(
            "E10N15",
            "more-itertools",
            "Clean helper reusing existing prepend/take primitives in recipes.py",
            False,
            (),
            _d(
                mit,
                "more_itertools/recipes.py",
                m_recipes.rstrip()
                + "\n\n\ndef head_with_default(iterable, default):\n"
                + '    """Return the first element of iterable or default if empty."""\n'
                + "    return next(iter(iterable), default)\n",
            ),
            ("more_itertools/recipes.py",),
            m_comp,
            "Concise stdlib-idiomatic helper.",
        )
    )

    return cases


def _export_table(stem: str, report: dict[str, object], rows: list[dict[str, object]]) -> None:
    EXPORT_DIR.mkdir(parents=True, exist_ok=True)
    (EXPORT_DIR / f"{stem}.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if rows:
        with (EXPORT_DIR / f"{stem}.jsonl").open("w", encoding="utf-8") as jf:
            for row in rows:
                jf.write(json.dumps(row, sort_keys=True) + "\n")
        fieldnames = list(rows[0].keys())
        with (EXPORT_DIR / f"{stem}.csv").open("w", encoding="utf-8", newline="") as cf:
            w = csv.DictWriter(cf, fieldnames=fieldnames)
            w.writeheader()
            for row in rows:
                w.writerow(
                    {k: (json.dumps(v) if isinstance(v, list) else v) for k, v in row.items()}
                )


def run_all() -> dict[str, object]:
    policy = load_policy(REPO_ROOT / "policies/default.yaml")
    evaluator = QualityEvaluator()
    phase9c_sha = hashlib.sha256(PHASE9C_FROZEN_SCRIPT.read_bytes()).hexdigest()

    repo_manifest_entries: list[dict[str, object]] = []
    phase10b_rows: list[dict[str, object]] = []
    bench_rows: list[dict[str, object]] = []
    extracted_dirs: dict[str, Path] = {}

    with tempfile.TemporaryDirectory(prefix="fb_phase10_") as td:
        tp = Path(td)
        data_dir = tp / "data"
        svc = ApplicationService(
            settings=load_settings(
                workspace_root=REPO_ROOT,
                data_dir=data_dir,
                runner_mode=IsolationMode.DOCKER_VM_ISOLATED.value,
            )
        )

        # 10B + 10F: Ingest, verify baseline in Docker VM, build AST graph, discover opportunities, benchmark 5x replays.
        for spec in EXTERNAL_REPOS:
            store_bytes_before = _dir_bytes(data_dir)
            t_imp0 = time.monotonic()
            imp = svc.import_repository(
                spec.url,
                commit=spec.commit_sha,
                isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
            )
            import_wall_s = round(time.monotonic() - t_imp0, 3)
            store_bytes_after = _dir_bytes(data_dir)

            repo_obj = imp["repository"]
            env_obj = imp["environment"]
            base_obj = imp["baseline"]
            assert (
                isinstance(repo_obj, dict)
                and isinstance(env_obj, dict)
                and isinstance(base_obj, dict)
            )
            assert repo_obj["import_status"] == "READY", (
                f"{spec.name} failed Docker VM baseline: {repo_obj.get('error_message')}"
            )
            snap_hash = str(repo_obj["snapshot_artifact_hash"])
            _, snap_bytes = svc.get_artifact(snap_hash, scope=AccessScope.OPERATOR)
            ext_dir = tp / f"snap_{spec.name}"
            _extract_snapshot_tar(snap_bytes, ext_dir)
            extracted_dirs[spec.name] = ext_dir

            # Measure AST graph build + pure AST opportunity discovery explicitly.
            t_g0 = time.monotonic()
            src_roots = (
                [str(x) for x in repo_obj["source_roots"]]
                if isinstance(repo_obj["source_roots"], list)
                else ["."]
            )
            graph = analyze_repository(ext_dir, src_roots)
            graph_wall_s = round(time.monotonic() - t_g0, 3)

            t_o0 = time.monotonic()
            opps = select_opportunities(graph, count=5, seed=42, use_recorded_catalog=False)
            opp_wall_s = round(time.monotonic() - t_o0, 4)

            # Measure 5 repeated clean Docker VM baseline runs for 10F operational repeatability.
            env_spec = EnvironmentSpec.model_validate(env_obj)
            limits = ResourceLimits(timeout_seconds=90, memory_mb=1024, cpu_count=1, pid_limit=128)
            replay_durations: list[float] = []
            outcome_hashes: list[str] = []
            for run_idx in range(5):
                t_r0 = time.monotonic()
                rep, _ = svc.runner_client.run_and_record(
                    ExecutionRequest(
                        snapshot_dir=ext_dir,
                        test_argv=env_spec.test_argv,
                        limits=limits,
                        isolation_mode=IsolationMode.DOCKER_VM_ISOLATED,
                        env_id=env_spec.id,
                    ),
                    role=f"phase10f_replay_{run_idx + 1}",
                    task_id=None,
                    task_version=None,
                )
                replay_durations.append(round(time.monotonic() - t_r0, 3))
                assert rep.exit_code == 0 and rep.failed_count == 0 and rep.error_count == 0, (
                    f"{spec.name} replay {run_idx + 1} failed: exit={rep.exit_code} "
                    f"passed={rep.passed_count} failed={rep.failed_count} err={rep.error_count} "
                    f"timed_out={rep.timed_out} infra={rep.infra_error} "
                    f"stderr={rep.stderr_excerpt[-400:]!r} stdout={rep.stdout_excerpt[-400:]!r}"
                )
                norm = sorted((o.node_id, o.outcome) for o in rep.test_outcomes)
                outcome_hashes.append(hashlib.sha256(json.dumps(norm).encode("utf-8")).hexdigest())

            repeatability_exact = len(set(outcome_hashes)) == 1

            repo_manifest_entries.append(
                {
                    "name": spec.name,
                    "url": spec.url,
                    "commit_sha": str(repo_obj["commit_sha"]),
                    "tree_hash": str(repo_obj["tree_hash"]),
                    "license": str(repo_obj["license"]),
                    "domain": spec.domain,
                    "source_roots": src_roots,
                    "isolation_mode": IsolationMode.DOCKER_VM_ISOLATED.value,
                    "docker_image": str(env_obj.get("image_digest") or "forgebench-runner:py312"),
                    "upstream_tests_passed": int(base_obj["passed_count"]),
                    "upstream_tests_failed": int(base_obj["failed_count"]),
                    "upstream_tests_errors": int(base_obj["error_count"]),
                    "ast_file_count": len(graph.files),
                    "ast_symbol_count": len(graph.symbols),
                    "ast_edge_count": len(graph.edges),
                    "discovered_opportunities": [
                        {
                            "opportunity_id": o.opportunity_id,
                            "family_hint": o.family_hint,
                            "category": o.category.value,
                            "target_paths": o.target_paths,
                            "evidence_score": o.evidence_score,
                        }
                        for o in opps
                    ],
                }
            )

            phase10b_rows.append(
                {
                    "repo": spec.name,
                    "url": spec.url,
                    "commit_sha": str(repo_obj["commit_sha"]),
                    "license": str(repo_obj["license"]),
                    "domain": spec.domain,
                    "import_status": str(repo_obj["import_status"]),
                    "upstream_tests_passed": int(base_obj["passed_count"]),
                    "ast_files": len(graph.files),
                    "ast_symbols": len(graph.symbols),
                    "ast_edges": len(graph.edges),
                    "opportunities_discovered": len(opps),
                    "distinct_categories": len({o.category.value for o in opps}),
                    "used_recorded_catalog": False,
                }
            )

            bench_rows.append(
                {
                    "repo": spec.name,
                    "upstream_tests": int(base_obj["passed_count"]),
                    "import_and_baseline_wall_seconds": import_wall_s,
                    "ast_graph_build_seconds": graph_wall_s,
                    "opportunity_discovery_seconds": opp_wall_s,
                    "docker_replay_min_seconds": min(replay_durations),
                    "docker_replay_median_seconds": round(statistics.median(replay_durations), 3),
                    "docker_replay_max_seconds": max(replay_durations),
                    "docker_replay_exact_match_5x": repeatability_exact,
                    "artifact_store_delta_bytes": store_bytes_after - store_bytes_before,
                    "snapshot_archive_bytes": len(snap_bytes),
                }
            )

        # Write immutable external repository provenance manifest (10B).
        manifest_payload: dict[str, object] = {
            "manifest_version": 1,
            "generated_at": "2026-12-05",
            "policy_id": policy.policy_id,
            "policy_hash": policy.policy_hash(),
            "docker_image": "forgebench-runner:py312",
            "repositories": repo_manifest_entries,
        }
        MANIFEST_PATH.write_text(json.dumps(manifest_payload, indent=2) + "\n", encoding="utf-8")

        phase10b_report: dict[str, object] = {
            "experiment": "phase10b_external_github_repositories",
            "status": "COMPLETED",
            "repository_count": len(phase10b_rows),
            "total_upstream_tests_passed": sum(
                int(str(r["upstream_tests_passed"])) for r in phase10b_rows
            ),
            "total_opportunities_discovered": sum(
                int(str(r["opportunities_discovered"])) for r in phase10b_rows
            ),
            "rows": phase10b_rows,
        }
        _export_table("phase10b_external_repos", phase10b_report, phase10b_rows)

        # 10E: Fresh 30-patch quality holdout on the 3 independent external public GitHub repos.
        fresh_cases = _build_phase10e_fresh_holdout(extracted_dirs)
        q_rows: list[dict[str, object]] = []
        ev_cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}
        sz_cm = {"tp": 0, "fp": 0, "fn": 0, "tn": 0}

        for case in fresh_cases:
            rdir = extracted_dirs[case.repo_name]
            comp_rep = evaluator.analyze(
                base_snapshot_dir=rdir,
                patch_text=case.comparator_patch,
                policy=policy,
                profile="reference",
                allow_out_of_scope_inspection=True,
            )
            comp_vol = max(1, comp_rep.minimality.production_semantic_edits)

            examples: list[dict[str, object]] = (
                [
                    {"raw": "TOML-SAMPLE-ALPHA-91", "port": 8081},
                    {"raw": "TOML-SAMPLE-BETA-92", "port": 9092},
                ]
                if case.case_id == "E10P08"
                else []
            )
            contract = TaskContract(
                family_id=f"ext-{case.repo_name}-{case.case_id.lower()}",
                category=TaskCategory.FEATURE,
                objective=f"External quality audit case {case.case_id} on {case.repo_name}",
                allowed_paths=list(case.allowed_paths),
                requirements=[
                    RequirementSpec(
                        id="R01",
                        behavior="Implement clean behavioral change on external repository.",
                        oracle="Public behavior verified by unit tests.",
                        evidence=[case.allowed_paths[0]],
                        examples=examples,
                    )
                ],
                base_commit="0" * 40,
                quality_policy=policy.policy_hash(),
            )
            q_rep = evaluator.analyze(
                base_snapshot_dir=rdir,
                patch_text=case.patch_text,
                policy=policy,
                contract=contract,
                reference_volumes=[comp_vol],
                profile="candidate",
                allow_out_of_scope_inspection=True,
            )
            obs_rules = sorted({f.rule_id for f in q_rep.findings})
            flagged = q_rep.status.value != "PASS"
            ratio = q_rep.minimality.ratio_to_comparator
            size_flagged = ratio is not None and ratio > 2.0

            if case.is_defect and flagged:
                ev_cm["tp"] += 1
            elif (not case.is_defect) and flagged:
                ev_cm["fp"] += 1
            elif case.is_defect and not flagged:
                ev_cm["fn"] += 1
            else:
                ev_cm["tn"] += 1

            if case.is_defect and size_flagged:
                sz_cm["tp"] += 1
            elif (not case.is_defect) and size_flagged:
                sz_cm["fp"] += 1
            elif case.is_defect and not size_flagged:
                sz_cm["fn"] += 1
            else:
                sz_cm["tn"] += 1

            matched = (
                (flagged and all(r in obs_rules for r in case.expected_rules))
                if case.is_defect
                else (not flagged)
            )
            q_rows.append(
                {
                    "case_id": case.case_id,
                    "repo": case.repo_name,
                    "title": case.title,
                    "is_defect": case.is_defect,
                    "expected_rules": list(case.expected_rules),
                    "observed_rules": obs_rules,
                    "quality_status": q_rep.status.value,
                    "composite_score": q_rep.composite_score,
                    "semantic_edits": q_rep.minimality.production_semantic_edits,
                    "ratio": ratio,
                    "matched": matched,
                    "rationale": case.rationale,
                }
            )

        def _metrics(cm: dict[str, int]) -> dict[str, float | int]:
            prec = cm["tp"] / max(1, cm["tp"] + cm["fp"])
            rec = cm["tp"] / max(1, cm["tp"] + cm["fn"])
            f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) > 0 else 0.0
            fpr = cm["fp"] / max(1, cm["fp"] + cm["tn"])
            return {
                **cm,
                "precision": round(prec, 4),
                "recall": round(rec, 4),
                "f1": round(f1, 4),
                "false_positive_rate": round(fpr, 4),
            }

        phase10e_report: dict[str, object] = {
            "experiment": "phase10e_fresh_external_repo_quality_holdout",
            "status": "COMPLETED",
            "label_provenance": {
                "authored_by": "forgebench_phase10_agent",
                "frozen_at": "2026-12-05",
                "independent_human_annotator": False,
                "caveat": "Patches and labels were constructed by the evaluation agent against independent upstream GitHub codebases; external human annotation remains recommended for publication.",
                "phase9c_holdout_unchanged_sha256": phase9c_sha,
            },
            "external_repos": [s.name for s in EXTERNAL_REPOS],
            "total_patches": len(q_rows),
            "positive_defects": sum(1 for r in q_rows if r["is_defect"]),
            "negative_controls": sum(1 for r in q_rows if not r["is_defect"]),
            "evidence_rules_metrics": _metrics(ev_cm),
            "size_only_baseline_metrics": _metrics(sz_cm),
            "mismatches": [r for r in q_rows if not r["matched"]],
            "rows": q_rows,
        }
        _export_table("phase10e_fresh_quality_holdout", phase10e_report, q_rows)

        # 10F: Operational benchmarks summary (measured infrastructure + explicitly BLOCKED LLM cost metrics).
        peak_rss_kb = int(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        phase10f_report: dict[str, object] = {
            "experiment": "phase10f_operational_benchmarks",
            "status": "PARTIAL_LLM_BLOCKED",
            "measured_infrastructure": {
                "isolation_mode": IsolationMode.DOCKER_VM_ISOLATED.value,
                "docker_image": "forgebench-runner:py312",
                "total_data_dir_bytes": _dir_bytes(data_dir),
                "host_process_peak_rss_bytes": peak_rss_kb,
                "per_repository": bench_rows,
            },
            "blocked_llm_operational_metrics": {
                "status": "BLOCKED",
                "reason": "No live LLM API key configured in environment; model_calls_per_certified_task, cost_per_certified_task_usd, and live generation_latency require genuine provider execution.",
            },
        }
        _export_table("phase10f_operational_benchmarks", phase10f_report, bench_rows)

    return {
        "phase10b": {k: v for k, v in phase10b_report.items() if k != "rows"},
        "phase10e": {
            "total_patches": phase10e_report["total_patches"],
            "evidence_rules_metrics": phase10e_report["evidence_rules_metrics"],
            "size_only_baseline_metrics": phase10e_report["size_only_baseline_metrics"],
            "mismatches": phase10e_report["mismatches"],
        },
        "phase10f": phase10f_report["measured_infrastructure"],
    }


if __name__ == "__main__":
    summary = run_all()
    print(json.dumps(summary, indent=2))
