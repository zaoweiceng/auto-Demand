import json
from collections import deque
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.locale import ui_language_name
from app.models import (
    Approval,
    DesignEdge,
    DesignNode,
    DesignRevision,
    DesignScope,
    DesignStatus,
    Project,
    ProjectBriefRevision,
    ProjectPlanRevision,
    ProviderConfig,
    SharedCapability,
    TechnologyRoute,
)
from app.schemas import (
    ArchitecturePayload,
    BriefContent,
    EdgePayload,
    NodePayload,
    PlanContent,
    ScopeGraphUpdate,
    TechnologyContent,
)
from app.services.capabilities import (
    capability_stable_key,
    consolidate_project_capabilities,
    find_capability,
    is_shareable_capability_node,
    prune_non_shareable_capabilities,
    select_capabilities,
)
from app.services.context import ContextSection, TaskContextAssembler
from app.services.llm import OpenAICompatibleClient
from app.services.prompts import (
    ARCHITECTURE_PROMPT,
    BRIEF_PROMPT,
    CHILD_ARCHITECTURE_PROMPT,
    PLAN_PROMPT,
    PRODUCT_DESIGNER,
    REDESIGN_PROMPT,
    TECHNOLOGY_PROMPT,
)


def active_provider(db: Session) -> ProviderConfig:
    provider = db.scalar(
        select(ProviderConfig)
        .where(ProviderConfig.is_active.is_(True))
        .order_by(ProviderConfig.updated_at.desc())
    )
    if not provider:
        raise ValueError("请先配置并启用大模型服务")
    return provider


async def create_intake(
    db: Session, project: Project
) -> tuple[BriefContent, PlanContent, TechnologyContent]:
    provider = active_provider(db)
    client = OpenAICompatibleClient(provider)
    language = ui_language_name()
    repository = "用户未授权向模型发送仓库上下文。"
    if project.share_repository_context:
        repository = await TaskContextAssembler(
            db,
            project,
            provider,
            client=client,
        ).assemble(
            task="生成项目简报与技术路线",
            fixed_prompt_tokens=3000,
            sections=[
                ContextSection(
                    "repository",
                    "仓库扫描摘要",
                    project.scan_summary or {},
                    ["repository-scan"],
                    100,
                )
            ],
        )
    brief = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=BRIEF_PROMPT.format(
            name=project.name,
            goal=project.goal,
            description=project.description,
            repository=repository,
            language=language,
        ),
        schema=BriefContent,
    )
    plan = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=PLAN_PROMPT.format(
            brief=brief.model_dump_json(),
            language=language,
        ),
        schema=PlanContent,
    )
    technology = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=TECHNOLOGY_PROMPT.format(
            brief=brief.model_dump_json(),
            repository=repository,
            language=language,
        ),
        schema=TechnologyContent,
    )
    brief_revision = next_revision(db, ProjectBriefRevision, project.id)
    plan_revision = next_revision(db, ProjectPlanRevision, project.id)
    db.add_all(
        [
            ProjectBriefRevision(
                project_id=project.id,
                revision=brief_revision,
                content=brief.model_dump(),
            ),
            ProjectPlanRevision(
                project_id=project.id,
                revision=plan_revision,
                content=plan.model_dump(),
            ),
            TechnologyRoute(
                project_id=project.id,
                revision=next_technology_revision(db, project.id),
                status="draft",
                content=technology.model_dump(),
            ),
        ]
    )
    db.commit()
    return brief, plan, technology


RevisionModel = type[ProjectBriefRevision] | type[ProjectPlanRevision]


def next_revision(db: Session, model: RevisionModel, project_id: str) -> int:
    current = db.scalar(select(func.max(model.revision)).where(model.project_id == project_id))
    return int(current or 0) + 1


def next_technology_revision(db: Session, project_id: str) -> int:
    current = db.scalar(
        select(func.max(TechnologyRoute.revision)).where(TechnologyRoute.project_id == project_id)
    )
    return int(current or 0) + 1


