import ast
import asyncio
import hashlib
import json
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.events import event_bus
from app.locale import ui_language_name
from app.models import (
    Approval,
    DesignEdge,
    DesignNode,
    DesignRevision,
    DesignScope,
    DesignStatus,
    Job,
    JobStatus,
    Project,
    ProviderConfig,
    RepositoryAnalysisRun,
    SharedCapability,
    TechnologyRoute,
)
from app.schemas import ArchitecturePayload, JobRead, RepositoryAnalysisRead
from app.secrets import get_api_key
from app.services.capabilities import (
    capability_stable_key,
    consolidate_project_capabilities,
    find_capability,
    is_shareable_capability_node,
)
from app.services.context import ContextSection, TaskContextAssembler
from app.services.design import (
    active_provider,
    create_intake,
    next_technology_revision,
    position_generated_nodes,
    replace_graph,
    save_revision,
)
from app.services.llm import OpenAICompatibleClient
from app.services.prompts import PRODUCT_DESIGNER
from app.services.workspace import scan_repository

try:
    from tree_sitter_language_pack import get_parser
except ImportError:  # pragma: no cover - dependency is optional during source-only tooling
    get_parser = None


ANALYZABLE_SUFFIXES = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "javascript",
    ".rs": "rust",
    ".go": "go",
    ".c": "c",
    ".h": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".java": "java",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".rb": "ruby",
    ".php": "php",
    ".cs": "c_sharp",
    ".swift": "swift",
    ".m": "objective_c",
    ".mm": "objective_c",
    ".dart": "dart",
    ".scala": "scala",
    ".lua": "lua",
}
GENERATED_PATTERNS = (
    re.compile(r"(^|/)(vendor|generated|migrations|fixtures|snapshots?)(/|$)", re.I),
    re.compile(r"(\.min\.js|\.d\.ts|_pb2\.py|\.g\.dart)$", re.I),
)
SYMBOL_NODE_TYPES = {
    "class_definition": "component",
    "class_declaration": "component",
    "function_definition": "function",
    "function_declaration": "function",
    "method_definition": "function",
    "method_declaration": "function",
    "function_declarator": "function",
    "interface_declaration": "interface",
    "type_alias_declaration": "type",
    "struct_item": "type",
    "enum_item": "type",
    "trait_item": "interface",
    "class_specifier": "component",
    "struct_specifier": "type",
    "enum_specifier": "type",
}
running_analyses: dict[str, asyncio.Task] = {}


@dataclass
class SymbolFact:
    name: str
    kind: str
    line_start: int
    line_end: int
    exported: bool = False
    evidence_id: str = ""


@dataclass
class FileFact:
    path: str
    language: str
    module: str
    symbols: list[SymbolFact] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    evidence_id: str = ""


def stable_key(prefix: str, value: str) -> str:
    readable = re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")[:80]
    digest = hashlib.sha1(value.encode()).hexdigest()[:10]
    return f"{prefix}_{readable or 'item'}_{digest}"


def evidence_id(kind: str, path: str, line: int = 1, symbol: str = "") -> str:
    raw = f"{kind}:{path}:{line}:{symbol}"
    return f"ev_{hashlib.sha1(raw.encode()).hexdigest()[:16]}"


def is_generated(path: str) -> bool:
    return any(pattern.search(path) for pattern in GENERATED_PATTERNS)


def module_for_path(path: str) -> str:
    parts = Path(path).parts
    if len(parts) >= 2 and parts[0] in {
        "apps",
        "packages",
        "services",
        "crates",
        "modules",
    }:
        return "/".join(parts[:2])
    if parts and parts[0] in {
        "src",
        "app",
        "lib",
        "server",
        "client",
        "api",
        "web",
        "backend",
        "frontend",
        "cmd",
        "internal",
    }:
        return parts[0]
    return parts[0] if len(parts) > 1 else "root"


def architecture_layer(module: str) -> tuple[str, str]:
    value = module.lower()
    if any(token in value for token in ("web", "front", "client", "ui", "mobile")):
        return "access_layer", "访问与客户端层"
    if any(token in value for token in ("data", "db", "model", "storage", "repository")):
        return "data_layer", "数据与存储层"
    if any(token in value for token in ("infra", "deploy", "script", "config", "tool")):
        return "infrastructure_layer", "基础设施与工具层"
    if any(token in value for token in ("api", "server", "service", "backend", "worker")):
        return "service_layer", "服务与应用层"
    return "application_layer", "应用模块层"


def line_number(point: Any) -> int:
    try:
        return int(point[0]) + 1
    except (TypeError, IndexError):
        return int(getattr(point, "row", 0)) + 1


