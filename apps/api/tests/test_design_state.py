from app.models import DesignNode, DesignScope, DesignStatus, Project, SharedCapability
from app.routers.projects import scope_display_metadata, unique_display_scopes
from app.schemas import ArchitecturePayload, EdgePayload, NodePayload, ScopeGraphUpdate
from app.services.design import (
    approve_descendant_scopes,
    approve_scope,
    can_implement,
    canonical_child_source,
    inherit_contained_nodes,
    position_generated_nodes,
    replace_graph,
    sync_shared_resources_from_scope,
    update_scope,
)


def project(db) -> Project:
    value = Project(
        name="Demo",
        slug="demo",
        goal="Ship a demo",
        description="",
        path="/tmp/demo",
    )
    db.add(value)
    db.flush()
    return value


def test_parent_edit_marks_all_descendants_stale(db):
    item = project(db)
    root = DesignScope(
        project_id=item.id,
        name="root",
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    child = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        name="child",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(child)
    db.flush()
    grandchild = DesignScope(
        project_id=item.id,
        parent_scope_id=child.id,
        name="grandchild",
        depth=2,
        status=DesignStatus.approved,
    )
    root.nodes.append(
        DesignNode(
            node_key="api",
            kind="service",
            label="API",
            description="",
            details={},
            position={"x": 0, "y": 0},
        )
    )
    db.add(grandchild)
    db.commit()

    update_scope(
        db,
        root,
        ScopeGraphUpdate(
            nodes=[
                NodePayload(
                    key="api",
                    kind="service",
                    label="API v2",
                    position={"x": 10, "y": 20},
                )
            ],
            edges=[],
            reason="rename",
        ),
    )

    assert child.status == DesignStatus.stale
    assert grandchild.status == DesignStatus.stale
    assert root.status == DesignStatus.awaiting_approval
    assert root.revision == 2


def test_implementation_requires_recursive_approval(db):
    item = project(db)
    root = DesignScope(
        project_id=item.id,
        name="root",
        status=DesignStatus.approved,
    )
    db.add(root)
    db.flush()
    child = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        name="child",
        depth=1,
        status=DesignStatus.stale,
    )
    db.add(child)
    db.commit()

    allowed, reason = can_implement(db, root)
    assert not allowed
    assert "child" in reason

    approve_scope(db, child)
    allowed, reason = can_implement(db, root)
    assert allowed
    assert reason == ""


def test_non_root_confirmation_can_approve_all_descendants(db):
    item = project(db)
    branch = DesignScope(
        project_id=item.id,
        name="service",
        depth=1,
        status=DesignStatus.approved,
    )
    db.add(branch)
    db.flush()
    child = DesignScope(
        project_id=item.id,
        parent_scope_id=branch.id,
        name="component",
        depth=2,
        status=DesignStatus.awaiting_approval,
    )
    db.add(child)
    db.flush()
    grandchild = DesignScope(
        project_id=item.id,
        parent_scope_id=child.id,
        name="function group",
        depth=3,
        status=DesignStatus.stale,
    )
    db.add(grandchild)
    db.commit()

    approved = approve_descendant_scopes(db, branch.id)

    assert approved == 2
    assert child.status == DesignStatus.approved
    assert grandchild.status == DesignStatus.approved


def test_shared_catalog_merges_same_design_resource_across_scopes(db):
    item = project(db)
    root = DesignScope(project_id=item.id, name="项目", depth=0)
    child = DesignScope(project_id=item.id, name="客户端层", depth=1)
    db.add_all([root, child])
    db.flush()
    for scope in (root, child):
        scope.nodes.append(
            DesignNode(
                node_key="mobile_app",
                kind="interface",
                label="移动应用",
                description="面向 iOS 和 Android 的客户端。",
                details={},
                position={"x": 0, "y": 0},
            )
        )
    db.commit()

    sync_shared_resources_from_scope(db, root)
    sync_shared_resources_from_scope(db, child)
    db.commit()

    resources = db.query(SharedCapability).all()
    assert len(resources) == 1
    assert resources[0].name == "移动应用"
    assert set(resources[0].instructions["extras"]["providers"]) == {"项目", "客户端层"}


def test_graph_updates_preserve_node_identity(db):
    item = project(db)
    scope = DesignScope(project_id=item.id, name="root")
    node = DesignNode(
        node_key="api",
        kind="service",
        label="API",
        description="",
        details={},
        position={"x": 0, "y": 0},
    )
    scope.nodes.append(node)
    db.add(scope)
    db.commit()
    original_id = node.id

    replace_graph(
        db,
        scope,
        [
            NodePayload(
                key="api",
                kind="service",
                label="Public API",
                position={"x": 20, "y": 30},
                has_children=True,
            )
        ],
        [],
    )
    db.commit()

    assert scope.nodes[0].id == original_id
    assert scope.nodes[0].label == "Public API"
    assert scope.nodes[0].has_children is True


