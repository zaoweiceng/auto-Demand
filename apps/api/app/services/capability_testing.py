"""Capability testing service — execute external capability tests (HTTP, gRPC, custom)."""

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import CapabilityTest, CapabilityTestRun, SharedCapability
from app.services.capabilities import is_external_category


async def _execute_http_test(
    test: CapabilityTest,
    capability: SharedCapability,
    timeout_seconds: int,
) -> tuple[bool, str, str]:
    instructions = capability.instructions or {}
    url = instructions.get("call_instructions", "").strip()
    if not url:
        return False, "", "HTTP 测试：未提供 call_instructions（目标 URL）"
    method = instructions.get("extras", {}).get("http_method", "GET").upper()
    headers = dict(instructions.get("extras", {}).get("http_headers", {}))
    body = instructions.get("extras", {}).get("http_body")
    expected_status = instructions.get("extras", {}).get("expected_status", 200)

    try:
        async with httpx.AsyncClient(timeout=timeout_seconds) as client:
            if method == "POST":
                resp = await client.post(url, headers=headers, json=body)
            elif method == "PUT":
                resp = await client.put(url, headers=headers, json=body)
            elif method == "DELETE":
                resp = await client.delete(url, headers=headers)
            else:
                resp = await client.get(url, headers=headers)
            passed = resp.status_code == expected_status
            output = f"HTTP {resp.status_code}\n{resp.text[:2000]}"
            error = "" if passed else f"期望状态码 {expected_status}，实际 {resp.status_code}"
            return passed, output, error
    except Exception as exc:
        return False, "", f"HTTP 请求失败：{exc}"


async def _execute_grpc_test(
    test: CapabilityTest,
    capability: SharedCapability,
    timeout_seconds: int,
) -> tuple[bool, str, str]:
    instructions = capability.instructions or {}
    extras = instructions.get("extras", {})
    address = instructions.get("call_instructions", "").strip()
    service = extras.get("grpc_service", "")
    method = extras.get("grpc_method", "")

    if not address or not service or not method:
        return False, "", "gRPC 测试：缺少 call_instructions（地址）、grpc_service 或 grpc_method"

    args = [
        "grpcurl",
        "-max-time",
        str(timeout_seconds),
        "-plaintext",
        address,
        f"{service}/{method}",
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_seconds
        )
        passed = proc.returncode == 0
        output = stdout.decode(errors="replace")[:2000]
        error = stderr.decode(errors="replace")[:2000] if not passed else ""
        return passed, output, error
    except asyncio.TimeoutError:
        return False, "", f"gRPC 调用超时（{timeout_seconds}s）"
    except FileNotFoundError:
        return False, "", "grpcurl 未安装或不在 PATH 中"
    except Exception as exc:
        return False, "", f"gRPC 调用失败：{exc}"


async def _execute_custom_test(
    test: CapabilityTest,
    capability: SharedCapability,
    timeout_seconds: int,
) -> tuple[bool, str, str]:
    content = test.test_content.strip()
    if not content:
        return False, "", "自定义测试：test_content 为空"

    try:
        proc = await asyncio.create_subprocess_shell(
            content,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout_seconds
        )
        passed = proc.returncode == 0
        output = stdout.decode(errors="replace")[:2000]
        error = stderr.decode(errors="replace")[:2000] if not passed else ""
        return passed, output, error
    except asyncio.TimeoutError:
        return False, "", f"自定义测试超时（{timeout_seconds}s）"
    except Exception as exc:
        return False, "", f"自定义测试失败：{exc}"


async def execute_capability_test(
    db: Session,
    test_id: str,
    *,
    timeout_seconds: int = 30,
) -> CapabilityTestRun:
    test = db.get(CapabilityTest, test_id)
    if not test:
        raise ValueError("测试配置不存在")
    capability = db.get(SharedCapability, test.capability_id)
    if not capability:
        raise ValueError("关联的共享能力不存在")

    run = CapabilityTestRun(
        test_id=test.id,
        capability_id=capability.id,
        status="running",
    )
    db.add(run)
    db.flush()

    started = time.monotonic()
    passed = False
    output = ""
    error = ""

    try:
        if test.test_type == "http":
            passed, output, error = await _execute_http_test(test, capability, timeout_seconds)
        elif test.test_type == "grpc":
            passed, output, error = await _execute_grpc_test(test, capability, timeout_seconds)
        else:
            passed, output, error = await _execute_custom_test(test, capability, timeout_seconds)
    except Exception as exc:
        passed = False
        error = str(exc)

    elapsed = int((time.monotonic() - started) * 1000)
    run.status = "passed" if passed else "failed"
    run.output = output or None
    run.error = error or None
    run.duration_ms = elapsed
    db.flush()

    update_availability_from_test_run(db, run)
    return run


def update_availability_from_test_run(
    db: Session,
    run: CapabilityTestRun,
) -> None:
    capability = db.get(SharedCapability, run.capability_id)
    if not capability:
        return
    if not is_external_category(capability.category):
        return
    capability.availability_status = "available" if run.status == "passed" else "unavailable"
    db.flush()


async def run_capability_tests(
    db: Session,
    capability_id: str,
    *,
    timeout_seconds: int = 30,
) -> list[CapabilityTestRun]:
    tests = list(
        db.scalars(
            select(CapabilityTest).where(
                CapabilityTest.capability_id == capability_id,
            )
        ).all()
    )
    results: list[CapabilityTestRun] = []
    for test in tests:
        run = await execute_capability_test(db, test.id, timeout_seconds=timeout_seconds)
        results.append(run)
    return results


async def run_all_external_tests(
    db: Session,
    project_id: str,
    *,
    timeout_seconds: int = 30,
) -> list[CapabilityTestRun]:
    capabilities = list(
        db.scalars(
            select(SharedCapability).where(
                SharedCapability.project_id == project_id,
            )
        ).all()
    )
    external_ids = [
        cap.id for cap in capabilities if is_external_category(cap.category)
    ]
    results: list[CapabilityTestRun] = []
    for cap_id in external_ids:
        runs = await run_capability_tests(db, cap_id, timeout_seconds=timeout_seconds)
        results.extend(runs)
    return results
