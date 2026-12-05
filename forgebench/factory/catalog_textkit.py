"""Recorded deterministic task blueprints grounded in fixtures/repos/textkit."""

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
    after = before.rstrip() + "\n\n" + addition.lstrip()
    return build_unified_diff(rel_path, before, after)


def build_textkit_blueprint(
    opportunity_id: str,
    *,
    snapshot_dir: Path,
    base_commit: str,
    policy_hash: str,
) -> dict[str, object] | None:
    if opportunity_id == "textkit-template-defaults":
        return _template_defaults(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-level-allowlist-validation":
        return _level_allowlist(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-top-terms-bug-repair":
        return _top_terms_bug(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-jsonl-export-persistence":
        return _jsonl_persistence(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-filter-records-api":
        return _filter_records(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-duplicate-key-validation":
        return _duplicate_key(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-unicode-summary-badges":
        return _unicode_badges(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-stopwords-api":
        return _stopwords_api(snapshot_dir, base_commit, policy_hash)
    if opportunity_id == "textkit-missing-symbol-invalid":
        return _missing_symbol(base_commit, policy_hash)
    if opportunity_id == "textkit-duplicate-template-check":
        return _duplicate_template(snapshot_dir, base_commit, policy_hash)
    return None


def _template_defaults(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="template-defaults",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Support {{ key | default_value }} fallback syntax in render_template",
        allowed_paths=["src/textkit/formatter.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="render_template resolves {{ key | fallback }} to str(variables[key]) when present and non-None, otherwise trimmed fallback text.",
                oracle="rendered string returned by render_template",
                evidence=["src/textkit/formatter.py:render_template"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="Placeholders without a fallback still raise KeyError when missing from variables.",
                oracle="KeyError raised for missing required placeholder",
                evidence=["src/textkit/formatter.py:render_template"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="format_summary_line preserves literal U+2014 separator output."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Do not silently convert missing required variables to empty string.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old = """PLACEHOLDER_RE = re.compile(r"\\{\\{\\s*([a-zA-Z_][a-zA-Z0-9_]*)\\s*\\}\\}")


def render_template(template: str, variables: dict[str, object]) -> str:
    \"\"\"Substitute {{ key }} placeholders strictly, raising KeyError for missing keys.\"\"\"

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in variables:
            raise KeyError(f"Missing template variable: {name}")
        return str(variables[name])

    return PLACEHOLDER_RE.sub(_replace, template)"""
    new_a = """PLACEHOLDER_RE = re.compile(
    r"\\{\\{\\s*([a-zA-Z_][a-zA-Z0-9_]*)(?:\\s*\\|\\s*([^}]*?))?\\s*\\}\\}"
)


def render_template(template: str, variables: dict[str, object]) -> str:
    \"\"\"Substitute {{ key }} or {{ key | default }} placeholders.\"\"\"

    def _replace(match: re.Match[str]) -> str:
        name = match.group(1)
        default_val = match.group(2)
        if name in variables and variables[name] is not None:
            return str(variables[name])
        if default_val is not None:
            return default_val.strip()
        raise KeyError(f"Missing template variable: {name}")

    return PLACEHOLDER_RE.sub(_replace, template)"""
    new_b = """PLACEHOLDER_RE = re.compile(r"\\{\\{\\s*([a-zA-Z_][a-zA-Z0-9_]*)(?:\\s*\\|([^}]*))?\\s*\\}\\}")


def render_template(template: str, variables: dict[str, object]) -> str:
    \"\"\"Render placeholders with optional pipe fallback values.\"\"\"

    def _substitute(m: re.Match[str]) -> str:
        key = m.group(1)
        fallback = m.group(2)
        value = variables.get(key)
        if key in variables and value is not None:
            return str(value)
        if fallback is None:
            raise KeyError(f"Missing template variable: {key}")
        return fallback.strip()

    return PLACEHOLDER_RE.sub(_substitute, template)"""
    qa = '''"""Acceptance tests for template-defaults."""

import pytest
from textkit.formatter import format_summary_line, render_template


def test_r01_r02_template_defaults() -> None:
    assert render_template("Hi {{ name | guest }}!", {}) == "Hi guest!"
    assert render_template("Hi {{ name | guest }}!", {"name": None}) == "Hi guest!"
    assert render_template("Hi {{ name | guest }}!", {"name": "Ada"}) == "Hi Ada!"
    with pytest.raises(KeyError):
        render_template("Hi {{ required }}!", {})
    assert format_summary_line("T", "OK", "done") == "T [OK] \\u2014 done"
'''
    holdout = '''"""Holdout tests for template-defaults."""

from textkit.formatter import render_template


def test_holdout_zero_and_empty_default() -> None:
    assert render_template("Count={{ n | 99 }}", {"n": 0}) == "Count=0"
    assert render_template("Tag=[{{ tag | }}]", {}) == "Tag=[]"
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/textkit/formatter.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/textkit/formatter.py", old, new_b),
        "qa_test_path": "tests/test_generated_template_defaults.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_template_defaults.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_template_defaults"],
            "R02": ["test_r01_r02_template_defaults"],
            "I01": ["test_r01_r02_template_defaults"],
            "C01": ["test_r01_r02_template_defaults"],
        },
        "semantic_mutants": [
            {
                "operator_name": "ignore_fallback",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Never use default_val",
                "find": "if default_val is not None:",
                "replace": "if False:",
                "witness": "Fallback raises KeyError.",
            },
            {
                "operator_name": "ignore_none_check",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Render literal 'None' instead of fallback",
                "find": "and variables[name] is not None",
                "replace": "and True",
                "witness": "None renders as 'None'.",
            },
            {
                "operator_name": "suppress_keyerror",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Return empty string on missing required key",
                "find": 'raise KeyError(f"Missing template variable: {name}")',
                "replace": 'return ""',
                "witness": "Missing required key silently empty.",
            },
            {
                "operator_name": "always_fallback",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Always use fallback even when key present",
                "find": "if name in variables and variables[name] is not None:",
                "replace": "if False:",
                "witness": "Present variable overridden by fallback.",
            },
            {
                "operator_name": "untrimmed_fallback",
                "requirement_id": "R01",
                "critical": False,
                "path": "src/textkit/formatter.py",
                "description": "Keep whitespace around fallback",
                "find": "return default_val.strip()",
                "replace": 'return " " + default_val',
                "witness": "Untrimmed spaces in output.",
            },
        ],
    }


def _level_allowlist(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="level-allowlist-validation",
        category=TaskCategory.INPUT_VALIDATION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Validate log levels in parse_kv_line against standard levels DEBUG, INFO, WARN, ERROR, CRITICAL",
        allowed_paths=["src/textkit/parser.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="parse_kv_line normalizes level to uppercase and raises LogParseError if level is not in {DEBUG, INFO, WARN, ERROR, CRITICAL}.",
                oracle="LogParseError raised on invalid level; uppercase LogRecord.level on valid level",
                evidence=["src/textkit/parser.py:parse_kv_line"],
            )
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="Valid INFO/ERROR log parsing remains unchanged.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Accept case-insensitive valid level names.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old = """    level = parsed.pop("level").upper()
    message = parsed.pop("msg")
    return LogRecord(level=level, message=message, fields=parsed)"""
    new_a = """    level = parsed.pop("level").upper()
    if level not in {"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}:
        raise LogParseError(f"Unsupported log level: {level}")
    message = parsed.pop("msg")
    return LogRecord(level=level, message=message, fields=parsed)"""
    new_b = """    allowed_levels = ("DEBUG", "INFO", "WARN", "ERROR", "CRITICAL")
    level = parsed.pop("level").strip().upper()
    if level not in allowed_levels:
        raise LogParseError(f"Invalid log level '{level}'")
    message = parsed.pop("msg")
    return LogRecord(level=level, message=message, fields=parsed)"""
    qa = '''"""Acceptance tests for level-allowlist-validation."""

import pytest
from textkit.parser import LogParseError, parse_kv_line


def test_r01_level_allowlist() -> None:
    for lvl in ("debug", "INFO", "warn", "Error", "critical"):
        rec = parse_kv_line(f'level={lvl} msg="ok"')
        assert rec.level == lvl.upper()
    with pytest.raises(LogParseError):
        parse_kv_line('level=trace msg="bad"')
'''
    holdout = '''"""Holdout tests for level-allowlist-validation."""

import pytest
from textkit.parser import LogParseError, parse_kv_line


def test_holdout_empty_and_unknown_level() -> None:
    with pytest.raises(LogParseError):
        parse_kv_line('level= msg="bad"')
    with pytest.raises(LogParseError):
        parse_kv_line('level=WARNING msg="bad"')
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/textkit/parser.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/textkit/parser.py", old, new_b),
        "qa_test_path": "tests/test_generated_level_allowlist.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_level_allowlist.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_level_allowlist"],
            "I01": ["test_r01_level_allowlist"],
            "C01": ["test_r01_level_allowlist"],
        },
        "semantic_mutants": [
            {
                "operator_name": "skip_allowlist",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Disable level allowlist",
                "find": 'if level not in {"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}:',
                "replace": "if False:",
                "witness": "trace accepted.",
            },
            {
                "operator_name": "drop_warn",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Remove WARN from allowlist",
                "find": '{"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}',
                "replace": '{"DEBUG", "INFO", "ERROR", "CRITICAL"}',
                "witness": "WARN rejected.",
            },
            {
                "operator_name": "drop_debug",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Remove DEBUG from allowlist",
                "find": '{"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}',
                "replace": '{"INFO", "WARN", "ERROR", "CRITICAL"}',
                "witness": "DEBUG rejected.",
            },
            {
                "operator_name": "drop_critical",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Remove CRITICAL from allowlist",
                "find": '{"DEBUG", "INFO", "WARN", "ERROR", "CRITICAL"}',
                "replace": '{"DEBUG", "INFO", "WARN", "ERROR"}',
                "witness": "CRITICAL rejected.",
            },
            {
                "operator_name": "no_uppercase",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Do not uppercase level",
                "find": 'level = parsed.pop("level").upper()',
                "replace": 'level = parsed.pop("level")',
                "witness": "Lowercase info fails.",
            },
        ],
    }


def _top_terms_bug(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    old_clean = "    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]"
    mutated = "    return sorted(counts.items(), key=lambda pair: -pair[1])[:limit]"
    mutated_base_patch = _replace_snippet(snapshot_dir, "src/textkit/stats.py", old_clean, mutated)
    before_mut = (
        (snapshot_dir / "src/textkit/stats.py")
        .read_text(encoding="utf-8")
        .replace(old_clean, mutated, 1)
    )
    ref_a = build_unified_diff(
        "src/textkit/stats.py", before_mut, before_mut.replace(mutated, old_clean, 1)
    )
    ref_b = build_unified_diff(
        "src/textkit/stats.py",
        before_mut,
        before_mut.replace(
            mutated,
            "    return sorted(sorted(counts.items(), key=lambda t: t[0]), key=lambda pair: -pair[1])[:limit]",
            1,
        ),
    )
    contract = TaskContract(
        family_id="top-terms-bug-repair",
        category=TaskCategory.BUG_REPAIR,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        mutated_base_patch=mutated_base_patch,
        objective="Repair alphabetical tie-breaking defect in top_terms (synthetic defect)",
        allowed_paths=["src/textkit/stats.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="top_terms orders equal-frequency words alphabetically ascending regardless of input appearance order.",
                oracle="list of (word, count) tuples returned by top_terms",
                evidence=["src/textkit/stats.py:top_terms"],
            )
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Higher frequency words remain ordered before lower frequency words.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01", behavior="limit <= 0 returns empty list.", kind="compatibility"
            )
        ],
        quality_policy=policy_hash,
    )
    qa = '''"""Acceptance tests for top-terms-bug-repair."""

from textkit.stats import top_terms


def test_r01_top_terms_alphabetical_tiebreak() -> None:
    assert top_terms(["Zeta alpha zeta Alpha"], limit=2) == [("alpha", 2), ("zeta", 2)]
    assert top_terms(["c b a"], limit=2) == [("a", 1), ("b", 1)]
    assert top_terms(["x"], limit=0) == []
    assert top_terms(["a b"], limit=-1) == []
'''
    holdout = '''"""Holdout tests for top-terms-bug-repair."""

from textkit.stats import top_terms


def test_holdout_case_insensitive_tiebreak() -> None:
    assert top_terms(["Mango Apple banana"], limit=3) == [("apple", 1), ("banana", 1), ("mango", 1)]
'''
    return {
        "contract": contract,
        "reference_a": ref_a,
        "reference_b": ref_b,
        "qa_test_path": "tests/test_generated_top_terms_bug.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_top_terms_bug.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_top_terms_alphabetical_tiebreak"],
            "I01": ["test_r01_top_terms_alphabetical_tiebreak"],
            "C01": ["test_r01_top_terms_alphabetical_tiebreak"],
        },
        "semantic_mutants": [
            {
                "operator_name": "drop_tiebreak",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Remove secondary alphabetical key",
                "find": "(-pair[1], pair[0])",
                "replace": "-pair[1]",
                "witness": "zeta appears before alpha.",
            },
            {
                "operator_name": "ascending_freq",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Sort lowest frequency first",
                "find": "(-pair[1], pair[0])",
                "replace": "(pair[1], pair[0])",
                "witness": "Lowest frequency returned first.",
            },
            {
                "operator_name": "ignore_limit",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Ignore limit slice",
                "find": "[:limit]",
                "replace": "",
                "witness": "Returns more than limit items.",
            },
            {
                "operator_name": "allow_negative_limit",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Do not guard negative limit",
                "find": "if limit <= 0:",
                "replace": "if limit < -5:",
                "witness": "limit=-1 slices [:-1] instead of returning [].",
            },
            {
                "operator_name": "case_sensitive",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Skip lowercasing",
                "find": "text.lower()",
                "replace": "text",
                "witness": "Case not normalized.",
            },
        ],
    }


def _jsonl_persistence(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="jsonl-export-persistence",
        category=TaskCategory.PERSISTENCE,
        difficulty_estimate=DifficultyEstimate.MEDIUM,
        base_commit=base_commit,
        objective="Add dumps_jsonl and loads_jsonl helpers for LogRecord serialization",
        allowed_paths=["src/textkit/parser.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="dumps_jsonl(records) serializes each LogRecord as one deterministic JSON line with level, message, and fields.",
                oracle="JSONL string output",
                evidence=["src/textkit/parser.py:parse_log_lines"],
            ),
            RequirementSpec(
                id="R02",
                priority="mandatory",
                behavior="loads_jsonl(text) restores list[LogRecord], skipping blank lines and raising LogParseError on invalid JSON or missing keys.",
                oracle="list[LogRecord] or LogParseError",
                evidence=["src/textkit/parser.py:parse_log_lines"],
            ),
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="Existing key=value parsing functions remain unchanged."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Round-trip preserves all fields dictionaries accurately.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    src = (snapshot_dir / "src/textkit/parser.py").read_text(encoding="utf-8")
    with_json = src.replace("import shlex\n", "import json\nimport shlex\n", 1)
    add_a = """
def dumps_jsonl(records: list[LogRecord]) -> str:
    \"\"\"Serialize LogRecord sequence into newline-delimited JSON.\"\"\"
    lines = [
        json.dumps({"level": r.level, "message": r.message, "fields": dict(r.fields)}, sort_keys=True)
        for r in records
    ]
    return "\\n".join(lines) + ("\\n" if lines else "")


def loads_jsonl(text: str) -> list[LogRecord]:
    \"\"\"Deserialize JSONL lines back into LogRecord objects.\"\"\"
    result: list[LogRecord] = []
    for raw in text.splitlines():
        if not raw.strip():
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise LogParseError(f"Invalid JSONL line: {exc}") from exc
        if not isinstance(obj, dict) or "level" not in obj or "message" not in obj:
            raise LogParseError("JSONL entry must include level and message")
        fields = obj.get("fields", {})
        if not isinstance(fields, dict):
            raise LogParseError("JSONL fields must be an object")
        result.append(
            LogRecord(
                level=str(obj["level"]).upper(),
                message=str(obj["message"]),
                fields={str(k): str(v) for k, v in fields.items()},
            )
        )
    return result
"""
    add_b = """
def dumps_jsonl(records: list[LogRecord]) -> str:
    \"\"\"Encode records as JSON lines.\"\"\"
    out: list[str] = []
    for rec in records:
        payload = {"fields": rec.fields, "level": rec.level, "message": rec.message}
        out.append(json.dumps(payload, sort_keys=True))
    return "\\n".join(out) + ("\\n" if out else "")


def loads_jsonl(text: str) -> list[LogRecord]:
    \"\"\"Parse JSON lines into LogRecord instances.\"\"\"
    records: list[LogRecord] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        try:
            data = json.loads(stripped)
        except ValueError as exc:
            raise LogParseError("Malformed JSONL record") from exc
        if not isinstance(data, dict) or "level" not in data or "message" not in data:
            raise LogParseError("Missing required level or message key")
        raw_fields = data.get("fields", {})
        if not isinstance(raw_fields, dict):
            raise LogParseError("fields must be a JSON object")
        records.append(
            LogRecord(
                level=str(data["level"]).upper(),
                message=str(data["message"]),
                fields={str(k): str(v) for k, v in raw_fields.items()},
            )
        )
    return records
"""
    qa = '''"""Acceptance tests for jsonl-export-persistence."""

import pytest
from textkit.parser import LogParseError, LogRecord, dumps_jsonl, loads_jsonl


def test_r01_r02_jsonl_roundtrip() -> None:
    recs = [
        LogRecord(level="INFO", message="started", fields={"port": "8000"}),
        LogRecord(level="ERROR", message="boom", fields={"code": "500"}),
    ]
    encoded = dumps_jsonl(recs)
    assert loads_jsonl(encoded) == recs
    assert loads_jsonl("") == []
    with pytest.raises(LogParseError):
        loads_jsonl("{bad json")
    with pytest.raises(LogParseError):
        loads_jsonl('{"level": "INFO"}')
'''
    holdout = '''"""Holdout tests for jsonl-export-persistence."""

import pytest
from textkit.parser import LogParseError, LogRecord, dumps_jsonl, loads_jsonl


def test_holdout_jsonl_blank_lines_and_bad_fields() -> None:
    rec = LogRecord(level="WARN", message="retry", fields={})
    raw = "\\n" + dumps_jsonl([rec]) + "\\n"
    assert loads_jsonl(raw) == [rec]
    with pytest.raises(LogParseError):
        loads_jsonl('{"level": "INFO", "message": "x", "fields": [1, 2]}')
'''
    return {
        "contract": contract,
        "reference_a": build_unified_diff(
            "src/textkit/parser.py", src, with_json.rstrip() + "\n" + add_a
        ),
        "reference_b": build_unified_diff(
            "src/textkit/parser.py", src, with_json.rstrip() + "\n" + add_b
        ),
        "qa_test_path": "tests/test_generated_jsonl.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_jsonl.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_r02_jsonl_roundtrip"],
            "R02": ["test_r01_r02_jsonl_roundtrip"],
            "I01": ["test_r01_r02_jsonl_roundtrip"],
            "C01": ["test_r01_r02_jsonl_roundtrip"],
        },
        "semantic_mutants": [
            {
                "operator_name": "drop_fields",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Drop fields dict on decode",
                "find": "fields={str(k): str(v) for k, v in fields.items()},",
                "replace": "fields={},",
                "witness": "Fields lost.",
            },
            {
                "operator_name": "skip_missing_key_check",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Allow missing message key",
                "find": 'if not isinstance(obj, dict) or "level" not in obj or "message" not in obj:',
                "replace": "if False:",
                "witness": "Missing message key raises KeyError instead of LogParseError.",
            },
            {
                "operator_name": "skip_json_err",
                "requirement_id": "R02",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Ignore bad JSON line silently",
                "find": 'raise LogParseError(f"Invalid JSONL line: {exc}") from exc',
                "replace": "continue",
                "witness": "Bad JSON silently skipped.",
            },
            {
                "operator_name": "empty_dump",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Return empty string from dumps_jsonl",
                "find": 'return "\\n".join(lines) + ("\\n" if lines else "")',
                "replace": 'return ""',
                "witness": "dumps_jsonl returns empty.",
            },
            {
                "operator_name": "wrong_level_case",
                "requirement_id": "R02",
                "critical": False,
                "path": "src/textkit/parser.py",
                "description": "Lowercase level instead of uppercase",
                "find": 'str(obj["level"]).upper()',
                "replace": 'str(obj["level"]).lower()',
                "witness": "Level lowercased.",
            },
        ],
    }


def _filter_records(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="filter-records-api",
        category=TaskCategory.API_EVOLUTION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Add optional min_level severity threshold to count_by_level",
        allowed_paths=["src/textkit/stats.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="count_by_level(records, min_level=...) filters out records below min_level severity (DEBUG < INFO < WARN < ERROR < CRITICAL) and raises ValueError on unknown min_level.",
                oracle="filtered dict[str, int] or ValueError",
                evidence=["src/textkit/stats.py:count_by_level"],
            )
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Default min_level=None counts all records identically to before.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01", behavior="min_level lookup is case-insensitive.", kind="compatibility"
            )
        ],
        quality_policy=policy_hash,
    )
    old = """def count_by_level(records: Iterable[LogRecord]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for record in records:
        counts[record.level] += 1
    return dict(sorted(counts.items()))"""
    new_a = """LEVEL_ORDER: dict[str, int] = {"DEBUG": 10, "INFO": 20, "WARN": 30, "ERROR": 40, "CRITICAL": 50}


def count_by_level(records: Iterable[LogRecord], *, min_level: str | None = None) -> dict[str, int]:
    min_rank: int | None = None
    if min_level is not None:
        normalized = min_level.strip().upper()
        if normalized not in LEVEL_ORDER:
            raise ValueError(f"Unknown min_level: {min_level}")
        min_rank = LEVEL_ORDER[normalized]
    counts: Counter[str] = Counter()
    for record in records:
        if min_rank is not None and LEVEL_ORDER.get(record.level.upper(), 0) < min_rank:
            continue
        counts[record.level] += 1
    return dict(sorted(counts.items()))"""
    new_b = """SEVERITY_RANK = {"DEBUG": 1, "INFO": 2, "WARN": 3, "ERROR": 4, "CRITICAL": 5}


def count_by_level(records: Iterable[LogRecord], *, min_level: str | None = None) -> dict[str, int]:
    threshold = 0
    if min_level is not None:
        key = min_level.strip().upper()
        if key not in SEVERITY_RANK:
            raise ValueError(f"Unsupported severity level: {min_level}")
        threshold = SEVERITY_RANK[key]
    counts: Counter[str] = Counter()
    for rec in records:
        if threshold and SEVERITY_RANK.get(rec.level.upper(), 0) < threshold:
            continue
        counts[rec.level] += 1
    return dict(sorted(counts.items()))"""
    qa = '''"""Acceptance tests for filter-records-api."""

import pytest
from textkit.parser import LogRecord
from textkit.stats import count_by_level


def test_r01_min_level_filtering() -> None:
    recs = [
        LogRecord("DEBUG", "d"),
        LogRecord("INFO", "i"),
        LogRecord("WARN", "w"),
        LogRecord("ERROR", "e"),
    ]
    assert count_by_level(recs) == {"DEBUG": 1, "ERROR": 1, "INFO": 1, "WARN": 1}
    assert count_by_level(recs, min_level="warn") == {"ERROR": 1, "WARN": 1}
    with pytest.raises(ValueError):
        count_by_level(recs, min_level="UNKNOWN")
'''
    holdout = '''"""Holdout tests for filter-records-api."""

from textkit.parser import LogRecord
from textkit.stats import count_by_level


def test_holdout_critical_threshold() -> None:
    recs = [LogRecord("ERROR", "e"), LogRecord("CRITICAL", "c")]
    assert count_by_level(recs, min_level="CRITICAL") == {"CRITICAL": 1}
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/textkit/stats.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/textkit/stats.py", old, new_b),
        "qa_test_path": "tests/test_generated_filter_records.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_filter_records.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_min_level_filtering"],
            "I01": ["test_r01_min_level_filtering"],
            "C01": ["test_r01_min_level_filtering"],
        },
        "semantic_mutants": [
            {
                "operator_name": "strict_lte_filter",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Exclude min_level itself",
                "find": "< min_rank:",
                "replace": "<= min_rank:",
                "witness": "WARN excluded when min_level='warn'.",
            },
            {
                "operator_name": "skip_filter",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Do not filter records",
                "find": "if min_rank is not None and LEVEL_ORDER.get(record.level.upper(), 0) < min_rank:",
                "replace": "if False:",
                "witness": "DEBUG included under min_level='warn'.",
            },
            {
                "operator_name": "skip_unknown_err",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Ignore unknown min_level",
                "find": 'raise ValueError(f"Unknown min_level: {min_level}")',
                "replace": "return {}",
                "witness": "Unknown min_level returns empty dict instead of ValueError.",
            },
            {
                "operator_name": "no_upper_min",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Skip uppercase on min_level",
                "find": "normalized = min_level.strip().upper()",
                "replace": "normalized = min_level.strip()",
                "witness": "Lowercase 'warn' raises ValueError.",
            },
            {
                "operator_name": "invert_filter",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Keep only lower severities",
                "find": "< min_rank:",
                "replace": "> min_rank:",
                "witness": "Higher severities dropped.",
            },
        ],
    }


def _duplicate_key(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="duplicate-key-validation",
        category=TaskCategory.INPUT_VALIDATION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Reject duplicate keys within a single key=value log line in parse_kv_line",
        allowed_paths=["src/textkit/parser.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="parse_kv_line raises LogParseError if any key (including level, msg, or extra field) appears more than once on the same line.",
                oracle="LogParseError raised on duplicate key",
                evidence=["src/textkit/parser.py:parse_kv_line"],
            )
        ],
        invariants=[
            InvariantSpec(id="I01", behavior="Unique-key log lines parse identically to before.")
        ],
        constraints=[
            ConstraintSpec(
                id="C01", behavior="Keep parse_kv_line return type unchanged.", kind="compatibility"
            )
        ],
        quality_policy=policy_hash,
    )
    old = """        if not key:
            raise LogParseError("Empty key in log line")
        parsed[key] = value"""
    new_a = """        if not key:
            raise LogParseError("Empty key in log line")
        if key in parsed:
            raise LogParseError(f"Duplicate key in log line: {key}")
        parsed[key] = value"""
    new_b = """        if not key:
            raise LogParseError("Empty key in log line")
        if parsed.get(key) is not None:
            raise LogParseError(f"Key '{key}' specified multiple times")
        parsed[key] = value"""
    qa = '''"""Acceptance tests for duplicate-key-validation."""

import pytest
from textkit.parser import LogParseError, parse_kv_line


def test_r01_duplicate_key_rejected() -> None:
    with pytest.raises(LogParseError):
        parse_kv_line('level=info msg="a" port=80 port=443')
    with pytest.raises(LogParseError):
        parse_kv_line('level=info level=error msg="a"')
    rec = parse_kv_line('level=info msg="ok" port=80')
    assert rec.fields == {"port": "80"}
'''
    holdout = '''"""Holdout tests for duplicate-key-validation."""

import pytest
from textkit.parser import LogParseError, parse_kv_line


def test_holdout_duplicate_msg_key() -> None:
    with pytest.raises(LogParseError):
        parse_kv_line('level=info msg="first" msg="second"')
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/textkit/parser.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/textkit/parser.py", old, new_b),
        "qa_test_path": "tests/test_generated_dup_key.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_dup_key.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_duplicate_key_rejected"],
            "I01": ["test_r01_duplicate_key_rejected"],
            "C01": ["test_r01_duplicate_key_rejected"],
        },
        "semantic_mutants": [
            {
                "operator_name": "skip_dup_check",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Ignore duplicate keys",
                "find": 'if key in parsed:\n            raise LogParseError(f"Duplicate key in log line: {key}")',
                "replace": "if False:\n            raise LogParseError('dup')",
                "witness": "Duplicate port accepted.",
            },
            {
                "operator_name": "reject_unique",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Reject first key",
                "find": "if key in parsed:",
                "replace": "if key not in parsed:",
                "witness": "Unique key rejected.",
            },
            {
                "operator_name": "only_check_level",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Only reject duplicate level",
                "find": "if key in parsed:",
                "replace": 'if key == "level" and key in parsed:',
                "witness": "Duplicate port accepted.",
            },
            {
                "operator_name": "only_check_port",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Only reject duplicate port",
                "find": "if key in parsed:",
                "replace": 'if key == "port" and key in parsed:',
                "witness": "Duplicate level accepted.",
            },
            {
                "operator_name": "skip_store",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/textkit/parser.py",
                "description": "Do not assign parsed[key]",
                "find": "parsed[key] = value",
                "replace": "pass",
                "witness": "Parsed dict empty.",
            },
        ],
    }


