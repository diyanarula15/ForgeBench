"""Prose, comment, and docstring scanner for CQ19, CQ20, and CQ21.

Uses Python tokenize + AST for Python comments and actual docstrings, and a
fence-aware Markdown parser for authored docs. Excludes string literals,
fixture data, copied license headers, generated files, and third-party trees.
"""

from __future__ import annotations

import ast
import io
import re
import tokenize
from dataclasses import dataclass
from pathlib import Path

from forgebench.domain.canonical import sha256_json
from forgebench.domain.models import FindingSeverity, QualityFinding

EM_DASH = "\u2014"

BANNER_RE = re.compile(r"^\s*(?:[#/*=\-~_]{6,}|[-=*~#]{3,}\s+[A-Za-z0-9 ]+\s+[-=*~#]{3,})\s*$")
EMOJI_RE = re.compile("[\U0001f300-\U0001faff\U00002702-\U000027b0\U00002600-\U000026ff]")
FILLER_RE = re.compile(
    r"\b(?:production[- ]ready|battle[- ]tested|bulletproof|seamless(?:ly)?|world[- ]class|enterprise[- ]grade)\b",
    re.IGNORECASE,
)
REDUNDANT_COMMENT_RE = re.compile(
    r"^\s*#\s*(?:increment|return|set|assign|loop over|iterate over|check if|import|initialize)\b",
    re.IGNORECASE,
)

EXCLUDED_PATH_PARTS = frozenset(
    {
        "fixtures",
        "third_party",
        "vendor",
        "node_modules",
        ".venv",
        "__pycache__",
        "migrations",
        "generated",
        "licenses",
    }
)
EXCLUDED_FILENAMES = frozenset({"LICENSE", "LICENSE.txt", "LICENSE.md", "COPYING", "NOTICE"})


@dataclass(frozen=True)
class ProseSpan:
    kind: str
    line_start: int
    line_end: int
    text: str


def is_excluded_prose_path(rel_path: str) -> bool:
    parts = Path(rel_path).parts
    if any(part in EXCLUDED_PATH_PARTS for part in parts):
        return True
    name = Path(rel_path).name
    return name in EXCLUDED_FILENAMES or name.endswith(".lock")


def extract_python_prose_spans(source: str) -> list[ProseSpan]:
    """Extract only Python comments and module/class/function docstrings."""
    spans: list[ProseSpan] = []

    try:
        tree = ast.parse(source)
    except SyntaxError:
        tree = None

    docstring_ranges: set[tuple[int, int]] = set()
    if tree is not None:
        for node in ast.walk(tree):
            if (
                isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
                and node.body
                and isinstance(node.body[0], ast.Expr)
            ):
                expr = node.body[0]
                if isinstance(expr.value, ast.Constant) and isinstance(expr.value.value, str):
                    start_line = expr.lineno
                    end_line = expr.end_lineno or expr.lineno
                    docstring_ranges.add((start_line, end_line))
                    spans.append(
                        ProseSpan(
                            kind="docstring",
                            line_start=start_line,
                            line_end=end_line,
                            text=expr.value.value,
                        )
                    )

    try:
        tokens = tokenize.generate_tokens(io.StringIO(source).readline)
        for tok in tokens:
            if tok.type == tokenize.COMMENT:
                spans.append(
                    ProseSpan(
                        kind="comment",
                        line_start=tok.start[0],
                        line_end=tok.end[0],
                        text=tok.string,
                    )
                )
    except (tokenize.TokenError, IndentationError):
        pass

    return spans


