from app.models import DesignNode, DesignScope, DesignStatus, Project
from app.schemas import NodePayload, ScopeGraphUpdate
from app.services.design import (
    approve_scope,
    can_implement,
    position_generated_nodes,
    replace_graph,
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


def test_top_level_nodes_are_positioned_by_architecture_layer():
    nodes = [
        NodePayload(
            key="web",
            kind="component",
            label="前端应用",
            details={"architecture_layer": "client"},
        ),
        NodePayload(
            key="api",
            kind="interface",
            label="API 网关",
            details={"architecture_layer": "gateway"},
        ),
        NodePayload(
            key="service",
            kind="service",
            label="后端服务",
            details={"architecture_layer": "backend"},
        ),
        NodePayload(
            key="db",
            kind="storage",
            label="业务数据库",
            details={"architecture_layer": "data"},
        ),
    ]

    position_generated_nodes(nodes, is_root=True)

    x_positions = [node.position["x"] for node in nodes]
    assert x_positions == sorted(x_positions)
    assert all(
        right - left >= 350
        for left, right in zip(x_positions, x_positions[1:], strict=False)
    )