def test_top_level_nodes_are_positioned_as_layered_containers():
    nodes = [
        NodePayload(
            key="access_layer",
            kind="system",
            label="访问层",
            details={"architecture_role": "layer"},
        ),
        NodePayload(
            key="service_layer",
            kind="system",
            label="服务层",
            details={"architecture_role": "layer"},
        ),
        NodePayload(
            key="web_app",
            kind="component",
            label="前端应用",
            parent_node_id="access_layer",
            details={"architecture_role": "module"},
        ),
        NodePayload(
            key="admin_app",
            kind="component",
            label="管理端",
            parent_node_id="access_layer",
            details={"architecture_role": "module"},
        ),
        NodePayload(
            key="chat_service",
            kind="service",
            label="后端服务",
            parent_node_id="service_layer",
            details={"architecture_role": "module"},
        ),
    ]

    position_generated_nodes(nodes, is_root=True)

    assert nodes[0].position == {"x": 80, "y": 80}
    assert nodes[1].position["x"] == 80
    assert nodes[1].position["y"] > nodes[0].position["y"]
    assert nodes[2].position == {"x": 48, "y": 122}
    assert nodes[3].position == {"x": 306, "y": 122}
    assert nodes[4].position == {"x": 48, "y": 122}


def test_top_level_graph_can_be_saved_without_edges(db):
    item = project(db)
    scope = DesignScope(project_id=item.id, name="root")
    db.add(scope)
    db.commit()

    update_scope(
        db,
        scope,
        ScopeGraphUpdate(
            nodes=[
                NodePayload(
                    key="access_layer",
                    kind="system",
                    label="访问层",
                    details={"architecture_role": "layer"},
                    position={"x": 80, "y": 80},
                )
            ],
            edges=[],
            reason="分层调整",
        ),
    )

    assert scope.edges == []
    assert scope.nodes[0].details["architecture_role"] == "layer"


def test_scope_display_tree_uses_source_node_containment(db):
    item = project(db)
    root = DesignScope(project_id=item.id, name="记账助手")
    db.add(root)
    db.flush()
    presentation_node = DesignNode(
        scope_id=root.id,
        node_key="presentation",
        kind="system",
        label="表示层",
        description="",
        details={"architecture_role": "layer"},
        position={"x": 80, "y": 80},
        has_children=True,
    )
    home_node = DesignNode(
        scope_id=root.id,
        node_key="home",
        kind="component",
        label="首页模块",
        description="",
        details={"architecture_role": "module"},
        position={"x": 48, "y": 122},
        parent_node_id="presentation",
        has_children=True,
    )
    accounting_node = DesignNode(
        scope_id=root.id,
        node_key="accounting",
        kind="component",
        label="记账页面模块",
        description="",
        details={"architecture_role": "module"},
        position={"x": 306, "y": 122},
        parent_node_id="presentation",
        has_children=True,
    )
    root.nodes.extend([presentation_node, home_node, accounting_node])
    db.flush()
    presentation = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=presentation_node.id,
        name="表示层",
        depth=1,
    )
    home = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=home_node.id,
        name="首页模块",
        depth=1,
    )
    accounting = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=accounting_node.id,
        name="记账页面模块",
        depth=1,
    )
    db.add_all([presentation, home, accounting])
    db.flush()
    records_node = DesignNode(
        scope_id=home.id,
        node_key="records",
        kind="component",
        label="收支列表",
        description="",
        details={},
        position={"x": 0, "y": 0},
        has_children=True,
    )
    home.nodes.append(records_node)
    db.flush()
    records = DesignScope(
        project_id=item.id,
        parent_scope_id=home.id,
        source_node_id=records_node.id,
        name="收支列表",
        depth=2,
    )
    db.add(records)
    db.commit()

    display_parents, display_depths, ordered = scope_display_metadata(
        [root, presentation, home, accounting, records]
    )

    assert display_parents[presentation.id] == root.id
    assert display_parents[home.id] == presentation.id
    assert display_parents[accounting.id] == presentation.id
    assert display_parents[records.id] == home.id
    assert display_depths[records.id] == 3
    assert [scope.name for scope in ordered] == [
        "记账助手",
        "表示层",
        "首页模块",
        "收支列表",
        "记账页面模块",
    ]


def test_duplicate_source_scopes_are_hidden_from_display(db):
    item = project(db)
    root = DesignScope(project_id=item.id, name="root")
    db.add(root)
    db.flush()
    node = DesignNode(
        scope_id=root.id,
        node_key="file_service",
        kind="service",
        label="文件系统服务",
        description="",
        details={},
        position={"x": 0, "y": 0},
        has_children=True,
    )
    root.nodes.append(node)
    db.flush()
    first = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=node.id,
        name="文件系统服务",
    )
    second = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=node.id,
        name="文件系统服务",
    )
    db.add_all([first, second])
    db.commit()

    scopes = unique_display_scopes([root, first, second])

    assert scopes == [root, first]