def latest_technology(db: Session, project_id: str, *, require_approved: bool = False) -> dict:
    statement = select(TechnologyRoute).where(TechnologyRoute.project_id == project_id)
    if require_approved:
        statement = statement.where(TechnologyRoute.status == "approved")
    route = db.scalar(statement.order_by(TechnologyRoute.revision.desc()))
    if not route:
        if require_approved:
            raise ValueError("请先确认项目技术路线")
        return {"summary": "", "items": []}
    return dict(route.content or {})


def latest_content(db: Session, model: RevisionModel, project_id: str) -> dict[str, Any]:
    row = db.scalar(
        select(model).where(model.project_id == project_id).order_by(model.revision.desc())
    )
    if not row:
        raise ValueError("请先生成项目简报和实施计划")
    content = getattr(row, "content", None)
    if not isinstance(content, dict):
        raise ValueError("保存的项目内容无效")
    return content


async def generate_scope(
    db: Session,
    project: Project,
    parent: DesignScope | None = None,
    source_node: DesignNode | None = None,
    *,
    allow_unapproved_parent: bool = False,
) -> DesignScope:
    if (
        parent
        and not allow_unapproved_parent
        and parent.status
        not in {
            DesignStatus.approved,
            DesignStatus.implemented,
        }
    ):
        raise ValueError("请先确认父级设计，再生成下一层设计")
    brief = latest_content(db, ProjectBriefRevision, project.id)
    plan = latest_content(db, ProjectPlanRevision, project.id)
    client = OpenAICompatibleClient(active_provider(db))
    language = ui_language_name()
    if parent and source_node:
        capabilities = await select_capabilities(
            db,
            project.id,
            json.dumps(
                {
                    "operation": "design_component",
                    "component": node_snapshot(source_node),
                    "parent": graph_snapshot(parent),
                },
                ensure_ascii=False,
            ),
            client=client,
        )
        prompt = CHILD_ARCHITECTURE_PROMPT.format(
            brief=json.dumps(brief, ensure_ascii=False),
            component=json.dumps(node_snapshot(source_node), ensure_ascii=False),
            technology=json.dumps(
                latest_technology(db, project.id, require_approved=True),
                ensure_ascii=False,
            ),
            shared=json.dumps(capabilities, ensure_ascii=False),
            language=language,
        )
        name = source_node.label
        depth = parent.depth + 1
    else:
        capabilities = await select_capabilities(
            db,
            project.id,
            json.dumps(
                {
                    "operation": "design_root_architecture",
                    "brief": brief,
                    "plan": plan,
                },
                ensure_ascii=False,
            ),
            client=client,
        )
        prompt = ARCHITECTURE_PROMPT.format(
            brief=json.dumps(brief, ensure_ascii=False),
            plan=json.dumps(plan, ensure_ascii=False),
            shared=json.dumps(capabilities, ensure_ascii=False),
            language=language,
        )
        name = project.name
        depth = 0
    architecture = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=prompt,
        schema=ArchitecturePayload,
    )
    normalize_function_nodes(architecture.nodes)
    if source_node:
        inherit_contained_nodes(db, source_node, architecture)
    scope = DesignScope(
        project_id=project.id,
        parent_scope_id=parent.id if parent else None,
        source_node_id=source_node.id if source_node else None,
        name=name,
        depth=depth,
        status=DesignStatus.awaiting_approval,
    )
    db.add(scope)
    db.flush()
    is_root = parent is None
    position_generated_nodes(architecture.nodes, is_root=is_root)
    replace_graph(db, scope, architecture.nodes, [] if is_root else architecture.edges)
    save_revision(db, scope, "模型生成")
    if source_node:
        source_node.has_children = True
    db.commit()
    db.refresh(scope)
    return scope


