import hashlib
import json
import re
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.locale import ui_language_name
from app.models import (
    DesignNode,
    DesignScope,
    Project,
    ProjectActionRun,
    SharedCapability,
    SharedCapabilityRevision,
)
from app.schemas import CapabilityChange, CapabilitySelection
from app.services.llm import OpenAICompatibleClient
from app.services.prompts import CAPABILITY_SELECTION_PROMPT, PRODUCT_DESIGNER
from app.services.workspace import IGNORED_NAMES


def normalize_capability_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).strip().casefold()
    return re.sub(r"\s+", " ", normalized)


def capability_identity(
    category: str,
    name: str,
    instructions: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    field = "location" if category.startswith("external_") else "signature"
    return (
        normalize_capability_text(category),
        normalize_capability_text(name),
        normalize_capability_text(str((instructions or {}).get(field, ""))),
    )


def _operation_symbol(signature: str) -> str:
    patterns = [
        re.compile(r"\bfunc\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)"),
        re.compile(
            r"\b(?:function|def|fn)\s+([A-Za-z_]\w*)",
            re.IGNORECASE,
        ),
        re.compile(r"\b([A-Za-z_]\w*)\s*\("),
    ]
    for pattern in patterns:
        match = pattern.search(signature)
        if match:
            return match.group(1)
    return ""


def _provider_family(
    provider: str,
    name: str,
    summary: str,
    instructions: dict[str, Any] | None,
) -> str:
    text = normalize_capability_text(
        " ".join(
            (
                provider,
                name,
                summary,
                str((instructions or {}).get("signature", "")),
                str((instructions or {}).get("location", "")),
            )
        )
    )
    families = {
        "grpc": ("grpc", "protobuf", "proto ", "rpc "),
        "http": ("http", "rest", "gin.", "/api/"),
        "storage": ("storage", "repository", "database", "sqlite", "存储", "数据库"),
        "query": ("query service", "查询服务"),
        "frontend": ("frontend", "react", "vue", "页面", "控件", "图表"),
    }
    return next(
        (
            family
            for family, markers in families.items()
            if any(marker in text for marker in markers)
        ),
        normalize_capability_text(provider),
    )


def _operation_key(
    name: str,
    summary: str,
    instructions: dict[str, Any] | None,
) -> str:
    signature = str((instructions or {}).get("signature", ""))
    raw = _operation_symbol(signature) or name
    normalized = normalize_capability_text(raw)
    replacements = {
        "查询日志处理函数": "查询日志",
        "查询日志处理器": "查询日志",
        "写入日志处理函数": "写入日志",
        "写入日志处理器": "写入日志",
        "写日志处理函数": "写日志",
        "写日志处理器": "写日志",
    }
    normalized = replacements.get(normalized, normalized)
    aliases = {
        "querylogs": (
            "querylogs",
            "querylog",
            "查询日志",
            "日志查询",
        ),
        "writelog": (
            "writelog",
            "writelogs",
            "写入日志",
            "写日志",
            "日志写入",
        ),
        "querystats": (
            "querystats",
            "日志统计",
            "统计查询",
        ),
    }
    compact = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", normalized)
    for canonical, markers in aliases.items():
        if any(marker in compact for marker in markers):
            return canonical
    normalized = re.sub(
        r"(?i)(http|grpc|api|handler|processor|service|function|func|"
        r"request|response|处理函数|处理器|函数|请求)$",
        "",
        normalized,
    )
    normalized = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", "", normalized)
    if normalized:
        return normalized
    return re.sub(
        r"[^a-z0-9\u4e00-\u9fff]+",
        "",
        normalize_capability_text(summary)[:80],
    )


def capability_semantic_identity(
    category: str,
    name: str,
    provider: str = "",
    instructions: dict[str, Any] | None = None,
    summary: str = "",
) -> tuple[str, str, str]:
    if category.startswith("external_"):
        return capability_identity(category, name, instructions)
    return (
        normalize_capability_text(category),
        _provider_family(provider, name, summary, instructions),
        _operation_key(name, summary, instructions),
    )


def capability_stable_key(
    category: str,
    name: str,
    instructions: dict[str, Any] | None = None,
) -> str:
    identity = "\x1f".join(capability_identity(category, name, instructions))
    digest = hashlib.sha256(identity.encode()).hexdigest()[:32]
    return f"capability:{normalize_capability_text(category) or 'other'}:{digest}"


# 只有真正需要跨组件共用或协调的节点才应进入共享能力目录：
# interface / type 是调用者与实现者都必须遵守的公共契约（能指导下游设计与实现），
# 或者节点显式标记了 details.shared / visibility=public。
# 普通内部 function / variable 属于单个模块的私有实现，写入只会稀释模型上下文。
_CONTRACT_CAPABILITY_KINDS = {"interface", "type"}


def is_shareable_capability_node(kind: str, details: dict[str, Any] | None) -> bool:
    detail = details or {}
    if detail.get("shared") is True:
        return True
    visibility = str(detail.get("visibility") or "").strip().casefold()
    if visibility == "public":
        return True
    return kind in _CONTRACT_CAPABILITY_KINDS


def prune_non_shareable_capabilities(db: Session, project_id: str) -> int:
    """删除不再符合共享标准的设计来源共享能力。

    保留：手动创建 / 外部集成 / 仓库解析 / 仍被 capability_refs 引用的能力，
    以及仍对应“可共享契约节点”的设计能力。其余由旧规则批量写入的内部实现噪音删除。
    """
    capabilities = list(
        db.scalars(
            select(SharedCapability).where(SharedCapability.project_id == project_id)
        ).all()
    )
    referenced_keys: set[str] = set()
    nodes = list(
        db.scalars(
            select(DesignNode)
            .join(DesignScope, DesignNode.scope_id == DesignScope.id)
            .where(DesignScope.project_id == project_id)
        ).all()
    )
    shareable_keys: set[str] = set()
    for node in nodes:
        details = dict(node.details or {})
        for key in details.get("capability_refs", []) or []:
            referenced_keys.add(str(key))
        if not is_shareable_capability_node(node.kind, details):
            continue
        category = {
            "function": "function",
            "interface": "interface",
            "type": "type",
            "data": "type",
            "variable": "variable",
        }.get(node.kind, "other")
        signature = str(details.get("signature") or details.get("endpoint") or "")
        shareable_keys.add(
            capability_stable_key(category, node.label, {"signature": signature})
        )
    removed = 0
    for item in capabilities:
        if item.source != "design":
            continue
        if item.category.startswith("external_"):
            continue
        if item.stable_key in referenced_keys or item.stable_key in shareable_keys:
            continue
        db.delete(item)
        removed += 1
    db.flush()
    return removed


def capability_fingerprint(item: SharedCapability | dict[str, Any]) -> str:
    if isinstance(item, SharedCapability):
        payload = {
            "stable_key": item.stable_key,
            "category": item.category,
            "name": item.name,
            "summary": item.summary,
            "provider": item.provider,
            "source": item.source,
            "status": item.status,
            "implementation_status": item.implementation_status,
            "instructions": item.instructions,
        }
    else:
        payload = dict(item)
    return hashlib.sha256(
        json.dumps(payload, ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()


def capability_snapshot(item: SharedCapability) -> dict[str, Any]:
    return {
        "id": item.id,
        "project_id": item.project_id,
        "stable_key": item.stable_key,
        "category": item.category,
        "name": item.name,
        "summary": item.summary,
        "provider": item.provider,
        "source": item.source,
        "status": item.status,
        "implementation_status": item.implementation_status,
        "instructions": dict(item.instructions or {}),
    }


def validate_capability_changes(
    db: Session,
    project_id: str,
    changes: list[CapabilityChange],
    *,
    action_type: str,
    allow_contract_drift: bool = False,
) -> list[dict[str, Any]]:
    if changes and action_type != "contract_repair" and not allow_contract_drift:
        raise ValueError("只有契约修复或已诊断的共享契约漂移任务可以修改共享能力")
    rows = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project_id)).all()
    )
    by_key = {item.stable_key: capability_snapshot(item) for item in rows}
    for change in changes:
        existing = by_key.get(change.stable_key or "")
        if change.action in {"update", "delete"} and not existing:
            raise ValueError(f"未找到要{change.action}的共享能力：{change.stable_key}")
        if (
            existing
            and change.before_fingerprint
            and capability_fingerprint(existing) != change.before_fingerprint
        ):
            raise ValueError(f"共享能力已变化，需要重新生成计划：{change.stable_key}")
        if change.action == "delete":
            del by_key[change.stable_key or ""]
            continue
        payload = change.capability
        if not payload:
            raise ValueError("共享能力变更缺少完整定义")
        instructions = payload.instructions.model_dump()
        key = change.stable_key or capability_stable_key(
            payload.category,
            payload.name,
            instructions,
        )
        candidate = {
            "stable_key": key,
            "category": payload.category,
            "name": payload.name,
            "summary": payload.summary,
            "provider": payload.provider,
            "source": payload.source,
            "status": payload.status,
            "implementation_status": payload.implementation_status,
            "instructions": instructions,
        }
        duplicate = next(
            (
                item
                for stable_key, item in by_key.items()
                if stable_key != key
                and capability_semantic_identity(
                    item["category"],
                    item["name"],
                    item.get("provider", ""),
                    item["instructions"],
                    item.get("summary", ""),
                )
                == capability_semantic_identity(
                    candidate["category"],
                    candidate["name"],
                    candidate.get("provider", ""),
                    candidate["instructions"],
                    candidate.get("summary", ""),
                )
            ),
            None,
        )
        if duplicate:
            raise ValueError(f"共享能力变更会产生重复定义：{payload.name}")
        by_key[key] = candidate
    return list(by_key.values())