def _unicode_badges(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="unicode-summary-badges",
        category=TaskCategory.FEATURE,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Support optional tags list in format_summary_line while preserving U+2014 runtime separator",
        allowed_paths=["src/textkit/formatter.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="format_summary_line(title, status, detail, tags=...) appends ' (#t1, #t2)' when non-empty tags are passed while keeping '{title} [{status}] \\u2014 {detail}'.",
                oracle="exact string returned by format_summary_line",
                evidence=["src/textkit/formatter.py:format_summary_line"],
            )
        ],
        invariants=[
            InvariantSpec(
                id="I01",
                behavior="Calling format_summary_line without tags returns exact prior output with U+2014.",
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Preserve literal Unicode U+2014 runtime separator.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old = """def format_summary_line(title: str, status: str, detail: str) -> str:
    \"\"\"Format a user-facing summary preserving literal Unicode typography.\"\"\"
    return f"{title} [{status}] \\u2014 {detail}\""""
    new_a = """def format_summary_line(
    title: str, status: str, detail: str, *, tags: list[str] | None = None
) -> str:
    \"\"\"Format a user-facing summary preserving literal Unicode typography.\"\"\"
    base = f"{title} [{status}] \\u2014 {detail}"
    cleaned = [t.strip() for t in (tags or []) if t.strip()]
    if not cleaned:
        return base
    suffix = ", ".join(f"#{t}" for t in cleaned)
    return f"{base} ({suffix})\""""
    new_b = """def format_summary_line(
    title: str, status: str, detail: str, *, tags: list[str] | None = None
) -> str:
    \"\"\"Render summary string with optional hashtag badge suffix.\"\"\"
    line = f"{title} [{status}] \\u2014 {detail}"
    if tags:
        badges = [f"#{tag.strip()}" for tag in tags if tag.strip()]
        if badges:
            return f"{line} ({', '.join(badges)})"
    return line"""
    qa = '''"""Acceptance tests for unicode-summary-badges."""

from textkit.formatter import format_summary_line


def test_r01_unicode_summary_badges() -> None:
    assert format_summary_line("Build", "OK", "passed") == "Build [OK] \\u2014 passed"
    assert format_summary_line("Build", "OK", "passed", tags=["ci", "fast"]) == (
        "Build [OK] \\u2014 passed (#ci, #fast)"
    )
    assert format_summary_line("Build", "OK", "passed", tags=["  "]) == "Build [OK] \\u2014 passed"
'''
    holdout = '''"""Holdout tests for unicode-summary-badges."""

from textkit.formatter import format_summary_line


def test_holdout_trimmed_tags() -> None:
    assert format_summary_line("Deploy", "WARN", "slow", tags=[" prod "]) == (
        "Deploy [WARN] \\u2014 slow (#prod)"
    )
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/textkit/formatter.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/textkit/formatter.py", old, new_b),
        "qa_test_path": "tests/test_generated_unicode_badges.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_unicode_badges.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_unicode_summary_badges"],
            "I01": ["test_r01_unicode_summary_badges"],
            "C01": ["test_r01_unicode_summary_badges"],
        },
        "semantic_mutants": [
            {
                "operator_name": "drop_em_dash_literal",
                "requirement_id": "C01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Replace runtime U+2014 with hyphen",
                "find": "\\u2014",
                "replace": "-",
                "witness": "Literal Unicode output altered.",
            },
            {
                "operator_name": "ignore_tags",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Always return base without tags",
                "find": "if not cleaned:",
                "replace": "if True:",
                "witness": "Tags ignored.",
            },
            {
                "operator_name": "drop_hash_prefix",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Omit # prefix on tags",
                "find": 'f"#{t}"',
                "replace": "t",
                "witness": "Missing # prefix.",
            },
            {
                "operator_name": "keep_blank_tags",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Keep blank whitespace tags",
                "find": "if t.strip()",
                "replace": "if True",
                "witness": "Blank tag rendered as (#).",
            },
            {
                "operator_name": "wrong_separator",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/formatter.py",
                "description": "Join tags without space",
                "find": '", ".join',
                "replace": '",".join',
                "witness": "Missing space after comma.",
            },
        ],
    }


def _stopwords_api(snapshot_dir: Path, base_commit: str, policy_hash: str) -> dict[str, object]:
    contract = TaskContract(
        family_id="stopwords-api",
        category=TaskCategory.API_EVOLUTION,
        difficulty_estimate=DifficultyEstimate.EASY,
        base_commit=base_commit,
        objective="Support optional case-insensitive stopwords exclusion set in top_terms",
        allowed_paths=["src/textkit/stats.py"],
        requirements=[
            RequirementSpec(
                id="R01",
                priority="mandatory",
                behavior="top_terms(texts, limit=5, stopwords=...) excludes words present in stopwords case-insensitively before counting.",
                oracle="top_terms return list without excluded stopwords",
                evidence=["src/textkit/stats.py:top_terms"],
            )
        ],
        invariants=[
            InvariantSpec(
                id="I01", behavior="Default stopwords=None preserves previous top_terms results."
            )
        ],
        constraints=[
            ConstraintSpec(
                id="C01",
                behavior="Keep positional arguments (texts, limit) backward compatible.",
                kind="compatibility",
            )
        ],
        quality_policy=policy_hash,
    )
    old = """def top_terms(texts: Iterable[str], limit: int = 5) -> list[tuple[str, int]]:
    if limit <= 0:
        return []
    counts: Counter[str] = Counter()
    for text in texts:
        for word in WORD_RE.findall(text.lower()):
            counts[word] += 1
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]"""
    new_a = """def top_terms(
    texts: Iterable[str],
    limit: int = 5,
    *,
    stopwords: Iterable[str] | None = None,
) -> list[tuple[str, int]]:
    if limit <= 0:
        return []
    excluded = {w.strip().lower() for w in (stopwords or [])}
    counts: Counter[str] = Counter()
    for text in texts:
        for word in WORD_RE.findall(text.lower()):
            if word in excluded:
                continue
            counts[word] += 1
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]"""
    new_b = """def top_terms(
    texts: Iterable[str],
    limit: int = 5,
    *,
    stopwords: Iterable[str] | None = None,
) -> list[tuple[str, int]]:
    if limit <= 0:
        return []
    ignore_set = frozenset(item.lower().strip() for item in stopwords) if stopwords is not None else frozenset()
    counts: Counter[str] = Counter()
    for text in texts:
        tokens = [w for w in WORD_RE.findall(text.lower()) if w not in ignore_set]
        counts.update(tokens)
    return sorted(counts.items(), key=lambda pair: (-pair[1], pair[0]))[:limit]"""
    qa = '''"""Acceptance tests for stopwords-api."""

from textkit.stats import top_terms


def test_r01_stopwords_excluded_case_insensitively() -> None:
    res = top_terms(["The quick the brown fox"], limit=3, stopwords=["THE", "fox"])
    assert res == [("brown", 1), ("quick", 1)]
    assert top_terms(["the the fox"], limit=2) == [("the", 2), ("fox", 1)]
'''
    holdout = '''"""Holdout tests for stopwords-api."""

from textkit.stats import top_terms


def test_holdout_empty_stopwords_and_all_filtered() -> None:
    assert top_terms(["a b a"], limit=2, stopwords=[]) == [("a", 2), ("b", 1)]
    assert top_terms(["a b"], limit=2, stopwords={"A", "B"}) == []
'''
    return {
        "contract": contract,
        "reference_a": _replace_snippet(snapshot_dir, "src/textkit/stats.py", old, new_a),
        "reference_b": _replace_snippet(snapshot_dir, "src/textkit/stats.py", old, new_b),
        "qa_test_path": "tests/test_generated_stopwords.py",
        "qa_test_code": qa,
        "holdout_test_path": "tests/test_holdout_stopwords.py",
        "holdout_test_code": holdout,
        "trace_matrix": {
            "R01": ["test_r01_stopwords_excluded_case_insensitively"],
            "I01": ["test_r01_stopwords_excluded_case_insensitively"],
            "C01": ["test_r01_stopwords_excluded_case_insensitively"],
        },
        "semantic_mutants": [
            {
                "operator_name": "ignore_stopwords",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Skip stopword filter",
                "find": "if word in excluded:",
                "replace": "if False:",
                "witness": "Stopwords included.",
            },
            {
                "operator_name": "case_sensitive_stop",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Do not lowercase stopwords",
                "find": "w.strip().lower()",
                "replace": "w.strip()",
                "witness": "Uppercase 'THE' not excluded.",
            },
            {
                "operator_name": "invert_stop",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Keep only stopwords",
                "find": "if word in excluded:",
                "replace": "if word not in excluded:",
                "witness": "Non-stopwords dropped.",
            },
            {
                "operator_name": "empty_result",
                "requirement_id": "I01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Return empty always",
                "find": "if limit <= 0:",
                "replace": "if True:",
                "witness": "Always empty.",
            },
            {
                "operator_name": "drop_tiebreak",
                "requirement_id": "R01",
                "critical": True,
                "path": "src/textkit/stats.py",
                "description": "Invert alphabetical order",
                "find": "(-pair[1], pair[0])",
                "replace": "(-pair[1], '')",
                "witness": "Tiebreak broken.",
            },
        ],
    }


def _missing_symbol(base_commit: str, policy_hash: str) -> dict[str, object]:
    return {
        "contract": TaskContract(
            family_id="textkit-missing-symbol",
            category=TaskCategory.FEATURE,
            difficulty_estimate=DifficultyEstimate.HARD,
            base_commit=base_commit,
            objective="Load YAML log schemas",
            allowed_paths=["src/textkit/yaml_loader.py"],
            requirements=[
                RequirementSpec(
                    id="R01",
                    priority="mandatory",
                    behavior="Parse YAML definitions via load_yaml_schema.",
                    oracle="parsed schema",
                    evidence=["src/textkit/yaml_loader.py:load_yaml_schema"],
                )
            ],
            quality_policy=policy_hash,
        )
    }


def _duplicate_template(
    snapshot_dir: Path, base_commit: str, policy_hash: str
) -> dict[str, object]:
    bp = _template_defaults(snapshot_dir, base_commit, policy_hash)
    c = bp["contract"]
    assert isinstance(c, TaskContract)
    bp["contract"] = c.model_copy(
        update={
            "family_id": "template-defaults-reworded",
            "objective": "Support pipe fallback defaults {{ key | default }} inside render_template",
        }
    )
    return bp