def extract_markdown_prose_spans(source: str) -> list[ProseSpan]:
    """Extract Markdown prose lines outside fenced code blocks, inline code, and blockquotes."""
    spans: list[ProseSpan] = []
    in_fence = False
    fence_marker = ""
    inline_code_re = re.compile(r"`[^`]*`")

    for line_no, raw_line in enumerate(source.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith(("```", "~~~")):
            marker = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_marker = marker
            elif marker == fence_marker:
                in_fence = False
                fence_marker = ""
            continue
        if in_fence:
            continue
        if stripped.startswith(">"):
            # Skip quoted verbatim excerpts.
            continue
        cleaned = inline_code_re.sub("", raw_line)
        if cleaned.strip():
            spans.append(
                ProseSpan(
                    kind="markdown_prose",
                    line_start=line_no,
                    line_end=line_no,
                    text=cleaned,
                )
            )
    return spans


def scan_prose_for_file(
    rel_path: str,
    content: str,
    *,
    added_lines: set[int] | None,
    profile: str,
    em_dash_severity_first_party: FindingSeverity = FindingSeverity.BLOCK,
    em_dash_severity_candidate: FindingSeverity = FindingSeverity.WARN,
    banner_severity: FindingSeverity = FindingSeverity.WARN,
) -> list[QualityFinding]:
    """Scan newly authored comments, docstrings, and markdown prose for CQ19/CQ20/CQ21."""
    if is_excluded_prose_path(rel_path):
        return []

    suffix = Path(rel_path).suffix.lower()
    if suffix == ".py":
        spans = extract_python_prose_spans(content)
    elif suffix in {".md", ".markdown"}:
        spans = extract_markdown_prose_spans(content)
    else:
        return []

    findings: list[QualityFinding] = []
    em_severity = (
        em_dash_severity_first_party if profile == "first_party" else em_dash_severity_candidate
    )

    redundant_comment_count = 0
    for span in spans:
        if added_lines is not None:
            span_lines = set(range(span.line_start, span.line_end + 1))
            if not (span_lines & added_lines):
                continue

        # Check line-by-line within the span for precise reporting.
        for offset, text_line in enumerate(span.text.splitlines()):
            line_no = span.line_start + offset
            if added_lines is not None and line_no not in added_lines:
                continue

            if EM_DASH in text_line:
                fp = sha256_json(["CQ20", "em_dash", rel_path, line_no])[:16]
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ20-{fp}",
                        rule_id="CQ20",
                        severity=em_severity,
                        path=rel_path,
                        symbol=span.kind,
                        line_start=line_no,
                        line_end=line_no,
                        observed_value="U+2014",
                        comparator="no new U+2014 in authored prose",
                        evidence=f"Found U+2014 em dash in newly authored {span.kind}",
                        suggested_remedy="Replace em dash with standard punctuation such as comma, colon, or parentheses.",
                        confidence="deterministic",
                        provenance="prose_scanner",
                        fingerprint=fp,
                        root_cause_key=f"CQ20:em_dash:{rel_path}:{line_no}",
                    )
                )

            if span.kind == "comment" and (
                BANNER_RE.match(text_line) or EMOJI_RE.search(text_line)
            ):
                fp = sha256_json(["CQ20", "banner_or_emoji", rel_path, line_no])[:16]
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ20-{fp}",
                        rule_id="CQ20",
                        severity=banner_severity,
                        path=rel_path,
                        symbol=span.kind,
                        line_start=line_no,
                        line_end=line_no,
                        observed_value=text_line.strip()[:60],
                        comparator="no decorative banners or emoji in comments",
                        evidence=f"Decorative banner or emoji detected in {span.kind}",
                        suggested_remedy="Remove decorative banner or emoji and keep comment concise.",
                        confidence="deterministic",
                        provenance="prose_scanner",
                        fingerprint=fp,
                        root_cause_key=f"CQ20:banner:{rel_path}:{line_no}",
                    )
                )

            if FILLER_RE.search(text_line):
                fp = sha256_json(["CQ21", "filler", rel_path, line_no])[:16]
                findings.append(
                    QualityFinding(
                        finding_id=f"CQ21-{fp}",
                        rule_id="CQ21",
                        severity=FindingSeverity.WARN,
                        path=rel_path,
                        symbol=span.kind,
                        line_start=line_no,
                        line_end=line_no,
                        observed_value=text_line.strip()[:80],
                        comparator="evidence-backed technical prose",
                        evidence=f"Promotional or unsupported filler phrase in {span.kind}",
                        suggested_remedy="Replace generic promotional claim with concrete behavior or constraints.",
                        confidence="heuristic",
                        provenance="prose_scanner",
                        fingerprint=fp,
                        root_cause_key=f"CQ21:filler:{rel_path}:{line_no}",
                    )
                )

            if span.kind == "comment" and REDUNDANT_COMMENT_RE.match(text_line):
                redundant_comment_count += 1
                if redundant_comment_count >= 2:
                    fp = sha256_json(["CQ19", "redundant_comment", rel_path, line_no])[:16]
                    findings.append(
                        QualityFinding(
                            finding_id=f"CQ19-{fp}",
                            rule_id="CQ19",
                            severity=FindingSeverity.WARN,
                            path=rel_path,
                            symbol=span.kind,
                            line_start=line_no,
                            line_end=line_no,
                            observed_value=text_line.strip()[:80],
                            comparator="comments explain why, not obvious syntax",
                            evidence="Repeated syntax-restating comment detected in added lines",
                            suggested_remedy="Keep comments only where they explain non-obvious invariants or rationale.",
                            confidence="heuristic",
                            provenance="prose_scanner",
                            fingerprint=fp,
                            root_cause_key=f"CQ19:redundant:{rel_path}",
                        )
                    )

    return findings