def apply_capability_changes(
    db: Session,
    project_action: ProjectActionRun,
    changes: list[CapabilityChange],
    commit_sha: str,
) -> list[SharedCapabilityRevision]:
    revisions: list[SharedCapabilityRevision] = []
    for change in changes:
        item = (
            db.scalar(
                select(SharedCapability).where(
                    SharedCapability.project_id == project_action.project_id,
                    SharedCapability.stable_key == change.stable_key,
                )
            )
            if change.stable_key
            else None
        )
        before = capability_snapshot(item) if item else None
        if change.action == "delete":
            capability_id = item.id if item else None
            if item:
                db.delete(item)
            after = None
        else:
            payload = change.capability
            if not payload:
                raise ValueError("共享能力变更缺少完整定义")
            instructions = payload.instructions.model_dump()
            if not item:
                item = SharedCapability(
                    project_id=project_action.project_id,
                    stable_key=change.stable_key
                    or capability_stable_key(
                        payload.category,
                        payload.name,
                        instructions,
                    ),
                )
                db.add(item)
            for key, value in payload.model_dump(exclude={"stable_key"}).items():
                setattr(
                    item,
                    key,
                    instructions if key == "instructions" else value,
                )
            if change.stable_key:
                item.stable_key = change.stable_key
            db.flush()
            capability_id = item.id
            after = capability_snapshot(item)
        revision = SharedCapabilityRevision(
            project_id=project_action.project_id,
            capability_id=capability_id,
            project_action_id=project_action.id,
            action=change.action,
            before=before,
            after=after,
            commit_sha=commit_sha,
        )
        db.add(revision)
        revisions.append(revision)
    return revisions


