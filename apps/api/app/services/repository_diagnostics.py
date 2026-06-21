import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import DesignNode, DesignScope, SharedCapability
from app.services.repository_analysis import ANALYZABLE_SUFFIXES, parse_file
from app.services.workspace import IGNORED_NAMES

SOURCE_SUFFIXES = ANALYZABLE_SUFFIXES
ERROR_EXTENSIONS = "|".join(
    sorted(
        (re.escape(suffix.removeprefix(".")) for suffix in SOURCE_SUFFIXES),
        key=len,
        reverse=True,
    )
)
ERROR_PATTERNS = [
    re.compile(
        rf"(?P<path>[\w./\\-]+\.(?:{ERROR_EXTENSIONS}))"
        r":(?P<line>\d+)(?::(?P<column>\d+))?:\s*(?P<message>.+)"
    ),
    re.compile(
        rf"(?P<path>[\w./\\-]+\.(?:{ERROR_EXTENSIONS}))"
        r"\((?P<line>\d+),(?P<column>\d+)\):\s*(?P<message>.+)"
    ),
]
SYMBOL_PATTERNS = [
    re.compile(
        r"(?:undefined|undeclared|cannot find (?:name|symbol)|unresolved import)"
        r"[:\s'`\"]+(?P<symbol>[A-Za-z_][\w.]*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?P<symbol>[A-Za-z_]\w*)\s+(?:redeclared|already defined|is duplicated)",
        re.IGNORECASE,
    ),
    re.compile(r"(?:type|method|field)\s+(?P<symbol>[A-Za-z_]\w*)", re.IGNORECASE),
]


