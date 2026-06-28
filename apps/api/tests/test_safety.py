from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas import CapabilityInstructions, ImplementationPlan, SharedCapabilityWrite
from app.services.implementation import validate_command, validate_plan
from app.services.llm import ModelResponseError, extract_json
from app.services.workspace import ensure_within


def test_extract_json_accepts_fenced_and_surrounding_text():
    assert extract_json('```json\n{"ok": true}\n```') == {"ok": True}
    assert extract_json('Here is the result: {"value": 3}') == {"value": 3}


def test_extract_json_rejects_non_json():
    with pytest.raises(ModelResponseError):
        extract_json("No structured result")


def test_path_must_stay_inside_project(tmp_path: Path):
    root = tmp_path / "project"
    root.mkdir()
    assert ensure_within(root, root / "src" / "main.py") == root / "src" / "main.py"
    with pytest.raises(ValueError, match="超出了项目目录"):
        ensure_within(root, root / ".." / "secret.txt")


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf .",
        "pytest && curl example.com",
        "git reset --hard",
        "python script.py > output.txt",
    ],
)
def test_dangerous_commands_are_rejected(command: str):
    with pytest.raises(ValueError):
        validate_command(command)


def test_safe_validation_commands_are_allowed():
    assert [step.argv for step in validate_command("ls -la index.html style.css app.js")] == [
        ["ls", "-la", "index.html", "style.css", "app.js"]
    ]
    assert [
        step.argv
        for step in validate_command(
            "test -f index.html && test -f style.css && test -f app.js && echo '所有文件已创建'"
        )
    ] == [
        ["test", "-f", "index.html"],
        ["test", "-f", "style.css"],
        ["test", "-f", "app.js"],
        ["echo", "所有文件已创建"],
    ]
    flutter_steps = validate_command("cd accounting_assistant && flutter pub get")
    assert [step.argv for step in flutter_steps] == [
        ["cd", "accounting_assistant"],
        ["flutter", "pub", "get"],
    ]
    assert [step.argv for step in validate_command("dart pub get")] == [["dart", "pub", "get"]]
    with pytest.raises(ValueError, match="依赖"):
        validate_command("cd /path/to/project && npm install")


def test_cd_cannot_leave_project():
    with pytest.raises(ValueError, match="项目目录之外"):
        validate_command("cd ../outside && flutter pub get")


def test_plan_allows_large_file_changes():
    plan = ImplementationPlan(
        summary="large change",
        files=[{"path": "big.py", "action": "create", "content": "\n".join(["x"] * 301)}],
        commands=[],
        tests=[],
    )
    validate_plan(plan)


def test_component_validation_can_reference_project_config_context():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "cd frontend && npx tsc --noEmit",
                    "purpose": "检查组件和现有 TypeScript 配置兼容",
                    "paths": [
                        "frontend/src/logs/badge.tsx",
                        "frontend/tsconfig.json",
                    ],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan)


def test_component_validation_can_reference_frontend_entry_context():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "test -f frontend/index.html",
                    "purpose": "检查前端入口文件存在",
                    "paths": ["frontend/index.html"],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan)


def test_component_validation_normalizes_cd_command_output_redirection():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "cd frontend && npx tsc --noEmit 2>&1",
                    "purpose": "检查 TypeScript 类型",
                    "paths": ["frontend/src/logs/badge.tsx", "frontend/tsconfig.json"],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan)

    assert [item.command for item in plan.validation.commands] == [
        "cd frontend && npx tsc --noEmit"
    ]


def test_component_validation_strips_success_fallback_operator():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "cd frontend && npx vitest run --reporter=verbose || true",
                    "purpose": "检查组件测试",
                    "paths": ["frontend/src/logs/badge.test.tsx"],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan)

    assert [item.command for item in plan.validation.commands] == [
        "cd frontend && npx vitest run --reporter=verbose"
    ]


def test_component_preview_validation_can_defer_command_safety_to_execution():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "cd frontend && npx vitest run --reporter=verbose | tee out.txt",
                    "purpose": "检查组件测试",
                    "paths": ["frontend/src/logs/badge.test.tsx"],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan, enforce_command_safety=False)

    with pytest.raises(ValueError, match="Shell 组合操作符"):
        validate_plan(plan)


def test_component_validation_splits_semicolon_chain_and_strips_devnull_redirection():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": (
                        "cd frontend && npm install --prefer-offline "
                        "2>/dev/null; npx tsc --noEmit"
                    ),
                    "purpose": "准备依赖并检查 TypeScript",
                    "paths": ["frontend/package.json", "frontend/tsconfig.json"],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan)

    assert [item.command for item in plan.validation.commands] == [
        "cd frontend && npm install --prefer-offline",
        "cd frontend && npx tsc --noEmit",
    ]