def tree_sitter_symbols(text: str, language: str, path: str) -> list[SymbolFact]:
    if get_parser is None:
        return []
    try:
        parser = get_parser(language)
        root = parser.parse(text.encode()).root_node
    except Exception:
        return []
    result: list[SymbolFact] = []
    stack = [root]
    while stack:
        node = stack.pop()
        kind = SYMBOL_NODE_TYPES.get(node.type)
        if kind:
            name_node = node.child_by_field_name("name")
            if name_node:
                name = text[name_node.start_byte : name_node.end_byte]
                start = line_number(node.start_point)
                result.append(
                    SymbolFact(
                        name=name,
                        kind=kind,
                        line_start=start,
                        line_end=line_number(node.end_point),
                        exported="export" in text[max(0, node.start_byte - 20) : node.start_byte],
                        evidence_id=evidence_id("symbol", path, start, name),
                    )
                )
        stack.extend(reversed(node.children))
    return result


def python_symbols(text: str, path: str) -> list[SymbolFact]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    result: list[SymbolFact] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name.startswith("_"):
                continue
            kind = "component" if isinstance(node, ast.ClassDef) else "function"
            result.append(
                SymbolFact(
                    name=node.name,
                    kind=kind,
                    line_start=node.lineno,
                    line_end=getattr(node, "end_lineno", node.lineno),
                    exported=True,
                    evidence_id=evidence_id("symbol", path, node.lineno, node.name),
                )
            )
    return result


def import_targets(text: str, suffix: str) -> list[str]:
    if suffix == ".py":
        patterns = (
            re.compile(r"^\s*from\s+([.\w]+)\s+import\s+", re.MULTILINE),
            re.compile(r"^\s*import\s+([.\w]+)", re.MULTILINE),
        )
    elif suffix in {".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp"}:
        patterns = (re.compile(r'^\s*#include\s*[<"]([^>"]+)[>"]', re.MULTILINE),)
    elif suffix in {".java", ".kt", ".kts", ".scala"}:
        patterns = (re.compile(r"^\s*import\s+([\w.*]+)", re.MULTILINE),)
    elif suffix in {".cs"}:
        patterns = (re.compile(r"^\s*using\s+([\w.]+)", re.MULTILINE),)
    else:
        patterns = (
            re.compile(r"(?:from\s+|require\()[\"']([^\"']+)[\"']"),
            re.compile(r"^\s*use\s+([A-Za-z_][\w:]*)", re.MULTILINE),
        )
    return [match.group(1) for pattern in patterns for match in pattern.finditer(text)]


def fallback_symbols(text: str, suffix: str, path: str) -> list[SymbolFact]:
    patterns = [
        ("interface", re.compile(r"\b(?:export\s+)?interface\s+([A-Za-z_]\w*)")),
        ("type", re.compile(r"\b(?:export\s+)?(?:type|enum|struct)\s+([A-Za-z_]\w*)")),
        (
            "component",
            re.compile(r"\b(?:export\s+)?(?:class|trait)\s+([A-Za-z_]\w*)"),
        ),
        (
            "function",
            re.compile(r"\b(?:export\s+)?(?:async\s+)?(?:function|def|func|fn)\s+([A-Za-z_]\w*)"),
        ),
    ]
    if suffix == ".go":
        patterns.append(
            (
                "function",
                re.compile(r"(?m)^\s*func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)\s*\("),
            )
        )
    if suffix in {".c", ".h", ".cc", ".cpp", ".cxx", ".hh", ".hpp"}:
        patterns.append(
            (
                "function",
                re.compile(
                    r"(?m)^\s*(?:(?:static|inline|extern|virtual|constexpr|"
                    r"friend|explicit)\s+)*(?:[A-Za-z_]\w*(?:::\w+)?"
                    r"[\s*&:<>,\[\]]+)+([A-Za-z_]\w*)\s*\([^;{}]*\)"
                    r"\s*(?:const\s*)?(?:noexcept\s*)?(?:\{|;)"
                ),
            )
        )
    if suffix in {".java", ".kt", ".kts", ".cs", ".scala", ".swift"}:
        patterns.append(
            (
                "function",
                re.compile(
                    r"(?m)^\s*(?:(?:public|protected|private|internal|static|"
                    r"final|open|override|async|synchronized|abstract|virtual)"
                    r"\s+)*(?:fun\s+|func\s+|(?:[\w<>,.?\[\]]+\s+)+)"
                    r"([A-Za-z_]\w*)\s*\("
                ),
            )
        )
    if suffix in {".rb", ".php", ".lua"}:
        patterns.append(
            (
                "function",
                re.compile(r"(?m)^\s*(?:def|function)\s+([A-Za-z_]\w*)"),
            )
        )
    result: list[SymbolFact] = []
    for kind, pattern in patterns:
        for match in pattern.finditer(text):
            name = match.group(1)
            if name.startswith("_") or name in {
                "if",
                "for",
                "while",
                "switch",
                "catch",
                "return",
                "sizeof",
            }:
                continue
            line = text.count("\n", 0, match.start()) + 1
            result.append(
                SymbolFact(
                    name=name,
                    kind=kind,
                    line_start=line,
                    line_end=line,
                    exported=(
                        "export" in match.group(0) or suffix not in {".ts", ".tsx", ".js", ".jsx"}
                    ),
                    evidence_id=evidence_id("symbol", path, line, name),
                )
            )
    return result


