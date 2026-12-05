"""Deterministic Python AST source graph, test linkage, conventions, and evidence extractor."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from forgebench.domain.canonical import sha256_json


class SymbolNode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    symbol_id: str
    kind: Literal["module", "class", "function", "method"]
    name: str
    qualified_name: str
    path: str
    line_start: int
    line_end: int
    is_test: bool
    is_public: bool
    signature: str = ""
    decorators: list[str] = Field(default_factory=list)
    has_docstring: bool = False
    executable_lines: int = 0


class GraphEdge(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: str
    target: str
    kind: Literal["imports", "calls", "tests", "inherits"]
    confidence: Literal["resolved", "uncertain"]
    path: str
    line: int
    evidence: str = ""


class RepoConventions(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layout: Literal["src_layout", "flat_layout"]
    error_classes: list[str]
    test_framework: str = "pytest"
    docstring_coverage_ratio: float
    avg_function_lines: float
    uses_type_annotations: bool
    uses_dataclasses: bool


class RepositoryGraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    graph_hash: str
    files: list[str]
    test_files: list[str]
    symbols: list[SymbolNode]
    edges: list[GraphEdge]
    uncertainties: list[dict[str, object]]
    conventions: RepoConventions

    def has_path(self, rel_path: str) -> bool:
        return rel_path in set(self.files)

    def has_symbol_evidence(self, evidence_ref: str) -> bool:
        """Validate evidence references of the form 'path.py' or 'path.py:symbol_name'."""
        if ":" not in evidence_ref:
            return evidence_ref in set(self.files)
        path_part, sym_part = evidence_ref.split(":", 1)
        if path_part not in set(self.files):
            return False
        for sym in self.symbols:
            if sym.path == path_part and (
                sym.name == sym_part
                or sym.qualified_name == sym_part
                or sym.qualified_name.endswith("." + sym_part)
            ):
                return True
        return False


def _module_name_for_path(rel_path: str, source_roots: list[str]) -> str:
    trimmed = rel_path
    for root in source_roots:
        prefix = root.rstrip("/") + "/"
        if root != "." and trimmed.startswith(prefix):
            trimmed = trimmed[len(prefix) :]
            break
    if trimmed.endswith("/__init__.py"):
        trimmed = trimmed[: -len("/__init__.py")]
    elif trimmed.endswith(".py"):
        trimmed = trimmed[:-3]
    return trimmed.replace("/", ".")


def _format_signature(node: ast.FunctionDef | ast.AsyncFunctionDef) -> str:
    args = [arg.arg for arg in node.args.posonlyargs]
    args.extend(arg.arg for arg in node.args.args)
    if node.args.vararg:
        args.append(f"*{node.args.vararg.arg}")
    if node.args.kwonlyargs:
        args.append("*")
        args.extend(arg.arg for arg in node.args.kwonlyargs)
    if node.args.kwarg:
        args.append(f"**{node.args.kwarg.arg}")
    return f"{node.name}({', '.join(args)})"


def _decorator_name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return f"{_decorator_name(expr.value)}.{expr.attr}"
    if isinstance(expr, ast.Call):
        return _decorator_name(expr.func)
    return "unknown_decorator"


def analyze_repository(snapshot_dir: Path, source_roots: list[str]) -> RepositoryGraph:
    """Parse Python AST across snapshot_dir and extract evidence-linked symbols, edges, and uncertainties."""
    py_paths = sorted(
        p.relative_to(snapshot_dir).as_posix()
        for p in snapshot_dir.rglob("*.py")
        if ".git" not in p.parts and "__pycache__" not in p.parts and ".pytest_cache" not in p.parts
    )
    all_files = sorted(
        p.relative_to(snapshot_dir).as_posix()
        for p in snapshot_dir.rglob("*")
        if p.is_file()
        and ".git" not in p.parts
        and "__pycache__" not in p.parts
        and ".pytest_cache" not in p.parts
    )

    module_to_path: dict[str, str] = {}
    parsed_trees: dict[str, ast.Module] = {}
    uncertainties: list[dict[str, object]] = []
    symbols: list[SymbolNode] = []
    test_files: list[str] = []

    for rel in py_paths:
        mod_name = _module_name_for_path(rel, source_roots)
        module_to_path[mod_name] = rel
        dir_parts_lower = {part.lower() for part in Path(rel).parts[:-1]}
        is_test = (
            Path(rel).name.startswith("test_")
            or Path(rel).name.endswith("_test.py")
            or Path(rel).name == "conftest.py"
            or bool(dir_parts_lower & {"test", "tests"})
        )
        if is_test:
            test_files.append(rel)

        src = (snapshot_dir / rel).read_text(encoding="utf-8", errors="replace")
        line_count = len(src.splitlines())
        try:
            tree = ast.parse(src, filename=rel)
            parsed_trees[rel] = tree
        except SyntaxError as exc:
            uncertainties.append(
                {
                    "kind": "syntax_error",
                    "path": rel,
                    "line": exc.lineno or 0,
                    "detail": str(exc.msg),
                }
            )
            continue

        symbols.append(
            SymbolNode(
                symbol_id=f"{rel}::<module>",
                kind="module",
                name=mod_name,
                qualified_name=mod_name,
                path=rel,
                line_start=1,
                line_end=max(1, line_count),
                is_test=is_test,
                is_public=not Path(rel).name.startswith("_"),
                has_docstring=ast.get_docstring(tree) is not None,
                executable_lines=line_count,
            )
        )

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                cls_id = f"{rel}::{node.name}"
                symbols.append(
                    SymbolNode(
                        symbol_id=cls_id,
                        kind="class",
                        name=node.name,
                        qualified_name=f"{mod_name}.{node.name}",
                        path=rel,
                        line_start=node.lineno,
                        line_end=node.end_lineno or node.lineno,
                        is_test=is_test,
                        is_public=not node.name.startswith("_"),
                        decorators=[_decorator_name(d) for d in node.decorator_list],
                        has_docstring=ast.get_docstring(node) is not None,
                        executable_lines=max(1, (node.end_lineno or node.lineno) - node.lineno + 1),
                    )
                )
                for member in node.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        symbols.append(
                            SymbolNode(
                                symbol_id=f"{rel}::{node.name}.{member.name}",
                                kind="method",
                                name=member.name,
                                qualified_name=f"{node.name}.{member.name}",
                                path=rel,
                                line_start=member.lineno,
                                line_end=member.end_lineno or member.lineno,
                                is_test=is_test,
                                is_public=not member.name.startswith("_"),
                                signature=_format_signature(member),
                                decorators=[_decorator_name(d) for d in member.decorator_list],
                                has_docstring=ast.get_docstring(member) is not None,
                                executable_lines=max(
                                    1, (member.end_lineno or member.lineno) - member.lineno + 1
                                ),
                            )
                        )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(
                    SymbolNode(
                        symbol_id=f"{rel}::{node.name}",
                        kind="function",
                        name=node.name,
                        qualified_name=node.name,
                        path=rel,
                        line_start=node.lineno,
                        line_end=node.end_lineno or node.lineno,
                        is_test=is_test,
                        is_public=not node.name.startswith("_"),
                        signature=_format_signature(node),
                        decorators=[_decorator_name(d) for d in node.decorator_list],
                        has_docstring=ast.get_docstring(node) is not None,
                        executable_lines=max(1, (node.end_lineno or node.lineno) - node.lineno + 1),
                    )
                )

    symbols_by_path: dict[str, dict[str, str]] = {}
    for sym in symbols:
        if sym.kind != "module":
            symbols_by_path.setdefault(sym.path, {})[sym.name] = sym.symbol_id

    edges: list[GraphEdge] = []
    seen_edges: set[tuple[str, str, str, str, int]] = set()

    def _add_edge(edge: GraphEdge) -> None:
        key = (edge.source, edge.target, edge.kind, edge.path, edge.line)
        if key not in seen_edges:
            seen_edges.add(key)
            edges.append(edge)

    error_classes: list[str] = []
    typed_funcs = 0
    total_funcs = 0
    uses_dataclasses = False

    for rel, tree in sorted(parsed_trees.items()):
        is_test = rel in set(test_files)
        local_imports: dict[str, str] = {}
        mod_sym = f"{rel}::<module>"

        for ast_node in ast.walk(tree):
            if isinstance(ast_node, ast.Import):
                for alias in ast_node.names:
                    target_path = module_to_path.get(alias.name)
                    if target_path:
                        local_name = alias.asname or alias.name.split(".")[0]
                        local_imports[local_name] = f"{target_path}::<module>"
                        _add_edge(
                            GraphEdge(
                                source=mod_sym,
                                target=f"{target_path}::<module>",
                                kind="imports",
                                confidence="resolved",
                                path=rel,
                                line=ast_node.lineno,
                                evidence=f"import {alias.name}",
                            )
                        )
            elif isinstance(ast_node, ast.ImportFrom) and ast_node.module:
                target_path = module_to_path.get(ast_node.module)
                if ast_node.module == "dataclasses":
                    uses_dataclasses = True
                if target_path:
                    _add_edge(
                        GraphEdge(
                            source=mod_sym,
                            target=f"{target_path}::<module>",
                            kind="imports",
                            confidence="resolved",
                            path=rel,
                            line=ast_node.lineno,
                            evidence=f"from {ast_node.module} import ...",
                        )
                    )
                    for alias in ast_node.names:
                        local_name = alias.asname or alias.name
                        target_sym = symbols_by_path.get(target_path, {}).get(
                            alias.name, f"{target_path}::{alias.name}"
                        )
                        local_imports[local_name] = target_sym
                        if is_test:
                            _add_edge(
                                GraphEdge(
                                    source=mod_sym,
                                    target=target_sym,
                                    kind="tests",
                                    confidence="resolved",
                                    path=rel,
                                    line=ast_node.lineno,
                                    evidence=f"test imports {alias.name}",
                                )
                            )

            elif isinstance(ast_node, ast.ClassDef):
                for base in ast_node.bases:
                    base_name = base.id if isinstance(base, ast.Name) else None
                    if base_name and (base_name.endswith("Error") or base_name == "Exception"):
                        error_classes.append(f"{rel}:{ast_node.name}")
                    if base_name and base_name in local_imports:
                        _add_edge(
                            GraphEdge(
                                source=f"{rel}::{ast_node.name}",
                                target=local_imports[base_name],
                                kind="inherits",
                                confidence="resolved",
                                path=rel,
                                line=ast_node.lineno,
                                evidence=f"class {ast_node.name}({base_name})",
                            )
                        )

        # Extract static vs uncertain call edges per function/method body.
        for item in tree.body:
            containers: list[tuple[str, ast.FunctionDef | ast.AsyncFunctionDef]] = []
            if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                containers.append((f"{rel}::{item.name}", item))
            elif isinstance(item, ast.ClassDef):
                for member in item.body:
                    if isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        containers.append((f"{rel}::{item.name}.{member.name}", member))

            for caller_id, func_node in containers:
                if not is_test:
                    total_funcs += 1
                    if func_node.returns is not None or any(
                        a.annotation is not None for a in func_node.args.args
                    ):
                        typed_funcs += 1
                for sub in ast.walk(func_node):
                    if not isinstance(sub, ast.Call):
                        continue
                    edge_kind: Literal["calls", "tests"] = "tests" if is_test else "calls"
                    if isinstance(sub.func, ast.Name):
                        callee = sub.func.id
                        if callee in symbols_by_path.get(rel, {}):
                            _add_edge(
                                GraphEdge(
                                    source=caller_id,
                                    target=symbols_by_path[rel][callee],
                                    kind=edge_kind,
                                    confidence="resolved",
                                    path=rel,
                                    line=sub.lineno,
                                    evidence=f"{callee}()",
                                )
                            )
                        elif callee in local_imports:
                            _add_edge(
                                GraphEdge(
                                    source=caller_id,
                                    target=local_imports[callee],
                                    kind=edge_kind,
                                    confidence="resolved",
                                    path=rel,
                                    line=sub.lineno,
                                    evidence=f"{callee}()",
                                )
                            )
                        elif callee in {"getattr", "eval", "exec", "__import__"}:
                            uncertainties.append(
                                {
                                    "kind": "dynamic_dispatch",
                                    "path": rel,
                                    "line": sub.lineno,
                                    "detail": f"Dynamic call via {callee}() cannot be statically resolved",
                                }
                            )
                    elif isinstance(sub.func, ast.Attribute):
                        attr_name = sub.func.attr
                        # Resolve method calls on known classes only when unambiguous; else record uncertain edge.
                        matches = [
                            sym.symbol_id
                            for sym in symbols
                            if sym.kind == "method" and sym.name == attr_name and not sym.is_test
                        ]
                        if len(matches) == 1:
                            _add_edge(
                                GraphEdge(
                                    source=caller_id,
                                    target=matches[0],
                                    kind=edge_kind,
                                    confidence="uncertain",
                                    path=rel,
                                    line=sub.lineno,
                                    evidence=f".{attr_name}() (attribute call)",
                                )
                            )

    symbols.sort(key=lambda s: (s.path, s.line_start, s.symbol_id))
    edges.sort(key=lambda e: (e.path, e.line, e.source, e.target, e.kind))
    uncertainties.sort(
        key=lambda u: (str(u.get("path", "")), int(str(u.get("line", 0))), str(u.get("kind", "")))
    )

    non_test_funcs = [s for s in symbols if s.kind in {"function", "method"} and not s.is_test]
    doc_ratio = (
        round(sum(1 for s in non_test_funcs if s.has_docstring) / len(non_test_funcs), 3)
        if non_test_funcs
        else 0.0
    )
    avg_lines = (
        round(sum(s.executable_lines for s in non_test_funcs) / len(non_test_funcs), 2)
        if non_test_funcs
        else 0.0
    )
    conventions = RepoConventions(
        layout="src_layout" if "src" in source_roots else "flat_layout",
        error_classes=sorted(set(error_classes)),
        docstring_coverage_ratio=doc_ratio,
        avg_function_lines=avg_lines,
        uses_type_annotations=(typed_funcs > 0 and typed_funcs >= total_funcs // 2)
        if total_funcs
        else False,
        uses_dataclasses=uses_dataclasses,
    )

    payload_for_hash = {
        "files": all_files,
        "test_files": sorted(test_files),
        "symbols": [s.model_dump(mode="json") for s in symbols],
        "edges": [e.model_dump(mode="json") for e in edges],
        "uncertainties": uncertainties,
        "conventions": conventions.model_dump(mode="json"),
    }
    return RepositoryGraph(
        graph_hash=sha256_json(payload_for_hash),
        files=all_files,
        test_files=sorted(test_files),
        symbols=symbols,
        edges=edges,
        uncertainties=uncertainties,
        conventions=conventions,
    )