def test_equivalent_reparented_scope_preferred_over_nested_duplicate(db):
    item = project(db)
    root = DesignScope(project_id=item.id, name="待办事项记录")
    db.add(root)
    db.flush()
    layer = DesignNode(
        scope_id=root.id,
        node_key="ui_layer",
        kind="system",
        label="用户界面层",
        description="",
        details={"architecture_role": "layer"},
        position={"x": 80, "y": 80},
        has_children=True,
    )
    root_todo = DesignNode(
        scope_id=root.id,
        node_key="todo_list",
        kind="component",
        label="待办事项列表",
        description="",
        details={"architecture_role": "module"},
        position={"x": 306, "y": 122},
        parent_node_id="ui_layer",
        has_children=True,
    )
    root.nodes.extend([layer, root_todo])
    db.flush()
    ui_scope = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=layer.id,
        name="用户界面层",
        depth=1,
    )
    canonical_todo_scope = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=root_todo.id,
        name="待办事项列表",
        depth=1,
    )
    db.add_all([ui_scope, canonical_todo_scope])
    db.flush()
    nested_todo = DesignNode(
        scope_id=ui_scope.id,
        node_key="todo_list",
        kind="component",
        label="待办事项列表",
        description="",
        details={"architecture_role": "module"},
        position={"x": 80, "y": 100},
        has_children=True,
    )
    ui_scope.nodes.append(nested_todo)
    db.flush()
    nested_duplicate = DesignScope(
        project_id=item.id,
        parent_scope_id=ui_scope.id,
        source_node_id=nested_todo.id,
        name="待办事项列表",
        depth=2,
    )
    db.add(nested_duplicate)
    db.commit()

    scopes = unique_display_scopes([root, ui_scope, canonical_todo_scope, nested_duplicate])

    assert canonical_todo_scope in scopes
    assert nested_duplicate not in scopes


def test_child_layer_design_inherits_container_children(db):
    item = project(db)
    root = DesignScope(project_id=item.id, name="待办事项记录")
    db.add(root)
    db.flush()
    layer = DesignNode(
        scope_id=root.id,
        node_key="ui_layer",
        kind="system",
        label="用户界面层",
        description="",
        details={"architecture_role": "layer"},
        position={"x": 80, "y": 80},
        has_children=True,
    )
    main_frame = DesignNode(
        scope_id=root.id,
        node_key="main_window_frame",
        kind="component",
        label="主窗口框架",
        description="承载菜单栏、工具栏、状态栏与内容区域。",
        details={"architecture_role": "module"},
        position={"x": 48, "y": 122},
        parent_node_id="ui_layer",
        has_children=True,
    )
    todo_list = DesignNode(
        scope_id=root.id,
        node_key="todo_list",
        kind="component",
        label="待办事项列表",
        description="显示全部待办事项。",
        details={"architecture_role": "module"},
        position={"x": 306, "y": 122},
        parent_node_id="ui_layer",
        has_children=True,
    )
    root.nodes.extend([layer, main_frame, todo_list])
    db.commit()
    architecture = ArchitecturePayload(
        name="用户界面层",
        summary="模型生成的内部结构",
        nodes=[
            NodePayload(key="main_window", kind="component", label="主窗口"),
            NodePayload(key="todo_list", kind="component", label="待办事项列表"),
        ],
        edges=[
            EdgePayload(source="main_window", target="todo_list", label="显示"),
            EdgePayload(source="main_window_frame", target="todo_list", label="包含"),
        ],
    )

    inherit_contained_nodes(db, layer, architecture)

    assert [node.key for node in architecture.nodes] == ["main_window_frame", "todo_list"]
    assert [node.label for node in architecture.nodes] == ["主窗口框架", "待办事项列表"]
    assert all(node.parent_node_id is None for node in architecture.nodes)
    assert [(edge.source, edge.target) for edge in architecture.edges] == [
        ("main_window_frame", "todo_list")
    ]


def test_nested_layer_module_uses_top_level_module_as_canonical_source(db):
    item = project(db)
    root = DesignScope(project_id=item.id, name="待办事项记录")
    db.add(root)
    db.flush()
    layer = DesignNode(
        scope_id=root.id,
        node_key="ui_layer",
        kind="system",
        label="用户界面层",
        description="",
        details={"architecture_role": "layer"},
        position={"x": 80, "y": 80},
        has_children=True,
    )
    root_todo = DesignNode(
        scope_id=root.id,
        node_key="todo_list",
        kind="component",
        label="待办事项列表",
        description="",
        details={"architecture_role": "module"},
        position={"x": 306, "y": 122},
        parent_node_id="ui_layer",
        has_children=True,
    )
    root.nodes.extend([layer, root_todo])
    db.flush()
    ui_scope = DesignScope(
        project_id=item.id,
        parent_scope_id=root.id,
        source_node_id=layer.id,
        name="用户界面层",
        depth=1,
    )
    db.add(ui_scope)
    db.flush()
    nested_todo = DesignNode(
        scope_id=ui_scope.id,
        node_key="todo_list",
        kind="component",
        label="待办事项列表",
        description="",
        details={"architecture_role": "module"},
        position={"x": 80, "y": 100},
        has_children=True,
    )
    ui_scope.nodes.append(nested_todo)
    db.commit()

    canonical_scope, canonical_node = canonical_child_source(db, ui_scope, nested_todo)

    assert canonical_scope.id == root.id
    assert canonical_node.id == root_todo.id