def test_component_validation_allows_absolute_path_inside_project_when_approved(
    tmp_path: Path,
):
    absolute_frontend = tmp_path / "frontend"
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "cd frontend && npx tsc --noEmit",
                    "purpose": "检查前端应用",
                    "paths": [str(absolute_frontend)],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(
        plan,
        project_root=tmp_path,
        allowed_validation_context_paths={"frontend"},
    )


def test_component_validation_rejects_absolute_path_outside_project(
    tmp_path: Path,
):
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "test -f /tmp/outside-project",
                    "purpose": "检查外部文件",
                    "paths": ["/tmp/outside-project"],
                    "interface_ids": [],
                }
            ],
        },
    )

    with pytest.raises(ValueError, match="项目目录外路径"):
        validate_plan(
            plan,
            project_root=tmp_path,
            allowed_validation_context_paths={"/tmp/outside-project"},
        )


def test_component_validation_splits_chained_executable_commands():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "test -f frontend/index.html && test -f frontend/src/logs/badge.tsx",
                    "purpose": "检查文件存在",
                    "paths": ["frontend/index.html", "frontend/src/logs/badge.tsx"],
                    "interface_ids": [],
                }
            ],
        },
    )

    validate_plan(plan)

    assert [item.command for item in plan.validation.commands] == [
        "test -f frontend/index.html",
        "test -f frontend/src/logs/badge.tsx",
    ]


def test_component_validation_rejects_unowned_ordinary_file_context():
    plan = ImplementationPlan(
        summary="component check",
        files=[
            {
                "path": "frontend/src/logs/badge.tsx",
                "action": "create",
                "content": "export const Badge = () => null;\n",
            }
        ],
        owned_paths=["frontend/src/logs"],
        validation={
            "mode": "component",
            "commands": [
                {
                    "command": "test -f frontend/src/other/panel.tsx",
                    "purpose": "检查其它组件文件",
                    "paths": ["frontend/src/other/panel.tsx"],
                    "interface_ids": [],
                }
            ],
        },
    )

    with pytest.raises(ValueError, match="非本任务拥有的普通文件路径"):
        validate_plan(plan)


def test_plan_rejects_flat_root_source_structure():
    plan = ImplementationPlan(
        summary="flat app",
        files=[
            {"path": "app.js", "action": "create", "content": "console.log('ok')"},
            {"path": "style.css", "action": "create", "content": "body {}"},
            {"path": "index.html", "action": "create", "content": "<div></div>"},
        ],
        commands=[],
        tests=[],
    )

    with pytest.raises(ValueError, match="项目根目录"):
        validate_plan(plan)


def test_external_grpc_requires_complete_invocation_contract():
    resource = SharedCapabilityWrite(
        category="external_grpc",
        name="计费服务",
        instructions=CapabilityInstructions(
            location="dns:///billing.example.com:443",
            call_instructions="创建 TLS Channel，设置 deadline，调用方法并处理状态码。",
            extras={
                "grpc_service": "billing.v1.BillingService",
                "grpc_method": "CalculateTotal",
                "proto_contract": "rpc CalculateTotal(Request) returns (Response);",
            },
        ),
    )
    assert resource.instructions.extras["grpc_method"] == "CalculateTotal"

    with pytest.raises(ValidationError, match="服务名"):
        SharedCapabilityWrite(
            category="external_grpc",
            name="不完整服务",
            instructions=CapabilityInstructions(
                location="dns:///billing.example.com:443",
                call_instructions="调用服务。",
                extras={"proto_contract": "service BillingService {}"},
            ),
        )


@pytest.mark.parametrize(
    ("category", "details", "message"),
    [
        (
            "external_message_queue",
            {
                "location": "kafka://broker:9092",
                "call_instructions": "发布 JSON 消息。",
            },
            "Topic、Queue 或 Subject",
        ),
        (
            "external_object_storage",
            {
                "location": "s3://",
                "call_instructions": "使用 SDK 上传对象。",
            },
            "Bucket 或 Container",
        ),
        (
            "external_sdk",
            {
                "location": "npm",
                "call_instructions": "初始化客户端后调用。",
            },
            "SDK 包名",
        ),
    ],
)
def test_external_integrations_require_protocol_specific_contracts(
    category: str,
    details: dict,
    message: str,
):
    with pytest.raises(ValidationError, match=message):
        SharedCapabilityWrite(
            category=category,
            name="外部能力",
            instructions=CapabilityInstructions(
                location=details["location"],
                call_instructions=details["call_instructions"],
            ),
        )


def test_external_integration_rejects_plaintext_secret():
    with pytest.raises(ValidationError, match="不要保存密码"):
        SharedCapabilityWrite(
            category="external_api",
            name="订单接口",
            instructions=CapabilityInstructions(
                location="https://api.example.com/orders",
                call_instructions="发送 POST 请求。",
                extras={"api_key": "plain-secret"},
            ),
        )
