import asyncio
from collections import deque

from sqlalchemy import select

from app.db import SessionLocal
from app.events import event_bus
from app.models import (
    DesignExpansionRun,
    DesignNode,
    DesignScope,
    Job,
    JobStatus,
    Project,
)
from app.schemas import DesignExpansionRead, JobRead
from app.services.design import approve_descendant_scopes, generate_scope
from app.services.initialization import create_initialization, launch_initialization

running_expansions: dict[str, asyncio.Task] = {}


def expansion_nodes_for_scope(nodes: list[DesignNode], parent: DesignScope) -> list[DesignNode]:
    if parent.depth != 0:
        return nodes
    layers = [
        node
        for node in nodes
        if (node.details or {}).get("architecture_role") == "layer" and not node.parent_node_id
    ]
    return layers or nodes


def launch_expansion(run_id: str) -> None:
    task = running_expansions.get(run_id)
    if task and not task.done():
        return
    task = asyncio.create_task(execute_expansion(run_id))
    running_expansions[run_id] = task
    task.add_done_callback(lambda _: running_expansions.pop(run_id, None))


async def publish(run: DesignExpansionRun, job: Job) -> None:
    await event_bus.publish(
        {
            "type": "design.expansion.updated",
            "expansion": DesignExpansionRead.model_validate(run).model_dump(mode="json"),
        }
    )
    await event_bus.publish(
        {
            "type": "job.updated",
            "job": JobRead.model_validate(job).model_dump(mode="json"),
        }
    )


async def execute_expansion(run_id: str) -> None:
    with SessionLocal() as db:
        run = db.get(DesignExpansionRun, run_id)
        if not run:
            return
        project = db.get(Project, run.project_id)
        root = db.get(DesignScope, run.root_scope_id)
        job = db.get(Job, run.job_id) if run.job_id else None
        if not project or not root or not job:
            return
        run.status = JobStatus.running
        job.status = JobStatus.running
        job.message = "正在递归设计子组件"
        job.progress = 1
        db.commit()
        await publish(run, job)

        queue: deque[DesignScope] = deque([root])
        visited_nodes = 0
        failures: list[dict[str, str]] = []
        try:
            while queue:
                parent = queue.popleft()
                nodes = list(
                    db.scalars(
                        select(DesignNode).where(
                            DesignNode.scope_id == parent.id,
                            DesignNode.has_children.is_(True),
                            DesignNode.kind != "function",
                        )
                    ).all()
                )
                for node in expansion_nodes_for_scope(nodes, parent):
                    visited_nodes += 1
                    run.processed_nodes = visited_nodes
                    if visited_nodes > run.node_limit:
                        raise ValueError(f"递归设计超过节点上限 {run.node_limit}")
                    if parent.depth >= run.max_depth:
                        failures.append(
                            {
                                "scope_id": parent.id,
                                "node_key": node.node_key,
                                "label": node.label,
                                "error": (f"超过最大递归深度 {run.max_depth}，请提高深度后重试"),
                            }
                        )
                        continue
                    existing = db.scalar(
                        select(DesignScope).where(
                            DesignScope.parent_scope_id == parent.id,
                            DesignScope.source_node_id == node.id,
                        )
                    )
                    try:
                        child = existing or await generate_scope(
                            db,
                            project,
                            parent,
                            node,
                            allow_unapproved_parent=True,
                        )
                        if not existing:
                            run.generated_scopes += 1
                        queue.append(child)
                    except Exception as exc:
                        failures.append(
                            {
                                "scope_id": parent.id,
                                "node_key": node.node_key,
                                "label": node.label,
                                "error": str(exc),
                            }
                        )
                    run.failed_branches = failures
                    job.progress = min(95, 5 + visited_nodes)
                    job.message = f"正在细化：{node.label}"
                    db.commit()
                    await publish(run, job)
            run.failed_branches = failures
            approved_count = 0
            if run.auto_approve_descendants:
                approved_count = approve_descendant_scopes(db, run.root_scope_id)
            run.status = JobStatus.failed if failures else JobStatus.completed
            job.status = run.status
            job.progress = 100
            job.message = (
                (
                    f"递归设计完成，累计生成 {run.generated_scopes} 个层级"
                    + (
                        f"，自动确认 {approved_count} 个子级"
                        if run.auto_approve_descendants
                        else ""
                    )
                )
                if not failures
                else (
                    f"递归设计完成，但有 {len(failures)} 个分支需要重试；"
                    f"当前最大深度 {run.max_depth}"
                    + (
                        f"，已自动确认 {approved_count} 个已完成子级"
                        if run.auto_approve_descendants
                        else ""
                    )
                )
            )
            job.error = failures[0]["error"] if failures else None
            job.result = {
                "expansion_id": run.id,
                "generated_scopes": run.generated_scopes,
                "failed_branches": failures,
                "auto_approved_scopes": approved_count,
            }
            db.commit()
            await publish(run, job)
            if not failures and root.parent_scope_id is None and project.kind == "new":
                initialization = create_initialization(db, project, root)
                launch_initialization(initialization.id)
        except Exception as exc:
            run.status = JobStatus.failed
            job.status = JobStatus.failed
            job.error = str(exc)
            job.message = "递归设计失败"
            db.commit()
            await publish(run, job)