def parse_file(root: Path, relative: str) -> FileFact | None:
    path = root / relative
    language = ANALYZABLE_SUFFIXES.get(path.suffix.lower())
    if not language or is_generated(relative) or not path.is_file():
        return None
    try:
        if path.stat().st_size > 500_000:
            return None
        text = path.read_text(errors="replace")
    except OSError:
        return None
    symbols = (
        python_symbols(text, relative)
        if path.suffix.lower() == ".py"
        else tree_sitter_symbols(text, language, relative)
    )
    if not symbols:
        symbols = fallback_symbols(text, path.suffix.lower(), relative)
    # Keep public/core symbols and cap noisy generated APIs.
    core = [symbol for symbol in symbols if symbol.exported or symbol.kind != "function"]
    if not core:
        core = symbols[:8]
    return FileFact(
        path=relative,
        language=language,
        module=module_for_path(relative),
        symbols=core[:40],
        imports=import_targets(text, path.suffix.lower())[:100],
        evidence_id=evidence_id("file", relative),
    )


def source_fingerprint(root: Path, files: list[str]) -> str:
    digest = hashlib.sha256()
    for relative in files:
        path = root / relative
        try:
            stat = path.stat()
        except OSError:
            continue
        digest.update(f"{relative}:{stat.st_size}:{stat.st_mtime_ns}".encode())
    return digest.hexdigest()


def file_kind(fact: FileFact) -> str:
    kinds = {symbol.kind for symbol in fact.symbols}
    lowered = fact.path.lower()
    if "interface" in kinds or "route" in lowered or "/api" in lowered:
        return "interface"
    if "component" in kinds:
        return "component"
    if "model" in lowered or "schema" in lowered:
        return "data"
    return "component"


def resolve_import(import_name: str, source: FileFact, files: list[FileFact]) -> FileFact | None:
    normalized = import_name.replace(".", "/").replace("::", "/").strip("/")
    if import_name.startswith("."):
        base = Path(source.path).parent
        normalized = (base / import_name.replace(".", "/")).as_posix()
    candidates = [
        fact
        for fact in files
        if fact.path.rsplit(".", 1)[0].endswith(normalized)
        or Path(fact.path).stem == normalized.rsplit("/", 1)[-1]
    ]
    return candidates[0] if len(candidates) == 1 else None


def clear_existing_design(db: Session, project_id: str) -> None:
    scopes = list(db.scalars(select(DesignScope).where(DesignScope.project_id == project_id)).all())
    for scope in scopes:
        db.delete(scope)
    db.flush()


def revision_for(scope: DesignScope, reason: str) -> DesignRevision:
    return DesignRevision(
        scope_id=scope.id,
        revision=scope.revision,
        reason=reason,
        snapshot={
            "name": scope.name,
            "nodes": [
                {
                    "key": node.node_key,
                    "kind": node.kind,
                    "label": node.label,
                    "description": node.description,
                    "details": node.details,
                    "position": node.position,
                    "parent_node_id": node.parent_node_id,
                    "has_children": node.has_children,
                }
                for node in scope.nodes
            ],
            "edges": [
                {
                    "source": edge.source_node_key,
                    "target": edge.target_node_key,
                    "label": edge.label,
                    "kind": edge.kind,
                }
                for edge in scope.edges
            ],
        },
    )


