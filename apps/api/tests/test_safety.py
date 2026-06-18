from pathlib import Path

import pytest

from app.schemas import ImplementationPlan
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
    assert [step.argv for step in validate_command(
        "test -f index.html && test -f style.css && test -f app.js && echo '所有文件已创建'"
    )] == [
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
    placeholder_steps = validate_command("cd /path/to/project && npm install")
    assert [step.argv for step in placeholder_steps] == [["npm", "install"]]


def test_cd_cannot_leave_project():
    with pytest.raises(ValueError, match="项目目录之外"):
        validate_command("cd ../outside && flutter pub get")


def test_plan_allows_large_file_changes():
    plan = ImplementationPlan(
        summary="large change",
        files=[
            {"path": "big.py", "action": "create", "content": "\n".join(["x"] * 301)}
        ],
        commands=[],
        tests=[],
    )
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
