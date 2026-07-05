import subprocess
from pathlib import Path

from app.services.workspace import ensure_within


class FileEditor:
    """Apply file operations (create / update / delete) to a git worktree.

    For "update" with a ``changes`` list, the original file content is read
    from *git HEAD* of the main repository so that every iteration of the
    execution loop starts from a known baseline, regardless of prior writes
    to the worktree.
    """

    def __init__(self, repo_root: Path, worktree: Path) -> None:
        self._repo_root = repo_root
        self._worktree = worktree

    def apply(self, operations: list[dict]) -> None:
        for operation in operations:
            path = operation["path"]
            action = operation.get("action")
            target = ensure_within(self._worktree, self._worktree / path)

            if action == "delete":
                if target.is_file():
                    target.unlink()
                continue

            if action == "create":
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(operation["content"])
                continue

            if action == "update":
                if "changes" in operation:
                    original = self._read_head(path)
                    content = self._apply_changes(original, operation["changes"])
                else:
                    content = operation.get("content", "")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content)
                continue

    # ------------------------------------------------------------------
    # internal helpers
    # ------------------------------------------------------------------

    def _read_head(self, path: str) -> str:
        try:
            result = subprocess.run(
                ["git", "-C", str(self._repo_root), "show", f"HEAD:{path}"],
                capture_output=True,
                text=True,
                check=True,
            )
            return result.stdout
        except subprocess.CalledProcessError:
            return ""

    @staticmethod
    def _apply_changes(original: str, changes: list[dict]) -> str:
        lines = original.splitlines(keepends=True)
        for change in sorted(changes, key=lambda c: c["start_line"], reverse=True):
            start = max(0, change["start_line"] - 1)
            end = max(start, min(change["end_line"], len(lines)))
            new_lines = change["content"].splitlines(keepends=True)
            new_lines = [
                line if line.endswith("\n") else line + "\n" for line in new_lines
            ]
            # Extend lines list if start is beyond current length
            if start > len(lines):
                lines.extend(["\n"] * (start - len(lines)))
            lines[start:end] = new_lines
        return "".join(lines)