def create_static_scopes(
    db: Session,
    project: Project,
    facts: list[FileFact],
) -> DesignScope:
    clear_existing_design(db, project.id)
    root = DesignScope(
        project_id=project.id,
        name=project.name,
        depth=0,
        status=DesignStatus.awaiting_approval,
    )
    db.add(root)
    db.flush()
    modules: dict[str, list[FileFact]] = defaultdict(list)
    for fact in facts:
        modules[fact.module].append(fact)
    layers: dict[str, DesignNode] = {}
    module_nodes: dict[str, DesignNode] = {}
    for module_index, (module, module_files) in enumerate(sorted(modules.items())):
        layer_key, layer_label = architecture_layer(module)
        layer = layers.get(layer_key)
        if not layer:
            layer = DesignNode(
                scope_id=root.id,
                node_key=layer_key,
                kind="system",
                label=layer_label,
                description="依据仓库目录、清单与源码职责自动归纳的架构层。",
                details={
                    "architecture_role": "layer",
                    "architecture_role_description": "仓库静态分析生成的分层容器",
                    "evidence_refs": [],
                    "source_paths": [],
                },
                position={"x": 80, "y": 80 + len(layers) * 420},
                has_children=True,
            )
            db.add(layer)
            db.flush()
            layers[layer_key] = layer
        module_key = stable_key("module", module)
        refs = [fact.evidence_id for fact in module_files]
        source_paths = [fact.path for fact in module_files]
        module_node = DesignNode(
            scope_id=root.id,
            node_key=module_key,
            kind="service",
            label=module,
            description=f"由 {len(module_files)} 个源码文件组成的仓库模块。",
            details={
                "architecture_role": "module",
                "architecture_layer": layer_key.replace("_layer", ""),
                "evidence_refs": refs,
                "source_paths": source_paths,
            },
            position={
                "x": 48 + (module_index % 3) * 258,
                "y": 122 + (module_index // 3) * 128,
            },
            parent_node_id=layer_key,
            has_children=True,
        )
        db.add(module_node)
        db.flush()
        module_nodes[module] = module_node
        layer.details = {
            **layer.details,
            "evidence_refs": sorted(set(layer.details["evidence_refs"] + refs)),
            "source_paths": sorted(set(layer.details["source_paths"] + source_paths)),
        }
        module_scope = DesignScope(
            project_id=project.id,
            parent_scope_id=root.id,
            source_node_id=module_node.id,
            name=module,
            depth=1,
            status=DesignStatus.awaiting_approval,
        )
        db.add(module_scope)
        db.flush()
        file_nodes: dict[str, DesignNode] = {}
        for index, fact in enumerate(sorted(module_files, key=lambda item: item.path)):
            file_node = DesignNode(
                scope_id=module_scope.id,
                node_key=stable_key("file", fact.path),
                kind=file_kind(fact),
                label=Path(fact.path).name,
                description=f"{fact.language} 源码组件：{fact.path}",
                details={
                    "evidence_refs": [fact.evidence_id],
                    "source_paths": [fact.path],
                    "line_start": 1,
                    "symbol": "",
                    "language": fact.language,
                },
                position={"x": 80 + (index % 3) * 360, "y": 100 + (index // 3) * 210},
                has_children=bool(fact.symbols),
            )
            db.add(file_node)
            db.flush()
            file_nodes[fact.path] = file_node
            if not fact.symbols:
                continue
            symbol_scope = DesignScope(
                project_id=project.id,
                parent_scope_id=module_scope.id,
                source_node_id=file_node.id,
                name=Path(fact.path).name,
                depth=2,
                status=DesignStatus.awaiting_approval,
            )
            db.add(symbol_scope)
            db.flush()
            for symbol_index, symbol in enumerate(fact.symbols):
                db.add(
                    DesignNode(
                        scope_id=symbol_scope.id,
                        node_key=stable_key("symbol", f"{fact.path}:{symbol.name}"),
                        kind=symbol.kind,
                        label=symbol.name,
                        description=f"从 {fact.path}:{symbol.line_start} 识别的核心符号。",
                        details={
                            "evidence_refs": [symbol.evidence_id],
                            "source_paths": [fact.path],
                            "line_start": symbol.line_start,
                            "line_end": symbol.line_end,
                            "symbol": symbol.name,
                            "language": fact.language,
                        },
                        position={
                            "x": 80 + (symbol_index % 3) * 360,
                            "y": 100 + (symbol_index // 3) * 210,
                        },
                        has_children=False,
                    )
                )
            db.flush()
            db.add(revision_for(symbol_scope, "仓库静态分析"))
        for fact in module_files:
            source_node = file_nodes[fact.path]
            for imported in fact.imports:
                target = resolve_import(imported, fact, module_files)
                if not target or target.path == fact.path:
                    continue
                edge_evidence = evidence_id("import", fact.path, 1, imported)
                db.add(
                    DesignEdge(
                        scope_id=module_scope.id,
                        source_node_key=source_node.node_key,
                        target_node_key=file_nodes[target.path].node_key,
                        label="导入",
                        kind="dependency",
                    )
                )
                source_node.details = {
                    **source_node.details,
                    "relation_evidence_refs": sorted(
                        set(source_node.details.get("relation_evidence_refs", []) + [edge_evidence])
                    ),
                }
        db.flush()
        db.add(revision_for(module_scope, "仓库静态分析"))
    for fact in facts:
        source_module = module_nodes[fact.module]
        dependencies = list(source_module.details.get("dependencies", []))
        for imported in fact.imports:
            target = resolve_import(imported, fact, facts)
            if not target or target.module == fact.module:
                continue
            relation_id = evidence_id("import", fact.path, 1, imported)
            dependency = {
                "target_module": target.module,
                "source_path": fact.path,
                "target_path": target.path,
                "evidence_ref": relation_id,
            }
            if dependency not in dependencies:
                dependencies.append(dependency)
        if dependencies:
            source_module.details = {
                **source_module.details,
                "dependencies": dependencies,
                "relation_evidence_refs": sorted(
                    {item["evidence_ref"] for item in dependencies if item.get("evidence_ref")}
                ),
            }
    db.flush()
    db.add(revision_for(root, "仓库静态分析"))
    return root


def evidence_snapshot(facts: list[FileFact]) -> dict[str, Any]:
    evidence: dict[str, Any] = {}
    for fact in facts:
        evidence[fact.evidence_id] = {
            "kind": "file",
            "path": fact.path,
            "line_start": 1,
            "language": fact.language,
        }
        for symbol in fact.symbols:
            evidence[symbol.evidence_id] = {
                "kind": "symbol",
                "path": fact.path,
                "line_start": symbol.line_start,
                "line_end": symbol.line_end,
                "symbol": symbol.name,
            }
        for imported in fact.imports:
            relation_id = evidence_id("import", fact.path, 1, imported)
            evidence[relation_id] = {
                "kind": "import",
                "path": fact.path,
                "line_start": 1,
                "target": imported,
            }
    return {
        "evidence": evidence,
        "files": [asdict(fact) for fact in facts],
    }


def facts_from_snapshot(snapshot: dict[str, Any]) -> list[FileFact]:
    result: list[FileFact] = []
    for item in snapshot.get("files", []):
        result.append(
            FileFact(
                path=str(item["path"]),
                language=str(item["language"]),
                module=str(item["module"]),
                symbols=[SymbolFact(**symbol) for symbol in item.get("symbols", [])],
                imports=list(item.get("imports", [])),
                evidence_id=str(item["evidence_id"]),
            )
        )
    return result


def provider_ready(db: Session) -> bool:
    provider = db.scalar(
        select(ProviderConfig)
        .where(ProviderConfig.is_active.is_(True))
        .order_by(ProviderConfig.updated_at.desc())
    )
    return bool(provider and get_api_key(provider.secret_ref))


def validate_architecture_evidence(
    architecture: ArchitecturePayload,
    *,
    expected_keys: set[str],
    known_evidence: set[str],
) -> None:
    received_keys = {node.key for node in architecture.nodes}
    if received_keys != expected_keys:
        missing = sorted(expected_keys - received_keys)
        unknown = sorted(received_keys - expected_keys)
        raise ValueError(f"模型修改了仓库节点集合；缺失={missing[:5]}，未知={unknown[:5]}")
    layer_keys = {
        node.key for node in architecture.nodes if node.details.get("architecture_role") == "layer"
    }
    for node in architecture.nodes:
        refs = node.details.get("evidence_refs", [])
        if not isinstance(refs, list) or not refs:
            raise ValueError(f"模型返回的节点 {node.key} 缺少源码证据")
        unknown_refs = sorted(set(map(str, refs)) - known_evidence)
        if unknown_refs:
            raise ValueError(f"模型返回的节点 {node.key} 引用了未知证据：{unknown_refs[:5]}")
        if (
            node.details.get("architecture_role") == "module"
            and node.parent_node_id not in layer_keys
        ):
            raise ValueError(f"模型返回的模块 {node.key} 未归属到有效架构层")


async def enrich_root_architecture(
    db: Session,
    project: Project,
    run: RepositoryAnalysisRun,
) -> None:
    root = db.get(DesignScope, run.root_scope_id) if run.root_scope_id else None
    if not root:
        raise ValueError("静态架构根节点不存在")
    current_nodes = [
        {
            "key": node.node_key,
            "kind": node.kind,
            "label": node.label,
            "description": node.description,
            "details": node.details,
            "parent_node_id": node.parent_node_id,
            "has_children": node.has_children,
        }
        for node in root.nodes
    ]
    evidence = (run.evidence_snapshot or {}).get("evidence", {})
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    evidence_context = await TaskContextAssembler(
        db,
        project,
        provider,
        client=client,
    ).assemble(
        task="根据仓库证据整理顶层架构",
        fixed_prompt_tokens=3000,
        sections=[
            ContextSection(
                "repository",
                "仓库证据索引",
                evidence,
                ["repository-analysis-evidence"],
                100,
            )
        ],
    )
    prompt = f"""请根据已有仓库证据整理顶层架构的中文名称、职责和分层。
项目：{project.name}
当前节点：{json.dumps(current_nodes, ensure_ascii=False)}
证据索引：{evidence_context}

严格要求：
1. nodes 必须保留当前全部 key，不能新增或删除 key。
2. 每个节点必须原样保留 details.evidence_refs，不能引用证据索引之外的 ID。
3. 可以调整模块的 parent_node_id，但只能指向现有 layer 节点。
4. 只优化 label、description、架构分层与职责，不得虚构组件、文件或依赖。
5. 顶层 edges 必须为空数组；所有面向用户的说明使用{ui_language_name()}。"""
    architecture = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=prompt,
        schema=ArchitecturePayload,
    )
    original_by_key = {node.node_key: node for node in root.nodes}
    preserved_detail_keys = {
        "evidence_refs",
        "relation_evidence_refs",
        "source_paths",
        "dependencies",
        "architecture_role",
    }
    for node in architecture.nodes:
        original = original_by_key.get(node.key)
        if not original:
            continue
        original_details = dict(original.details or {})
        node.details = original_details | dict(node.details or {})
        for key in preserved_detail_keys:
            if key in original_details:
                node.details[key] = original_details[key]
    validate_architecture_evidence(
        architecture,
        expected_keys={node.node_key for node in root.nodes},
        known_evidence=set(evidence),
    )
    position_generated_nodes(architecture.nodes, is_root=True)
    architecture.edges = []
    root.revision += 1
    replace_graph(db, root, architecture.nodes, [])
    save_revision(db, root, "仓库语义整理")
    db.commit()


def infer_project_metadata(project: Project) -> None:
    manifests = (project.scan_summary or {}).get("manifests", {})
    readme = next(
        (content for path, content in manifests.items() if Path(path).name.lower() == "readme.md"),
        "",
    )
    package = next(
        (content for path, content in manifests.items() if Path(path).name == "package.json"),
        "",
    )
    package_description = ""
    if package:
        try:
            package_description = str(json.loads(package).get("description") or "")
        except json.JSONDecodeError:
            pass
    first_paragraph = next(
        (
            line.strip("# ").strip()
            for line in readme.splitlines()
            if line.strip() and not line.lstrip().startswith(("```", "![", "[!"))
        ),
        "",
    )
    if not project.goal:
        project.goal = package_description or first_paragraph or f"维护和演进 {project.name}"
    if not project.description:
        project.description = first_paragraph or package_description or "从已有仓库自动导入。"


def approve_imported_design(db: Session, project: Project) -> None:
    capabilities = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project.id)).all()
    )
    scopes = list(
        db.scalars(
            select(DesignScope)
            .where(DesignScope.project_id == project.id)
            .order_by(DesignScope.depth.desc())
        ).all()
    )
    for scope in scopes:
        scope.status = DesignStatus.approved
        db.add(
            Approval(
                scope_id=scope.id,
                revision=scope.revision,
                note="仓库解析完成后自动确认",
            )
        )
        for node in scope.nodes:
            category = {
                "function": "function",
                "interface": "interface",
                "type": "type",
                "data": "type",
                "variable": "variable",
            }.get(node.kind)
            if not category:
                continue
            if not is_shareable_capability_node(node.kind, node.details):
                continue
            signature = str((node.details or {}).get("signature") or "")
            instructions = {"signature": signature, "extras": node.details}
            key = capability_stable_key(category, node.label, instructions)
            existing = find_capability(
                capabilities,
                category,
                node.label,
                instructions,
                provider=scope.name,
                summary=node.description,
            )
            if not existing:
                existing = SharedCapability(
                    project_id=project.id,
                    stable_key=key,
                    category=category,
                    name=node.label,
                    summary=node.description,
                    provider=scope.name,
                    source="repository",
                    status="ready",
                    implementation_status="implemented",
                    instructions=instructions,
                )
                db.add(existing)
                capabilities.append(existing)
            else:
                existing.source = "repository"
                existing.implementation_status = "implemented"
                if signature:
                    existing.instructions = instructions
    consolidate_project_capabilities(db, project.id)