def _read(path: Path, limit: int = 250_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(errors="replace")
    except OSError:
        return ""


def _snippet(text: str, line_start: int, line_end: int, context: int = 3) -> str:
    lines = text.splitlines()
    start = max(0, line_start - context - 1)
    end = min(len(lines), line_end + context)
    return "\n".join(f"{index + 1}: {lines[index]}" for index in range(start, end))


def _symbol_from_message(message: str) -> str:
    for pattern in SYMBOL_PATTERNS:
        match = pattern.search(message)
        if match:
            return match.group("symbol").rsplit(".", 1)[-1]
    quoted = re.findall(r"[`'\"]([A-Za-z_]\w*)[`'\"]", message)
    return quoted[0] if quoted else ""


def _diagnostic_kind(message: str) -> str:
    lowered = message.casefold()
    if any(token in lowered for token in ("redeclared", "already defined", "duplicate")):
        return "duplicate_definition"
    if any(
        token in lowered
        for token in ("undefined", "undeclared", "cannot find name", "cannot find symbol")
    ):
        return "missing_symbol"
    if any(
        token in lowered
        for token in ("does not implement", "missing method", "wrong type", "mismatch")
    ):
        return "interface_mismatch"
    if any(
        token in lowered
        for token in (
            "no required module",
            "cannot find package",
            "unresolved import",
        )
    ):
        return "module_reference"
    if any(
        token in lowered for token in ("not found", "executable", "permission denied", "network")
    ):
        return "environment"
    return "compile_error"


def parse_failure_diagnostics(failure: dict[str, Any]) -> list[dict[str, Any]]:
    output = "\n".join(
        str(failure.get(key) or "") for key in ("output", "command_output", "message")
    )
    diagnostics: list[dict[str, Any]] = []
    for line in output.splitlines():
        for pattern in ERROR_PATTERNS:
            match = pattern.search(line)
            if not match:
                continue
            message = match.group("message").strip()
            diagnostics.append(
                {
                    "path": match.group("path").replace("\\", "/"),
                    "line": int(match.group("line")),
                    "column": int(match.group("column") or 0),
                    "message": message,
                    "symbol": _symbol_from_message(message),
                    "kind": _diagnostic_kind(message),
                }
            )
            break
    if not diagnostics:
        message = str(failure.get("message") or output).strip()
        diagnostics.append(
            {
                "path": "",
                "line": 0,
                "column": 0,
                "message": message,
                "symbol": _symbol_from_message(message),
                "kind": _diagnostic_kind(message),
            }
        )
    return diagnostics[:30]


def _references(text: str, symbol: str) -> list[int]:
    if not symbol:
        return []
    pattern = re.compile(rf"\b{re.escape(symbol)}\b")
    return [text.count("\n", 0, match.start()) + 1 for match in pattern.finditer(text)][:40]


def build_repository_diagnostic_bundle(
    db: Session,
    project_id: str,
    root: Path,
    failure: dict[str, Any],
    *,
    expansion_level: int = 0,
) -> dict[str, Any]:
    root = root.resolve()
    diagnostics = parse_failure_diagnostics(failure)
    target_symbols = {item["symbol"] for item in diagnostics if item["symbol"]}
    target_paths = {item["path"] for item in diagnostics if item["path"]}
    files: list[dict[str, Any]] = []
    symbol_index: dict[str, list[dict[str, Any]]] = {}
    references: dict[str, list[dict[str, Any]]] = {}
    max_files = 250 if expansion_level else 100
    for path in sorted(root.rglob("*")):
        if (
            not path.is_file()
            or path.suffix.lower() not in SOURCE_SUFFIXES
            or any(part in IGNORED_NAMES or part == ".git" for part in path.parts)
        ):
            continue
        relative = path.relative_to(root).as_posix()
        text = _read(path)
        if not text:
            continue
        fact = parse_file(root, relative)
        symbols = list(fact.symbols if fact else [])
        relevant = relative in target_paths
        for symbol in symbols:
            item = {
                "name": symbol.name,
                "kind": symbol.kind,
                "path": relative,
                "line_start": symbol.line_start,
                "line_end": symbol.line_end,
                "snippet": _snippet(text, symbol.line_start, symbol.line_end),
            }
            symbol_index.setdefault(symbol.name, []).append(item)
            if symbol.name in target_symbols:
                relevant = True
        for symbol in target_symbols:
            lines = _references(text, symbol)
            if lines:
                references.setdefault(symbol, []).append(
                    {
                        "path": relative,
                        "lines": lines,
                        "snippets": [_snippet(text, line, line, 2) for line in lines[:6]],
                    }
                )
                relevant = True
        if relevant or expansion_level > 1:
            diagnostic_snippets = [
                {
                    "line": item["line"],
                    "message": item["message"],
                    "snippet": _snippet(
                        text,
                        item["line"],
                        item["line"],
                        5 if expansion_level else 3,
                    ),
                }
                for item in diagnostics
                if item["path"] == relative and item["line"]
            ]
            files.append(
                {
                    "path": relative,
                    "language": SOURCE_SUFFIXES[path.suffix.lower()],
                    "imports": list(fact.imports if fact else []),
                    "diagnostic_snippets": diagnostic_snippets,
                    "symbols": [
                        item
                        for items in symbol_index.values()
                        for item in items
                        if item["path"] == relative
                    ],
                }
            )
        if len(files) >= max_files:
            break
    capabilities = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project_id)).all()
    )
    capability_evidence = [
        {
            "stable_key": item.stable_key,
            "name": item.name,
            "category": item.category,
            "provider": item.provider,
            "status": item.status,
            "instructions": item.instructions,
        }
        for item in capabilities
        if item.name in target_symbols
        or str((item.instructions or {}).get("signature", "")).find(
            next(iter(target_symbols), "\0")
        )
        >= 0
    ]
    design_evidence = []
    nodes = db.scalars(
        select(DesignNode)
        .join(DesignScope, DesignNode.scope_id == DesignScope.id)
        .where(DesignScope.project_id == project_id)
    ).all()
    for node in nodes:
        refs = list((node.details or {}).get("capability_refs", []))
        if node.label in target_symbols or refs:
            design_evidence.append(
                {
                    "scope_id": node.scope_id,
                    "node_key": node.node_key,
                    "label": node.label,
                    "kind": node.kind,
                    "details": node.details,
                    "capability_refs": refs,
                }
            )
    duplicates = {
        name: definitions
        for name, definitions in symbol_index.items()
        if len(definitions) > 1 and (name in target_symbols or expansion_level > 0)
    }
    similar: dict[str, list[str]] = {}
    for target in target_symbols:
        prefix = target.casefold().replace("request", "").replace("params", "")
        similar[target] = sorted(
            name for name in symbol_index if name != target and prefix and prefix in name.casefold()
        )[:15]
    bundle = {
        "diagnostics": diagnostics,
        "target_symbols": sorted(target_symbols),
        "files": files,
        "definitions": {symbol: symbol_index.get(symbol, []) for symbol in sorted(target_symbols)},
        "duplicates": duplicates,
        "similar_symbols": similar,
        "references": references,
        "capabilities": capability_evidence,
        "design_nodes": design_evidence,
        "expansion_level": expansion_level,
    }
    serialized = json.dumps(bundle, ensure_ascii=False, sort_keys=True)
    bundle["fingerprint"] = hashlib.sha256(serialized.encode()).hexdigest()
    return bundle


