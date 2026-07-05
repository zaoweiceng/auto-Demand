import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path
from typing import Any

from app.config import get_settings

IGNORED_NAMES = {
    ".git",
    ".DS_Store",
    ".AppleDouble",
    ".LSOverride",
    ".Spotlight-V100",
    ".TemporaryItems",
    ".Trashes",
    ".fseventsd",
    "Thumbs.db",
    "ehthumbs.db",
    "Desktop.ini",
    "$RECYCLE.BIN",
    ".directory",
    ".venv",
    "node_modules",
    "dist",
    "build",
    "coverage",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".trae",
}
SENSITIVE_PATTERNS = (
    re.compile(r"^\.env"),
    re.compile(r".*\.(pem|key|p12|pfx)$", re.IGNORECASE),
    re.compile(r".*(secret|credential).*", re.IGNORECASE),
)
TEXT_MANIFESTS = {
    "README.md",
    ".gitignore",
    "package.json",
    "pyproject.toml",
    "Cargo.toml",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "Makefile",
}
DEFAULT_GITIGNORE_ENTRIES = (
    "# OS generated files",
    ".DS_Store",
    ".AppleDouble",
    ".LSOverride",
    "Icon?",
    "._*",
    ".DocumentRevisions-V100",
    ".fseventsd",
    ".Spotlight-V100",
    ".TemporaryItems",
    ".Trashes",
    ".VolumeIcon.icns",
    ".com.apple.timemachine.donotpresent",
    "Thumbs.db",
    "Thumbs.db:encryptable",
    "ehthumbs.db",
    "ehthumbs_vista.db",
    "Desktop.ini",
    "$RECYCLE.BIN/",
    ".directory",
    ".Trash-*",
    ".nfs*",
    "# Editor and tool temporary files",
    "*~",
    "#*#",
    ".#*",
    "*.swp",
    "*.swo",
    "*.swn",
    "*.tmp",
    "*.temp",
    ".autodemand-runtime/",
    ".autodemand/",
    ".env",
    ".venv/",
    "__pycache__/",
    "*.py[cod]",
    ".pytest_cache/",
    ".ruff_cache/",
    ".mypy_cache/",
    "node_modules/",
    "dist/",
    "coverage/",
)
TRANSIENT_SYSTEM_NAME_PATTERNS = (
    ".DS_Store",
    ".AppleDouble",
    ".LSOverride",
    "Icon\r",
    "._*",
    ".DocumentRevisions-V100",
    ".fseventsd",
    ".Spotlight-V100",
    ".TemporaryItems",
    ".Trashes",
    ".VolumeIcon.icns",
    ".com.apple.timemachine.donotpresent",
    "Thumbs.db",
    "Thumbs.db:encryptable",
    "ehthumbs.db",
    "ehthumbs_vista.db",
    "Desktop.ini",
    "$RECYCLE.BIN",
    ".directory",
    ".Trash-*",
    ".nfs*",
    "*~",
    "#*#",
    ".#*",
    "*.swp",
    "*.swo",
    "*.swn",
    "*.tmp",
    "*.temp",
)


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


def git_head_exists(root: Path) -> bool:
    if not (root / ".git").exists():
        return False
    return run_git(root, "rev-parse", "--verify", "HEAD", check=False).returncode == 0


def is_transient_system_path(path: Path) -> bool:
    return any(fnmatch(path.name, pattern) for pattern in TRANSIENT_SYSTEM_NAME_PATTERNS)


def iter_transient_candidates(root: Path) -> list[Path]:
    candidates: dict[str, Path] = {}
    if (root / ".git").exists():
        for args in (
            ("ls-files", "--others", "--exclude-standard", "-z"),
            ("ls-files", "--others", "--ignored", "--exclude-standard", "-z"),
        ):
            output = run_git(root, *args, check=False).stdout
            for relative in output.split("\0"):
                if not relative:
                    continue
                path = ensure_within(root, root / relative)
                if is_transient_system_path(path):
                    candidates[path.as_posix()] = path
    else:
        for path in root.rglob("*"):
            if ".git" in path.parts:
                continue
            if is_transient_system_path(path):
                candidates[path.as_posix()] = path
    return sorted(candidates.values(), key=lambda item: len(item.parts), reverse=True)