def normalize_function_nodes(nodes: list[NodePayload]) -> None:
    for node in nodes:
        if node.kind == "function":
            node.has_children = False
            allowed = {"signature", "inputs", "outputs", "errors", "calls", "capability_refs"}
            node.details = {key: value for key, value in node.details.items() if key in allowed}
        elif node.kind == "variable":
            node.has_children = False
            allowed = {
                "name",
                "type",
                "default",
                "mutable",
                "visibility",
                "purpose",
                "capability_refs",
            }
            node.details = {key: value for key, value in node.details.items() if key in allowed}
        elif node.kind == "type":
            node.has_children = False
        elif node.kind == "interface":
            node.has_children = False
        elif node.kind in {"service", "component", "system"}:
            node.has_children = True


def node_snapshot(node: DesignNode) -> dict[str, Any]:
    return {
        "key": node.node_key,
        "kind": node.kind,
        "label": node.label,
        "description": node.description,
        "details": node.details,
        "parent_node_id": node.parent_node_id,
        "has_children": node.has_children,
    }


def node_payload_from_design_node(node: DesignNode) -> NodePayload:
    return NodePayload(
        key=node.node_key,
        kind=node.kind,
        label=node.label,
        description=node.description,
        details=dict(node.details or {}),
        parent_node_id=None,
        has_children=node.has_children,
    )


def contained_child_nodes(db: Session, container_node: DesignNode) -> list[DesignNode]:
    nodes = list(
        db.scalars(
            select(DesignNode).where(
                DesignNode.scope_id == container_node.scope_id,
                DesignNode.parent_node_id == container_node.node_key,
            )
        ).all()
    )
    nodes.sort(
        key=lambda node: (
            float((node.position or {}).get("y", 0)),
            float((node.position or {}).get("x", 0)),
            node.label,
        )
    )
    return nodes


def canonical_child_source(
    db: Session,
    parent_scope: DesignScope,
    source_node: DesignNode,
) -> tuple[DesignScope, DesignNode]:
    if not parent_scope.source_node_id and source_node.parent_node_id:
        container_node = db.scalar(
            select(DesignNode).where(
                DesignNode.scope_id == source_node.scope_id,
                DesignNode.node_key == source_node.parent_node_id,
            )
        )
        container_scope = (
            db.scalar(
                select(DesignScope).where(
                    DesignScope.parent_scope_id == parent_scope.id,
                    DesignScope.source_node_id == container_node.id,
                )
            )
            if container_node
            else None
        )
        if container_scope:
            return container_scope, source_node
    if not parent_scope.source_node_id:
        return parent_scope, source_node
    container_node = db.get(DesignNode, parent_scope.source_node_id)
    if not container_node:
        return parent_scope, source_node
    canonical_node = db.scalar(
        select(DesignNode).where(
            DesignNode.scope_id == container_node.scope_id,
            DesignNode.parent_node_id == container_node.node_key,
            DesignNode.node_key == source_node.node_key,
        )
    )
    if not canonical_node:
        return parent_scope, source_node
    canonical_scope = db.get(DesignScope, canonical_node.scope_id)
    if not canonical_scope:
        return parent_scope, source_node
    return canonical_scope, canonical_node


def inherit_contained_nodes(
    db: Session,
    container_node: DesignNode,
    architecture: ArchitecturePayload,
) -> None:
    contained_nodes = contained_child_nodes(db, container_node)
    if not contained_nodes:
        return
    inherited_nodes = [node_payload_from_design_node(node) for node in contained_nodes]
    inherited_keys = {node.key for node in inherited_nodes}
    architecture.nodes = inherited_nodes
    architecture.edges = [
        edge
        for edge in architecture.edges
        if edge.source in inherited_keys and edge.target in inherited_keys
    ]


def graph_snapshot(scope: DesignScope) -> dict[str, Any]:
    return {
        "name": scope.name,
        "nodes": [node_snapshot(node) | {"position": node.position} for node in scope.nodes],
        "edges": [
            {
                "source": edge.source_node_key,
                "target": edge.target_node_key,
                "label": edge.label,
                "kind": edge.kind,
            }
            for edge in scope.edges
        ],
    }