def failure_fingerprint(failure: dict[str, Any]) -> str:
    diagnostics = parse_failure_diagnostics(failure)
    payload = [
        {
            "path": item["path"],
            "line": item["line"],
            "kind": item["kind"],
            "symbol": item["symbol"],
            "message": re.sub(r"\s+", " ", item["message"]).strip(),
        }
        for item in diagnostics
    ]
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def repair_progress(
    previous_evidence: dict[str, Any] | None,
    current_failure: dict[str, Any],
) -> dict[str, Any]:
    current = parse_failure_diagnostics(current_failure)
    previous = list((previous_evidence or {}).get("diagnostics") or [])
    previous_command = int((previous_evidence or {}).get("command_index") or 0)
    current_command = int(current_failure.get("command_index") or 0)
    previous_errors = {
        (
            str(item.get("kind") or ""),
            str(item.get("path") or ""),
            str(item.get("symbol") or ""),
        )
        for item in previous
    }
    current_errors = {
        (
            str(item.get("kind") or ""),
            str(item.get("path") or ""),
            str(item.get("symbol") or ""),
        )
        for item in current
    }
    advanced_command = current_command > previous_command > 0
    fewer_errors = len(current_errors) < len(previous_errors)
    strict_subset = bool(current_errors) and current_errors < previous_errors
    resolved = sorted(previous_errors - current_errors)
    introduced = sorted(current_errors - previous_errors)
    progressed = advanced_command or fewer_errors or strict_subset
    return {
        "progressed": progressed,
        "advanced_command": advanced_command,
        "previous_error_count": len(previous_errors),
        "current_error_count": len(current_errors),
        "resolved": resolved,
        "introduced": introduced,
        "reason": (
            "validation_command_advanced"
            if advanced_command
            else "diagnostics_reduced"
            if fewer_errors or strict_subset
            else "diagnostics_moved_without_reduction"
        ),
    }


def patch_fingerprint(plan: dict[str, Any]) -> str:
    payload = {
        "files": [
            {
                "path": item.get("path"),
                "action": item.get("action"),
                "content": item.get("content"),
            }
            for item in plan.get("files", [])
        ],
        "capability_changes": plan.get("capability_changes", []),
    }
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


PUBLIC_DEFINITION_PATTERNS = [
    re.compile(
        r"(?m)^\s*(?:export\s+)?(?:type|interface|class|struct|enum)\s+"
        r"(?P<name>[A-Za-z_]\w*)\b"
    ),
    re.compile(
        r"(?m)^\s*(?:pub\s+)?(?:struct|enum|trait|type)\s+"
        r"(?P<name>[A-Za-z_]\w*)\b"
    ),
]
EMPTY_INTERFACE_PATTERNS = [
    re.compile(r"(?s)\binterface\s+[A-Za-z_]\w*\s*\{\s*\}"),
    re.compile(r"(?s)\btype\s+[A-Za-z_]\w*\s+interface\s*\{\s*\}"),
]


def validate_plan_against_evidence(
    plan: dict[str, Any],
    bundle: dict[str, Any],
) -> list[str]:
    """Reject repairs that cannot be justified by the current failed worktree."""
    problems: list[str] = []
    changed_paths = {
        str(item.get("path") or "")
        for item in plan.get("files", [])
        if item.get("action") in {"create", "update", "delete"}
    }
    diagnosis = plan.get("diagnosis") or {}
    new_symbol_evidence = set(diagnosis.get("new_symbol_evidence") or [])
    target_symbols = set(bundle.get("target_symbols") or [])
    existing_definitions = bundle.get("definitions") or {}
    references = bundle.get("references") or {}

    for operation in plan.get("files", []):
        if operation.get("action") == "delete":
            continue
        content = str(operation.get("content") or "")
        path = str(operation.get("path") or "")
        if any(pattern.search(content) for pattern in EMPTY_INTERFACE_PATTERNS):
            problems.append(f"{path} 包含无证据的空接口定义")
        defined: set[str] = set()
        for pattern in PUBLIC_DEFINITION_PATTERNS:
            defined.update(match.group("name") for match in pattern.finditer(content))
        for symbol in defined:
            definitions = existing_definitions.get(symbol) or []
            untouched = [item for item in definitions if item.get("path") not in changed_paths]
            if untouched:
                problems.append(
                    f"{path} 重复定义已有公共符号 {symbol}；规范定义位于 "
                    + "、".join(str(item.get("path")) for item in untouched[:4])
                )
            if (
                symbol in target_symbols
                and not definitions
                and bundle.get("similar_symbols", {}).get(symbol)
                and symbol not in new_symbol_evidence
            ):
                problems.append(
                    f"新增公共符号 {symbol} 缺少调用点完整结构证据；"
                    f"已存在相似符号：{', '.join(bundle['similar_symbols'][symbol][:5])}"
                )

    kinds = {item.get("kind") for item in bundle.get("diagnostics", []) if item.get("kind")}
    if "interface_mismatch" in kinds:
        missed = sorted(
            {
                str(reference.get("path"))
                for symbol in target_symbols
                for reference in references.get(symbol, [])
                if reference.get("path") not in changed_paths
            }
        )
        declared = set(diagnosis.get("verified_unchanged_consumers") or [])
        uncovered = [path for path in missed if path not in declared]
        if uncovered:
            problems.append("接口修复未覆盖或解释全部消费者：" + "、".join(uncovered[:12]))

    if plan.get("capability_changes") and not diagnosis.get("shared_contract_drift"):
        problems.append("共享能力变更缺少 shared_contract_drift 诊断证据")
    return list(dict.fromkeys(problems))