def remove_transient_system_files(root: Path) -> list[str]:
    root = root.expanduser().resolve()
    if not root.exists():
        return []
    candidates = iter_transient_candidates(root)

    removed: list[str] = []
    for path in candidates:
        try:
            relative = path.relative_to(root).as_posix()
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
                removed.append(relative)
            elif path.is_file() or path.is_symlink():
                path.unlink()
                removed.append(relative)
        except OSError:
            continue
    return removed


def ensure_default_gitignore(root: Path) -> bool:
    root = root.expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    gitignore = root / ".gitignore"
    content = gitignore.read_text() if gitignore.exists() else ""
    existing = {line.strip() for line in content.splitlines() if line.strip()}
    missing = [entry for entry in DEFAULT_GITIGNORE_ENTRIES if entry not in existing]
    if not missing:
        return False
    separator = "" if not content or content.endswith("\n") else "\n"
    gitignore.write_text(content + separator + "\n".join(missing) + "\n")
    return True


def git_status(root: Path) -> dict[str, Any]:
    if not (root / ".git").exists():
        return {"is_repository": False, "branch": None, "dirty": False, "changes": ""}
    branch = run_git(root, "branch", "--show-current", check=False).stdout.strip()
    changes = run_git(root, "status", "--porcelain", check=False).stdout.strip()
    return {"is_repository": True, "branch": branch, "dirty": bool(changes), "changes": changes}


def configure_git_identity(root: Path) -> None:
    if not run_git(root, "config", "user.name", check=False).stdout.strip():
        run_git(root, "config", "user.name", "AutoDemand")
    if not run_git(root, "config", "user.email", check=False).stdout.strip():
        run_git(root, "config", "user.email", "autodemand@localhost")


def ensure_git_branch(root: Path, slug: str) -> str:
    if not (root / ".git").exists():
        run_git(root, "init")
    remove_transient_system_files(root)
    branch = f"autodemand/{slug}"
    configure_git_identity(root)
    if not git_head_exists(root):
        ensure_default_gitignore(root)
        run_git(root, "symbolic-ref", "HEAD", f"refs/heads/{branch}")
        run_git(root, "add", ".gitignore")
        run_git(root, "commit", "--allow-empty", "-m", "chore: initialize AutoDemand branch")
        return branch
    existing = run_git(root, "branch", "--list", branch, check=False).stdout.strip()
    if existing:
        run_git(root, "switch", branch)
    else:
        run_git(root, "switch", "-c", branch)
    return branch


def commit_changes(root: Path, message: str) -> str:
    configure_git_identity(root)
    run_git(root, "add", "--all")
    staged = run_git(root, "diff", "--cached", "--quiet", check=False)
    if staged.returncode == 0:
        return run_git(root, "rev-parse", "HEAD", check=False).stdout.strip()
    run_git(root, "commit", "-m", message)
    return run_git(root, "rev-parse", "HEAD").stdout.strip()


def managed_worktrees_root() -> Path:
    root = get_settings().data_dir / "worktrees"
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def cleanup_managed_worktrees(root: Path) -> None:
    root = root.resolve()
    if not (root / ".git").exists():
        return
    managed_root = managed_worktrees_root()
    listing = run_git(root, "worktree", "list", "--porcelain", check=False).stdout
    for line in listing.splitlines():
        if not line.startswith("worktree "):
            continue
        path = Path(line.removeprefix("worktree ")).resolve()
        try:
            path.relative_to(managed_root)
        except ValueError:
            continue
        run_git(root, "worktree", "remove", "--force", str(path), check=False)
        if path.exists():
            shutil.rmtree(path, ignore_errors=True)
    run_git(root, "worktree", "prune", check=False)
    branches = run_git(
        root,
        "for-each-ref",
        "--format=%(refname:short)",
        "refs/heads/autodemand-task/",
        check=False,
    ).stdout.splitlines()
    for branch in branches:
        run_git(root, "branch", "-D", branch.strip(), check=False)