async def publish(run: RepositoryAnalysisRun, job: Job | None) -> None:
    await event_bus.publish(
        {
            "type": "repository.analysis.updated",
            "analysis": RepositoryAnalysisRead.model_validate(run).model_dump(mode="json"),
        }
    )
    if job:
        await event_bus.publish(
            {
                "type": "job.updated",
                "job": JobRead.model_validate(job).model_dump(mode="json"),
            }
        )


def launch_repository_analysis(run_id: str) -> None:
    task = running_analyses.get(run_id)
    if task and not task.done():
        return
    task = asyncio.create_task(execute_repository_analysis(run_id))
    running_analyses[run_id] = task
    task.add_done_callback(lambda _: running_analyses.pop(run_id, None))


def create_repository_analysis(db: Session, project: Project) -> RepositoryAnalysisRun:
    active = db.scalar(
        select(RepositoryAnalysisRun).where(
            RepositoryAnalysisRun.project_id == project.id,
            RepositoryAnalysisRun.status.in_(
                [
                    "queued",
                    "scanning",
                    "static_ready",
                    "waiting_for_model",
                    "enriching",
                    "finalizing",
                ]
            ),
        )
    )
    if active:
        return active
    job = Job(
        project_id=project.id,
        kind="repository_analysis",
        status=JobStatus.queued,
        progress=0,
        message="仓库解析已排队",
    )
    db.add(job)
    db.flush()
    run = RepositoryAnalysisRun(
        project_id=project.id,
        job_id=job.id,
        status="queued",
        message="仓库解析已排队",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


async def execute_repository_analysis(run_id: str) -> None:
    with SessionLocal() as db:
        run = db.get(RepositoryAnalysisRun, run_id)
        if not run:
            return
        project = db.get(Project, run.project_id)
        job = db.get(Job, run.job_id) if run.job_id else None
        if not project:
            return
        try:
            retry_ids = set((run.evidence_snapshot or {}).get("retry_branch_ids", []))
            branch_retry_completed = False
            if (
                run.status in {"queued", "interrupted", "failed"}
                and retry_ids
                and (run.evidence_snapshot or {}).get("files")
            ):
                run.status = "scanning"
                run.message = "正在重试失败的源码分支"
                if job:
                    job.status = JobStatus.running
                    job.message = run.message
                    job.error = None
                facts = facts_from_snapshot(run.evidence_snapshot)
                fact_by_path = {fact.path: fact for fact in facts}
                selected = [
                    branch for branch in run.failed_branches if branch.get("branch_id") in retry_ids
                ]
                remaining = [
                    branch
                    for branch in run.failed_branches
                    if branch.get("branch_id") not in retry_ids
                ]
                for index, branch in enumerate(selected):
                    relative = str(branch.get("path") or "")
                    try:
                        fact = parse_file(Path(project.path), relative)
                        if fact:
                            fact_by_path[relative] = fact
                        else:
                            raise ValueError("该文件仍无法解析")
                    except Exception as exc:
                        remaining.append(
                            {
                                "branch_id": branch.get("branch_id"),
                                "path": relative,
                                "error": str(exc),
                            }
                        )
                    run.progress = min(
                        58,
                        5 + int(50 * (index + 1) / max(len(selected), 1)),
                    )
                    if job:
                        job.progress = run.progress
                    db.commit()
                    await publish(run, job)
                facts = list(fact_by_path.values())
                root = create_static_scopes(db, project, facts)
                run.root_scope_id = root.id
                run.evidence_snapshot = evidence_snapshot(facts)
                run.failed_branches = remaining
                run.discovered_nodes = sum(len(fact.symbols) + 1 for fact in facts)
                run.status = "static_ready"
                run.progress = 60
                run.message = "失败分支已重试，准备继续语义整理"
                if job:
                    job.progress = run.progress
                    job.message = run.message
                db.commit()
                await publish(run, job)
                branch_retry_completed = True

            if run.status in {"queued", "interrupted", "failed"} and not branch_retry_completed:
                run.status = "scanning"
                run.progress = 2
                run.message = "正在扫描仓库并提取源码证据"
                if job:
                    job.status = JobStatus.running
                    job.progress = run.progress
                    job.message = run.message
                    job.error = None
                project.scan_summary = scan_repository(Path(project.path), max_files=2000)
                files = [
                    item
                    for item in (project.scan_summary or {}).get("files", [])
                    if Path(item).suffix.lower() in ANALYZABLE_SUFFIXES and not is_generated(item)
                ]
                run.total_files = len(files)
                run.source_fingerprint = source_fingerprint(Path(project.path), files)
                db.commit()
                await publish(run, job)
                facts: list[FileFact] = []
                failures: list[dict[str, Any]] = []
                for index, relative in enumerate(files):
                    try:
                        fact = parse_file(Path(project.path), relative)
                        if fact:
                            facts.append(fact)
                    except Exception as exc:
                        failures.append(
                            {
                                "branch_id": evidence_id("file", relative),
                                "path": relative,
                                "error": str(exc),
                            }
                        )
                    run.processed_files = index + 1
                    run.discovered_nodes = sum(len(fact.symbols) + 1 for fact in facts)
                    run.progress = min(55, 5 + int(50 * (index + 1) / max(len(files), 1)))
                    if index % 20 == 0 or index + 1 == len(files):
                        run.message = f"正在解析源码：{index + 1}/{len(files)}"
                        if job:
                            job.progress = run.progress
                            job.message = run.message
                        db.commit()
                        await publish(run, job)
                if not facts:
                    raise ValueError("仓库中未找到可解析的源码文件")
                root = create_static_scopes(db, project, facts)
                infer_project_metadata(project)
                run.root_scope_id = root.id
                run.evidence_snapshot = evidence_snapshot(facts)
                run.failed_branches = failures
                run.status = "static_ready"
                run.progress = 60
                run.message = "静态结构已生成，准备进行语义整理"
                if job:
                    job.progress = run.progress
                    job.message = run.message
                db.commit()
                await publish(run, job)

            if not provider_ready(db):
                run.status = "waiting_for_model"
                run.progress = max(run.progress, 60)
                run.message = "静态结构已完成，等待配置大模型后继续"
                if job:
                    job.status = JobStatus.queued
                    job.progress = run.progress
                    job.message = run.message
                db.commit()
                await publish(run, job)
                return

            run.status = "enriching"
            run.progress = 68
            run.message = "正在生成仓库简报、计划和技术路线"
            if job:
                job.status = JobStatus.running
                job.progress = run.progress
                job.message = run.message
            db.commit()
            await publish(run, job)
            _, _, technology = await create_intake(db, project)
            await enrich_root_architecture(db, project, run)
            latest_route = db.scalar(
                select(TechnologyRoute)
                .where(TechnologyRoute.project_id == project.id)
                .order_by(TechnologyRoute.revision.desc())
            )
            if latest_route:
                latest_route.status = "approved"
            elif technology:
                db.add(
                    TechnologyRoute(
                        project_id=project.id,
                        revision=next_technology_revision(db, project.id),
                        status="approved",
                        content=technology.model_dump(),
                    )
                )
            run.status = "finalizing"
            run.progress = 90
            run.message = "正在确认架构并汇总共享能力"
            if job:
                job.progress = run.progress
                job.message = run.message
            db.commit()
            await publish(run, job)
            if not run.failed_branches:
                approve_imported_design(db, project)
            run.status = "failed" if run.failed_branches else "completed"
            run.progress = 100
            run.message = (
                "仓库解析完成，全部结构已确认"
                if not run.failed_branches
                else "仓库解析完成，但部分文件需要重试"
            )
            if job:
                job.status = JobStatus.completed if not run.failed_branches else JobStatus.failed
                job.progress = 100
                job.message = run.message
                job.error = (
                    str(run.failed_branches[0].get("error")) if run.failed_branches else None
                )
                job.result = {
                    "analysis_id": run.id,
                    "root_scope_id": run.root_scope_id,
                    "files": run.processed_files,
                    "nodes": run.discovered_nodes,
                    "failed_branches": run.failed_branches,
                }
            db.commit()
            await publish(run, job)
        except Exception as exc:
            run.status = "failed"
            run.message = "仓库解析失败"
            if job:
                job.status = JobStatus.failed
                job.error = str(exc)
                job.message = run.message
            db.commit()
            await publish(run, job)


def resume_waiting_analyses(db: Session) -> list[str]:
    run_ids = list(
        db.scalars(
            select(RepositoryAnalysisRun.id).where(
                RepositoryAnalysisRun.status == "waiting_for_model"
            )
        ).all()
    )
    for run_id in run_ids:
        run = db.get(RepositoryAnalysisRun, run_id)
        if run:
            run.status = "static_ready"
            run.message = "模型已配置，准备继续语义整理"
    db.commit()
    return run_ids