def reconcile_capabilities_from_repository(
    db: Session,
    project_id: str,
    root: Path,
    stable_keys: set[str],
) -> list[SharedCapability]:
    from app.services.repository_analysis import (
        ANALYZABLE_SUFFIXES,
        parse_file,
    )

    if not stable_keys:
        return []
    capabilities = list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.project_id == project_id,
                SharedCapability.stable_key.in_(stable_keys),
            )
        ).all()
    )
    by_name = {item.name: item for item in capabilities}
    unresolved = set(by_name)
    for path in sorted(root.rglob("*")):
        if not unresolved or not path.is_file() or path.suffix.lower() not in ANALYZABLE_SUFFIXES:
            continue
        relative = path.relative_to(root)
        if any(part in IGNORED_NAMES or part == ".git" for part in relative.parts):
            continue
        fact = parse_file(root, relative.as_posix())
        if not fact:
            continue
        content = path.read_text(errors="replace").splitlines()
        for symbol in fact.symbols:
            capability = by_name.get(symbol.name)
            if not capability or symbol.name not in unresolved:
                continue
            instructions = dict(capability.instructions or {})
            instructions["signature"] = "\n".join(
                content[symbol.line_start - 1 : symbol.line_end]
            ).strip()
            capability.instructions = instructions
            capability.provider = relative.as_posix()
            capability.implementation_status = "implemented"
            unresolved.remove(symbol.name)
    db.flush()
    return capabilities


