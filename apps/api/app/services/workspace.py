import os
import re
import subprocess
from pathlib import Path
from typing import Any

IGNORED_NAMES = {
    ".git",
    ".venv",
    "node_modules",
    "dist",
    "build",
    "coverage",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
}
SENSITIVE_PATTERNS = (
    re.compile(r"^\.env"),
    re.compile(r".*\.(pem|key|p12|pfx)$", re.IGNORECASE),
    re.compile(r".*(secret|credential).*", re.IGNORECASE),
)
TEXT_MANIFESTS = {
    "README.md",
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Makefile",
}


def is_sensitive(path: Path) -> bool:
    return any(pattern.fullmatch(path.name) for pattern in SENSITIVE_PATTERNS)


def ensure_within(root: Path, candidate: Path) -> Path:
    resolved_root = root.expanduser().resolve()
    resolved = candidate.expanduser().resolve()
    try:
        resolved.relative_to(resolved_root)
    except ValueError as exc:
        raise ValueError(f"路径超出了项目目录范围：{candidate}") from exc
    return resolved


def scan_repository(root: Path, max_files: int = 500, max_bytes: int = 100_000) -> dict[str, Any]:
    root = root.expanduser().resolve()
    files: list[str] = []
    manifests: dict[str, str] = {}
    languages: dict[str, int] = {}
    extension_names = {
        ".py": "Python",
        ".ts": "TypeScript",
        ".tsx": "TypeScript",
        ".js": "JavaScript",
        ".jsx": "JavaScript",
        ".rs": "Rust",
        ".go": "Go",
        ".java": "Java",
        ".kt": "Kotlin",
        ".rb": "Ruby",
        ".php": "PHP",
        ".cs": "C#",
        ".swift": "Swift",
    }
    for current, dirs, names in os.walk(root):
        dirs[:] = sorted(name for name in dirs if name not in IGNORED_NAMES)
        for name in sorted(names):
            path = Path(current) / name
            if is_sensitive(path) or path.is_symlink():
                continue
            relative = path.relative_to(root).as_posix()
            files.append(relative)
            language = extension_names.get(path.suffix.lower())
            if language:
                languages[language] = languages.get(language, 0) + 1
            if name in TEXT_MANIFESTS and path.stat().st_size <= max_bytes:
                try:
                    manifests[relative] = path.read_text(errors="replace")[:max_bytes]
                except OSError:
                    pass
            if len(files) >= max_files:
                break
        if len(files) >= max_files:
            break
    return {
        "files": files,
        "file_count_sampled": len(files),
        "languages": dict(sorted(languages.items(), key=lambda item: -item[1])),
        "manifests": manifests,
        "truncated": len(files) >= max_files,
        "git": git_status(root),
    }


def run_git(root: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(root), *args],
        check=check,
        capture_output=True,
        text=True,
        timeout=30,
    )


def git_status(root: Path) -> dict[str, Any]:
    if not (root / ".git").exists():
        return {"is_repository": False, "branch": None, "dirty": False, "changes": ""}
    branch = run_git(root, "branch", "--show-current", check=False).stdout.strip()
    changes = run_git(root, "status", "--porcelain", check=False).stdout.strip()
    return {"is_repository": True, "branch": branch, "dirty": bool(changes), "changes": changes}


def ensure_git_branch(root: Path, slug: str) -> str:
    if not (root / ".git").exists():
        run_git(root, "init")
    branch = f"autodemand/{slug}"
    existing = run_git(root, "branch", "--list", branch, check=False).stdout.strip()
    if existing:
        run_git(root, "switch", branch)
    else:
        run_git(root, "switch", "-c", branch)
    return branch


def commit_changes(root: Path, message: str) -> str:
    if not run_git(root, "config", "user.name", check=False).stdout.strip():
        run_git(root, "config", "user.name", "AutoDemand")
    if not run_git(root, "config", "user.email", check=False).stdout.strip():
        run_git(root, "config", "user.email", "autodemand@localhost")
    run_git(root, "add", "--all")
    staged = run_git(root, "diff", "--cached", "--quiet", check=False)
    if staged.returncode == 0:
        return run_git(root, "rev-parse", "HEAD", check=False).stdout.strip()
    run_git(root, "commit", "-m", message)
    return run_git(root, "rev-parse", "HEAD").stdout.strip()