def save_revision(db: Session, scope: DesignScope, reason: str) -> None:
    project = db.get(Project, scope.project_id)
    db.add(
        DesignRevision(
            scope_id=scope.id,
            revision=scope.revision,
            reason=reason,
            snapshot=graph_snapshot(scope),
            change_set_id=project.current_change_set_id if project else None,
        )
    )


def replace_graph(
    db: Session,
    scope: DesignScope,
    nodes: list[NodePayload],
    edges: list[EdgePayload],
) -> None:
    existing_nodes = {node.node_key: node for node in scope.nodes}
    scope.edges.clear()
    next_nodes: list[DesignNode] = []
    for index, node in enumerate(nodes):
        position = node.position or {"x": 80 + (index % 3) * 300, "y": 80 + (index // 3) * 180}
        current = existing_nodes.pop(node.key, None)
        if current:
            current.kind = node.kind
            current.label = node.label
            current.description = node.description
            current.details = node.details
            current.position = position
            current.parent_node_id = node.parent_node_id
            current.has_children = node.has_children
        else:
            current = DesignNode(
                node_key=node.key,
                kind=node.kind,
                label=node.label,
                description=node.description,
                details=node.details,
                position=position,
                parent_node_id=node.parent_node_id,
                has_children=node.has_children,
            )
        next_nodes.append(current)
    for removed in existing_nodes.values():
        scope.nodes.remove(removed)
    for current in next_nodes:
        if current not in scope.nodes:
            scope.nodes.append(current)
    for edge in edges:
        scope.edges.append(
            DesignEdge(
                source_node_key=edge.source,
                target_node_key=edge.target,
                label=edge.label,
                kind=edge.kind,
            )
        )


def position_generated_nodes(nodes: list[NodePayload], *, is_root: bool) -> None:
    if not nodes:
        return
    if not is_root:
        for index, node in enumerate(nodes):
            node.position = {
                "x": 80 + (index % 3) * 360,
                "y": 100 + (index // 3) * 210,
            }
        return

    normalize_root_architecture(nodes)
    layers = [node for node in nodes if node.details.get("architecture_role") == "layer"]
    modules_by_layer: dict[str, list[NodePayload]] = {layer.key: [] for layer in layers}
    for node in nodes:
        if node.details.get("architecture_role") != "module":
            continue
        if node.parent_node_id in modules_by_layer:
            modules_by_layer[node.parent_node_id].append(node)

    current_y = 80
    for layer in layers:
        layer.position = {"x": 80, "y": current_y}
        modules = modules_by_layer[layer.key]
        for module_index, module in enumerate(modules_by_layer[layer.key]):
            module.position = {
                "x": 48 + (module_index % 3) * 258,
                "y": 122 + (module_index // 3) * 128,
            }
        rows = max(1, (len(modules) + 2) // 3)
        current_y += 122 + rows * 128 + 60


def architecture_layer_from_text(value: Any) -> str | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    aliases = {
        "client": "client",
        "frontend": "client",
        "front-end": "client",
        "ui": "client",
        "presentation": "client",
        "display": "client",
        "access": "client",
        "gateway": "gateway",
        "api": "gateway",
        "bff": "gateway",
        "edge": "gateway",
        "router": "gateway",
        "routing": "gateway",
        "backend": "backend",
        "server": "backend",
        "service": "backend",
        "application": "backend",
        "domain": "backend",
        "business": "backend",
        "core": "backend",
        "data": "data",
        "database": "data",
        "storage": "data",
        "persistence": "data",
        "repository": "data",
        "cache": "data",
        "external": "external",
        "integration": "external",
        "infrastructure": "external",
        "infra": "external",
        "platform": "external",
        "third-party": "external",
    }
    if text in aliases:
        return aliases[text]
    checks = [
        (
            "client",
            (
                "frontend",
                "front-end",
                "ui",
                "presentation",
                "display",
                "access",
                "展示",
                "表现",
                "表示",
                "前端",
                "界面",
                "用户",
                "访问",
                "页面",
            ),
        ),
        (
            "gateway",
            (
                "gateway",
                "api",
                "bff",
                "edge",
                "router",
                "routing",
                "网关",
                "接口",
                "路由",
                "入口",
                "http",
                "rpc",
                "认证",
                "安全",
            ),
        ),
        (
            "backend",
            (
                "backend",
                "server",
                "service",
                "application",
                "domain",
                "business",
                "core",
                "服务",
                "业务",
                "应用",
                "核心",
                "处理",
                "管理",
                "逻辑",
            ),
        ),
        (
            "data",
            (
                "data",
                "database",
                "storage",
                "persistence",
                "repository",
                "cache",
                "sql",
                "数据",
                "数据库",
                "存储",
                "持久",
                "缓存",
                "日志",
            ),
        ),
        (
            "external",
            (
                "external",
                "integration",
                "infrastructure",
                "infra",
                "platform",
                "third",
                "外部",
                "集成",
                "基础设施",
                "平台",
                "第三方",
            ),
        ),
    ]
    for layer, needles in checks:
        if any(needle in text for needle in needles):
            return layer
    return None


def architecture_layer_for_node(node: NodePayload) -> str:
    for value in (
        node.details.get("architecture_layer"),
        node.details.get("layer"),
    ):
        layer = architecture_layer_from_text(value)
        if layer:
            return layer
    if node.details.get("architecture_role") == "layer":
        for value in (node.key, node.label):
            layer = architecture_layer_from_text(value)
            if layer:
                return layer
    kind_layer = normalize_architecture_layer("", node.kind)
    if node.details.get("architecture_role") != "layer":
        return kind_layer
    for value in (node.key, node.label):
        layer = architecture_layer_from_text(value)
        if layer:
            return layer
    return normalize_architecture_layer("", node.kind)


def normalize_root_architecture(nodes: list[NodePayload]) -> None:
    by_key = {node.key: node for node in nodes}
    layers = [
        node
        for node in nodes
        if node.details.get("architecture_role") == "layer" and not node.parent_node_id
    ]
    if not layers:
        layers = [node for node in nodes if not node.parent_node_id]
    if not layers and nodes:
        layers = [nodes[0]]

    layer_keys = {node.key for node in layers}
    first_layer_key = layers[0].key if layers else None
    layer_by_architecture: dict[str, str] = {}
    for node in layers:
        node.parent_node_id = None
        node.details["architecture_role"] = "layer"
        node.details.setdefault("architecture_role_description", "架构分层容器")
        node.has_children = True
        layer_by_architecture.setdefault(architecture_layer_for_node(node), node.key)

    for node in nodes:
        if node.key in layer_keys:
            continue
        if node.parent_node_id not in by_key or node.parent_node_id not in layer_keys:
            node.parent_node_id = (
                layer_by_architecture.get(architecture_layer_for_node(node)) or first_layer_key
            )
        node.details["architecture_role"] = "module"
        node.details.setdefault("architecture_role_description", "层内组件或功能模块")


def normalize_architecture_layer(raw_layer: str, kind: str) -> str:
    aliases = {
        "frontend": "client",
        "front-end": "client",
        "ui": "client",
        "api": "gateway",
        "server": "backend",
        "service": "backend",
        "database": "data",
        "storage": "data",
        "integration": "external",
    }
    if raw_layer in {"client", "gateway", "backend", "data", "external"}:
        return raw_layer
    if raw_layer in aliases:
        return aliases[raw_layer]
    return {
        "system": "client",
        "interface": "gateway",
        "service": "backend",
        "component": "backend",
        "data": "data",
        "storage": "data",
        "external": "external",
    }.get(kind, "backend")


def root_scope_payload(scope: DesignScope) -> tuple[list[NodePayload], list[EdgePayload]]:
    nodes = [
        NodePayload(
            key=node.node_key,
            kind=node.kind,
            label=node.label,
            description=node.description,
            details=dict(node.details or {}),
            position=dict(node.position or {}),
            parent_node_id=node.parent_node_id,
            has_children=node.has_children,
        )
        for node in scope.nodes
    ]
    edges = [
        EdgePayload(
            source=edge.source_node_key,
            target=edge.target_node_key,
            label=edge.label,
            kind=edge.kind,
        )
        for edge in scope.edges
    ]
    return nodes, edges


def root_architecture_signature(
    nodes: list[NodePayload],
    edges: list[EdgePayload],
) -> tuple[tuple[Any, ...], ...]:
    node_signature = tuple(
        sorted(
            (
                node.key,
                node.details.get("architecture_role"),
                node.details.get("architecture_layer"),
                node.parent_node_id,
                node.has_children,
            )
            for node in nodes
        )
    )
    edge_signature = tuple(
        sorted((edge.source, edge.target, edge.label, edge.kind) for edge in edges)
    )
    return node_signature + edge_signature


def normalize_root_scope_graph(
    db: Session,
    scope: DesignScope,
    *,
    reason: str = "修复根架构层级",
) -> bool:
    if scope.depth != 0:
        raise ValueError("只有根设计层级可以修复架构层级")
    nodes, edges = root_scope_payload(scope)
    before = root_architecture_signature(nodes, edges)
    position_generated_nodes(nodes, is_root=True)
    edges = []
    after = root_architecture_signature(nodes, edges)
    if before == after:
        return False
    save_revision(db, scope, f"修复前：{reason}")
    scope.revision += 1
    scope.status = DesignStatus.awaiting_approval
    scope.implementation_status = (
        "changes_pending" if scope.implemented_revision is not None else "not_started"
    )
    replace_graph(db, scope, nodes, edges)
    mark_descendants_stale(db, scope.id)
    save_revision(db, scope, reason)
    db.commit()
    db.refresh(scope)
    return True


def repair_root_architecture_scopes(db: Session) -> int:
    repaired = 0
    roots = list(
        db.scalars(
            select(DesignScope).where(
                DesignScope.depth == 0,
                DesignScope.parent_scope_id.is_(None),
                DesignScope.status != DesignStatus.implementing,
            )
        ).all()
    )
    for scope in roots:
        if normalize_root_scope_graph(db, scope):
            repaired += 1
    return repaired


def update_scope(db: Session, scope: DesignScope, update: ScopeGraphUpdate) -> DesignScope:
    queue = deque([scope.id])
    while queue:
        parent_id = queue.popleft()
        children = list(
            db.scalars(select(DesignScope).where(DesignScope.parent_scope_id == parent_id)).all()
        )
        if any(child.status == DesignStatus.implementing for child in children):
            raise ValueError("存在正在实现的子级，完成或中断后才能修改父级设计")
        queue.extend(child.id for child in children)
    save_revision(db, scope, f"修改前：{update.reason}")
    scope.revision += 1
    scope.status = DesignStatus.awaiting_approval
    scope.implementation_status = (
        "changes_pending" if scope.implemented_revision is not None else "not_started"
    )
    scope.viewport = update.viewport
    nodes = update.nodes
    edges = update.edges
    if scope.depth == 0:
        position_generated_nodes(nodes, is_root=True)
        edges = []
    replace_graph(db, scope, nodes, edges)
    mark_descendants_stale(db, scope.id)
    save_revision(db, scope, update.reason)
    db.commit()
    db.refresh(scope)
    return scope


def mark_descendants_stale(db: Session, scope_id: str) -> list[str]:
    changed: list[str] = []
    queue = deque([scope_id])
    while queue:
        parent_id = queue.popleft()
        children = db.scalars(
            select(DesignScope).where(DesignScope.parent_scope_id == parent_id)
        ).all()
        for child in children:
            if child.status != DesignStatus.stale:
                child.status = DesignStatus.stale
                changed.append(child.id)
            if child.implemented_revision is not None:
                child.implementation_status = "changes_pending"
            queue.append(child.id)
    return changed


def approve_scope(db: Session, scope: DesignScope, note: str = "") -> DesignScope:
    if scope.status not in {
        DesignStatus.awaiting_approval,
        DesignStatus.draft,
        DesignStatus.failed,
        DesignStatus.stale,
    }:
        raise ValueError(f"当前状态无法确认设计：{scope.status.value}")
    stale_child = db.scalar(
        select(DesignScope).where(
            DesignScope.parent_scope_id == scope.id,
            DesignScope.status == DesignStatus.stale,
        )
    )
    if stale_child:
        raise ValueError("请先检查并确认已过期的子级设计")
    referenced_keys = {
        str(key)
        for node in db.scalars(select(DesignNode).where(DesignNode.scope_id == scope.id)).all()
        for key in (node.details or {}).get("capability_refs", [])
    }
    if referenced_keys:
        available_keys = set(
            db.scalars(
                select(SharedCapability.stable_key).where(
                    SharedCapability.project_id == scope.project_id,
                    SharedCapability.stable_key.in_(referenced_keys),
                )
            ).all()
        )
        missing = sorted(referenced_keys - available_keys)
        if missing:
            raise ValueError("设计引用了不存在的共享能力：" + "、".join(missing))
    scope.status = DesignStatus.approved
    db.add(Approval(scope_id=scope.id, revision=scope.revision, note=note))
    sync_shared_resources_from_scope(db, scope)
    db.commit()
    db.refresh(scope)
    return scope


def approve_descendant_scopes(
    db: Session,
    root_scope_id: str,
    note: str = "父级设计确认后自动递归确认",
) -> int:
    descendants: list[DesignScope] = []
    queue = deque([root_scope_id])
    while queue:
        parent_id = queue.popleft()
        children = list(
            db.scalars(select(DesignScope).where(DesignScope.parent_scope_id == parent_id)).all()
        )
        descendants.extend(children)
        queue.extend(child.id for child in children)

    approved_count = 0
    for scope in sorted(descendants, key=lambda item: item.depth, reverse=True):
        if scope.status in {DesignStatus.approved, DesignStatus.implemented}:
            continue
        if scope.status not in {
            DesignStatus.awaiting_approval,
            DesignStatus.draft,
            DesignStatus.failed,
            DesignStatus.stale,
        }:
            continue
        scope.status = DesignStatus.approved
        db.add(Approval(scope_id=scope.id, revision=scope.revision, note=note))
        sync_shared_resources_from_scope(db, scope)
        approved_count += 1
    db.commit()
    return approved_count


def sync_shared_resources_from_scope(db: Session, scope: DesignScope) -> None:
    capabilities = list(
        db.scalars(
            select(SharedCapability).where(SharedCapability.project_id == scope.project_id)
        ).all()
    )
    category_by_kind = {
        "function": "function",
        "interface": "interface",
        "type": "type",
        "data": "type",
        "variable": "variable",
    }
    for node in scope.nodes:
        details = dict(node.details or {})
        if not is_shareable_capability_node(node.kind, details):
            continue
        category = category_by_kind.get(node.kind) or "other"
        signature = str(details.get("signature") or details.get("endpoint") or "")
        instructions = {
            "signature": signature,
            "contract_role": "design_constraint",
            "usage_semantics": (
                "该共享能力来自已确认设计，是调用者和实现者都必须遵守的接口、类型、"
                "函数或变量契约；即使尚未实现，也可以在实现计划中引用作为约束。"
            ),
            "implementation_requirement": (
                "implementation_status 表示代码落地进度，不影响契约可见性；"
                "planned 状态仍应作为设计规范使用。"
            ),
            "interface_contract": {
                "kind": node.kind,
                "signature": signature,
                "inputs": details.get("inputs"),
                "outputs": details.get("outputs"),
                "errors": details.get("errors"),
                "endpoint": details.get("endpoint"),
                "type": details.get("type"),
                "default": details.get("default"),
                "mutable": details.get("mutable"),
                "visibility": details.get("visibility"),
                "calls": details.get("calls"),
            },
            "extras": details,
        }
        stable_key = capability_stable_key(category, node.label, instructions)
        item = find_capability(
            capabilities,
            category,
            node.label,
            instructions,
            provider=scope.name,
            summary=node.description,
        )
        if not item:
            item = SharedCapability(
                project_id=scope.project_id,
                stable_key=stable_key,
                category=category,
                name=node.label,
                source="design",
                status="ready",
                instructions=instructions,
            )
            db.add(item)
            capabilities.append(item)
        item.name = node.label
        item.summary = node.description
        existing_instructions = dict(item.instructions or {})
        extras = dict(existing_instructions.get("extras") or {})
        existing_providers = set(extras.get("providers", []))
        if item.provider:
            existing_providers.add(item.provider)
        existing_providers.add(scope.name)
        item.provider = item.provider or scope.name
        if item.implementation_status != "implemented":
            item.implementation_status = "planned"
        item.instructions = instructions | {
            "extras": details | {"providers": sorted(existing_providers)}
        }
    prune_non_shareable_capabilities(db, scope.project_id)
    consolidate_project_capabilities(db, scope.project_id)


def can_implement(db: Session, scope: DesignScope) -> tuple[bool, str]:
    if scope.status not in {DesignStatus.approved, DesignStatus.implemented}:
        return False, "所选设计层级尚未确认"
    queue = deque([scope.id])
    while queue:
        parent_id = queue.popleft()
        children = db.scalars(
            select(DesignScope).where(DesignScope.parent_scope_id == parent_id)
        ).all()
        for child in children:
            if child.status not in {DesignStatus.approved, DesignStatus.implemented}:
                return False, f"子级设计“{child.name}”尚未确认"
            queue.append(child.id)
    return True, ""


async def redesign_scope(
    db: Session,
    project: Project,
    scope: DesignScope,
    instruction: str,
    apply: bool,
) -> ArchitecturePayload:
    client = OpenAICompatibleClient(active_provider(db))
    language = ui_language_name()
    capabilities = await select_capabilities(
        db,
        project.id,
        json.dumps(
            {
                "operation": "redesign",
                "scope": graph_snapshot(scope),
                "instruction": instruction,
            },
            ensure_ascii=False,
        ),
        client=client,
    )
    architecture = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language=language),
        prompt=REDESIGN_PROMPT.format(
            architecture=json.dumps(graph_snapshot(scope), ensure_ascii=False),
            instruction=(
                f"{instruction}\n"
                f"仅可按以下已选择共享能力的使用说明进行复用："
                f"{json.dumps(capabilities, ensure_ascii=False)}"
            ),
            language=language,
        ),
        schema=ArchitecturePayload,
    )
    position_generated_nodes(architecture.nodes, is_root=scope.depth == 0)
    if scope.depth == 0:
        architecture.edges = []
    if apply:
        update_scope(
            db,
            scope,
            ScopeGraphUpdate(
                nodes=architecture.nodes,
                edges=architecture.edges,
                viewport=scope.viewport,
                reason=f"AI 重设计：{instruction}",
            ),
        )
    return architecture


def breadcrumbs(db: Session, scope: DesignScope) -> list[DesignScope]:
    result = [scope]
    parent_id = scope.parent_scope_id
    while parent_id:
        parent = db.get(DesignScope, parent_id)
        if not parent:
            break
        result.append(parent)
        parent_id = parent.parent_scope_id
    return list(reversed(result))