def find_capability(
    capabilities: list[SharedCapability],
    category: str,
    name: str,
    instructions: dict[str, Any] | None = None,
    *,
    provider: str = "",
    summary: str = "",
) -> SharedCapability | None:
    identity = capability_identity(category, name, instructions)
    exact = next(
        (
            item
            for item in capabilities
            if capability_identity(item.category, item.name, item.instructions) == identity
        ),
        None,
    )
    if exact:
        return exact
    semantic = capability_semantic_identity(
        category,
        name,
        provider,
        instructions,
        summary,
    )
    if not semantic[2]:
        return None
    return next(
        (
            item
            for item in capabilities
            if capability_semantic_identity(
                item.category,
                item.name,
                item.provider,
                item.instructions,
                item.summary,
            )
            == semantic
        ),
        None,
    )


def consolidate_project_capabilities(
    db: Session,
    project_id: str,
) -> int:
    capabilities = list(
        db.scalars(
            select(SharedCapability)
            .where(SharedCapability.project_id == project_id)
            .order_by(SharedCapability.created_at)
        ).all()
    )
    groups: dict[tuple[str, str, str], list[SharedCapability]] = {}
    for item in capabilities:
        identity = capability_semantic_identity(
            item.category,
            item.name,
            item.provider,
            item.instructions,
            item.summary,
        )
        if identity[2]:
            groups.setdefault(identity, []).append(item)
    removed = 0
    nodes = list(
        db.scalars(
            select(DesignNode)
            .join(DesignScope, DesignNode.scope_id == DesignScope.id)
            .where(DesignScope.project_id == project_id)
        ).all()
    )
    for duplicates in groups.values():
        if len(duplicates) < 2:
            continue
        canonical = max(
            duplicates,
            key=lambda item: (
                item.implementation_status == "implemented",
                item.source == "repository",
                bool((item.instructions or {}).get("signature")),
                -capabilities.index(item),
            ),
        )
        for duplicate in duplicates:
            if duplicate.id == canonical.id:
                continue
            canonical.implementation_status = (
                "implemented"
                if "implemented"
                in {
                    canonical.implementation_status,
                    duplicate.implementation_status,
                }
                else "planned"
            )
            if duplicate.status == "ready":
                canonical.status = "ready"
            if duplicate.source == "repository":
                canonical.source = "repository"
            if not (canonical.instructions or {}).get("signature") and (
                duplicate.instructions or {}
            ).get("signature"):
                canonical.instructions = dict(duplicate.instructions or {})
            providers = {value for value in (canonical.provider, duplicate.provider) if value}
            extras = dict((canonical.instructions or {}).get("extras") or {})
            extras["providers"] = sorted(providers | set(extras.get("providers", [])))
            canonical.instructions = dict(canonical.instructions or {}) | {"extras": extras}
            for node in nodes:
                details = dict(node.details or {})
                refs = list(details.get("capability_refs", []))
                if duplicate.stable_key not in refs:
                    continue
                details["capability_refs"] = list(
                    dict.fromkeys(
                        canonical.stable_key if key == duplicate.stable_key else key for key in refs
                    )
                )
                node.details = details
            db.delete(duplicate)
            removed += 1
    db.flush()
    return removed


def capability_catalog(db: Session, project_id: str) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SharedCapability)
        .where(SharedCapability.project_id == project_id)
        .order_by(SharedCapability.category, SharedCapability.name)
    ).all()
    return [
        {
            "stable_key": item.stable_key,
            "category": item.category,
            "name": item.name,
            "summary": item.summary,
            "provider": item.provider,
            "status": item.status,
            "implementation_status": item.implementation_status,
        }
        for item in rows
    ]


