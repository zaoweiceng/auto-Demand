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
    with pytest.raises(ValueError, match="escapes"):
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


def test_plan_enforces_line_limit():
    plan = ImplementationPlan(
        summary="too large",
        files=[
            {"path": "big.py", "action": "create", "content": "\n".join(["x"] * 301)}
        ],
        commands=[],
        tests=[],
    )
    with pytest.raises(ValueError, match="300-line"):
        validate_plan(plan)