@dataclass
class GitWorktreeTransaction:
    root: Path
    slug: str
    task_id: str

    def __post_init__(self) -> None:
        self.root = self.root.resolve()
        self.branch = f"autodemand/{self.slug}"
        safe_task_id = re.sub(r"[^a-zA-Z0-9_-]+", "-", self.task_id)
        self.task_branch = f"autodemand-task/{safe_task_id}"
        self.path = managed_worktrees_root() / safe_task_id
        self._prepared = False
        self.provider_config = None

    def prepare(self) -> Path:
        remove_transient_system_files(self.root)
        has_initial_commit = git_head_exists(self.root)
        if has_initial_commit:
            status = git_status(self.root)
            if status["is_repository"] and status["dirty"]:
                remove_transient_system_files(self.root)
                configure_git_identity(self.root)
                run_git(self.root, "add", "--all")
                run_git(self.root, "commit", "-m", "chore: auto-commit before task worktree isolation")
        run_git(
            self.root,
            "worktree",
            "remove",
            "--force",
            str(self.path),
            check=False,
        )
        if self.path.exists():
            shutil.rmtree(self.path, ignore_errors=True)
        run_git(self.root, "branch", "-D", self.task_branch, check=False)
        run_git(self.root, "worktree", "prune", check=False)
        self.branch = ensure_git_branch(self.root, self.slug)
        remove_transient_system_files(self.root)
        if git_status(self.root)["dirty"]:
            raise ValueError("准备 AutoDemand 分支后项目 Git 工作区不干净")
        run_git(
            self.root,
            "worktree",
            "add",
            "-b",
            self.task_branch,
            str(self.path),
            self.branch,
        )
        self._prepared = True
        return self.path

    async def commit_and_integrate(self, message: str) -> tuple[str, str]:
        if not self._prepared:
            raise RuntimeError("临时工作区尚未准备")
        sha = commit_changes(self.path, message)
        remove_transient_system_files(self.root)
        status = git_status(self.root)
        if status["dirty"]:
            raise RuntimeError("integration_dirty_worktree\n" + str(status.get("changes") or ""))
        if status["branch"] != self.branch:
            raise RuntimeError(
                f"integration_branch_changed\n当前分支：{status['branch'] or '(detached)'}"
            )
        # 尝试 fast-forward 合并
        ff_result = run_git(self.root, "merge", "--ff-only", self.task_branch, check=False)
        if ff_result.returncode == 0:
            integrated_sha = run_git(self.root, "rev-parse", "HEAD").stdout.strip()
            return integrated_sha or sha, self.branch

        # ff-only 失败，尝试普通合并
        merge_result = run_git(
            self.root, "merge", "--no-ff", "--no-commit", self.task_branch, check=False
        )
        if merge_result.returncode == 0:
            run_git(self.root, "commit", "-m", message)
            integrated_sha = run_git(self.root, "rev-parse", "HEAD").stdout.strip()
            return integrated_sha or sha, self.branch

        # 存在冲突，使用 LLM 解决
        conflicted = run_git(
            self.root, "diff", "--name-only", "--diff-filter=U", check=False
        ).stdout.strip().splitlines()
        if not conflicted:
            run_git(self.root, "merge", "--abort", check=False)
            raise RuntimeError("merge_conflict_no_files\n合并冲突但无法识别冲突文件")

        for file_path in conflicted:
            full_path = self.root / file_path
            if not full_path.exists():
                continue
            conflict_content = full_path.read_text(errors="replace")
            resolved = await self._resolve_merge_conflict(file_path, conflict_content)
            full_path.write_text(resolved)
            run_git(self.root, "add", file_path)

        run_git(self.root, "commit", "-m", f"{message} (conflicts resolved by LLM)")
        integrated_sha = run_git(self.root, "rev-parse", "HEAD").stdout.strip()
        return integrated_sha or sha, self.branch

    async def _resolve_merge_conflict(self, file_path: str, content: str) -> str:
        if self.provider_config is None:
            raise RuntimeError("merge_conflict_no_provider\n无法获取 LLM provider 配置来解决合并冲突")
        from app.services.llm import OpenAICompatibleClient

        client = OpenAICompatibleClient(self.provider_config)
        return await client.complete_text(
            system=(
                "你是一个代码合并冲突解决助手。"
                "下面是 Git 合并冲突文件的内容，包含 <<<<<<<、=======、>>>>>>> 标记。"
                "请返回完整的、已解决冲突的文件内容，不要包含任何解释或标记。"
                "直接返回文件完整内容即可。"
            ),
            prompt=(
                f"文件路径：{file_path}\n\n"
                f"冲突内容：\n{content}\n\n"
                "请返回合并后完整的文件内容。"
            ),
        )

    def cleanup(self) -> None:
        if self._prepared:
            run_git(
                self.root,
                "worktree",
                "remove",
                "--force",
                str(self.path),
                check=False,
            )
        if self.path.exists():
            shutil.rmtree(self.path, ignore_errors=True)
        run_git(self.root, "branch", "-D", self.task_branch, check=False)
        run_git(self.root, "worktree", "prune", check=False)
        self._prepared = False