def capability_details(
    db: Session,
    project_id: str,
    stable_keys: list[str],
    *,
    limit: int | None = 20,
) -> list[dict[str, Any]]:
    unique = list(dict.fromkeys(stable_keys))
    if limit is not None:
        unique = unique[:limit]
    if not unique:
        return []
    rows = db.scalars(
        select(SharedCapability).where(
            SharedCapability.project_id == project_id,
            SharedCapability.stable_key.in_(unique),
        )
    ).all()
    by_key = {item.stable_key: item for item in rows}
    return [
        {
            "stable_key": item.stable_key,
            "category": item.category,
            "name": item.name,
            "summary": item.summary,
            "provider": item.provider,
            "status": item.status,
            "implementation_status": item.implementation_status,
            "instructions": dict(item.instructions or {}),
        }
        for key in unique
        if (item := by_key.get(key)) is not None
    ]


async def select_capabilities(
    db: Session,
    project_id: str,
    task: str,
    *,
    client: OpenAICompatibleClient | None = None,
) -> list[dict[str, Any]]:
    catalog = capability_catalog(db, project_id)
    selectable = [item for item in catalog if item["status"] == "ready"]
    if not selectable:
        return []
    project = db.get(Project, project_id)
    if not project:
        raise ValueError("未找到共享能力所属项目")
    model = client
    if model is None:
        from app.services.design import active_provider

        provider = active_provider(db)
        model = OpenAICompatibleClient(provider)
    else:
        provider = SimpleNamespace(
            context_window_tokens=getattr(model, "context_window_tokens", 128000),
            output_reserve_tokens=getattr(model, "output_reserve_tokens", 8000),
        )
    from app.services.context import ContextSection, TaskContextAssembler

    catalog_context = await TaskContextAssembler(
        db,
        project,
        provider,
        client=model,
    ).assemble(
        task="选择当前任务需要的共享能力",
        fixed_prompt_tokens=2000,
        sections=[
            ContextSection(
                "interface_document",
                "可用共享能力目录",
                selectable,
                ["shared-capabilities"],
                100,
            )
        ],
    )
    selection = await model.complete_json(
        system=PRODUCT_DESIGNER.format(language=ui_language_name()),
        prompt=CAPABILITY_SELECTION_PROMPT.format(
            task=task,
            catalog=catalog_context,
            language=ui_language_name(),
        ),
        schema=CapabilitySelection,
    )
    allowed = {item["stable_key"] for item in selectable}
    keys = [key for key in dict.fromkeys(selection.stable_keys) if key in allowed]
    return capability_details(db, project_id, keys)


# ── Capability-Scope Binding ──

EXTERNAL_CATEGORY_PREFIXES = {
    "external_api",
    "external_grpc",
    "external_graphql",
    "external_websocket",
    "external_webhook",
    "external_message_queue",
    "external_database",
    "external_cache",
    "external_object_storage",
    "external_file_transfer",
    "external_function",
    "external_sdk",
}


def is_external_category(category: str) -> bool:
    return category in EXTERNAL_CATEGORY_PREFIXES


def bind_capability_to_scope(
    db: Session,
    capability_id: str,
    scope_id: str,
) -> SharedCapability | None:
    capability = db.get(SharedCapability, capability_id)
    if not capability:
        raise ValueError("共享能力不存在")
    scope = db.get(DesignScope, scope_id)
    if not scope:
        raise ValueError("设计作用域不存在")
    if capability.project_id != scope.project_id:
        raise ValueError("共享能力与作用域必须属于同一项目")
    capability.bound_scope_id = scope_id
    capability.provider = scope.name
    db.flush()
    return capability


def unbind_capability(
    db: Session,
    capability_id: str,
) -> SharedCapability | None:
    capability = db.get(SharedCapability, capability_id)
    if not capability:
        raise ValueError("共享能力不存在")
    capability.bound_scope_id = None
    db.flush()
    return capability


def get_scope_capabilities(
    db: Session,
    scope_id: str,
) -> list[SharedCapability]:
    return list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.bound_scope_id == scope_id,
            )
        ).all()
    )
