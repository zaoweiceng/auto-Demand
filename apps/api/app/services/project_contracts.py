import hashlib
import json
import re
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Project, ProjectContractRevision, SharedCapability
from app.services.repository_analysis import ANALYZABLE_SUFFIXES, parse_file
from app.services.workspace import IGNORED_NAMES, run_git

MANIFEST_NAMES = {
    "go.mod",
    "go.work",
    "package.json",
    "pnpm-workspace.yaml",
    "yarn.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "pyproject.toml",
    "uv.lock",
    "poetry.lock",
    "requirements.txt",
    "Cargo.toml",
    "Cargo.lock",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "settings.gradle",
    "settings.gradle.kts",
    "pubspec.yaml",
    "pubspec.lock",
    "composer.json",
    "composer.lock",
    "Gemfile",
    "Gemfile.lock",
    "Package.swift",
    "Package.resolved",
    "Directory.Packages.props",
    "mix.exs",
    "mix.lock",
}
CONFIG_CONTRACT_PATTERNS = (
    re.compile(r"^tsconfig(?:\.[^.]+)?\.json$"),
    re.compile(r"^jsconfig(?:\.[^.]+)?\.json$"),
    re.compile(
        r"^(?:vite|vitest|webpack|rollup|esbuild|babel|jest|playwright|cypress|"
        r"eslint|prettier|tailwind|postcss)\.config\.[cm]?[jt]s$"
    ),
    re.compile(r"^\.eslintrc(?:\.[cm]?[jt]s|\.json|\.ya?ml)?$"),
    re.compile(r"^\.prettierrc(?:\.[cm]?[jt]s|\.json|\.ya?ml)?$"),
)
LOCKFILE_NAMES = {
    "go.sum",
    "yarn.lock",
    "package-lock.json",
    "pnpm-lock.yaml",
    "uv.lock",
    "poetry.lock",
    "Cargo.lock",
    "pubspec.lock",
    "composer.lock",
    "Gemfile.lock",
    "Package.resolved",
    "mix.lock",
}
SHARED_PARTS = {
    "api",
    "proto",
    "schema",
    "schemas",
    "shared",
    "common",
    "contracts",
    "contract",
    "types",
    "model",
    "models",
    "interfaces",
}
PLACEHOLDER_PATTERN = re.compile(
    r"(?i)"
    # URL-based placeholders (Go modules, git repos, etc.)
    r"(?:github|gitlab|bitbucket)\.com[/:]"
    r"(?:your[-_](?:org|organization|username|company|account)|example|changeme)"
    r"|@(?:your[-_](?:org|scope|company)|example)/"
    r"|example\.com"
    # Generic package name placeholders in manifests
    r"|(?:^|(?<=\s))name\s*=\s*[\"'](?:your[-_]|example[-_]|changeme)\w+[\"']"
    r"|(?:^|(?<=\s))name:\s*(?:your[-_]|example[-_]|changeme)\w+"
    # PHP composer vendor/package: "your-vendor/your-package" or your-vendor/your-package
    r"|[\"']?(?:your[-_]vendor|your[-_]org|example)[\"']?\s*/\s*[\"']?(?:your[-_]|example[-_]|changeme)[\w-]+[\"']?"
    # Ruby gemspec / Gemfile: spec.name = "your-gem" or gem "your-gem"
    r"|(?:(?:spec|s)\.name|gem)\s*=\s*[\"'](?:your[-_]|example[-_]|changeme)[\w-]+[\"']"
    # Also handle Gemfile: gem "your-gem" (no =)
    r"|gem\s+[\"'](?:your[-_]|example[-_]|changeme)[\w-]+[\"']"
    # .NET project root namespace placeholder
    r"|<RootNamespace>\s*(?:Your|Example|ChangeMe)\w*\s*</RootNamespace>"
    r"|<AssemblyName>\s*(?:Your|Example|ChangeMe)\w*\s*</AssemblyName>"
)


def contains_placeholder_identity(content: str) -> bool:
    return bool(PLACEHOLDER_PATTERN.search(content))


def current_commit(root: Path) -> str | None:
    result = run_git(root, "rev-parse", "HEAD", check=False)
    if result.returncode != 0:
        return None
    return result.stdout.strip() or None


def text(path: Path, limit: int = 200_000) -> str:
    try:
        if path.stat().st_size > limit:
            return ""
        return path.read_text(errors="replace")
    except OSError:
        return ""


def manifest_identity(path: Path, content: str) -> dict[str, Any]:
    identity: dict[str, Any] = {"path": path.as_posix(), "name": path.name}
    if path.name == "go.mod":
        match = re.search(r"(?m)^module\s+(\S+)", content)
        identity["module"] = match.group(1) if match else ""
    elif path.name == "package.json":
        try:
            payload = json.loads(content)
            identity.update(
                {
                    "package": payload.get("name", ""),
                    "workspaces": payload.get("workspaces", []),
                }
            )
        except json.JSONDecodeError:
            identity["invalid"] = True
    elif path.name == "pyproject.toml":
        match = re.search(r'(?m)^name\s*=\s*["\']([^"\']+)', content)
        identity["package"] = match.group(1) if match else ""
    elif path.name == "Cargo.toml":
        match = re.search(r'(?ms)^\[package\].*?^name\s*=\s*["\']([^"\']+)', content)
        identity["package"] = match.group(1) if match else ""
        identity["workspace"] = "[workspace]" in content
    elif path.name == "pubspec.yaml":
        match = re.search(r"(?m)^name:\s*([^\s#]+)", content)
        identity["package"] = match.group(1) if match else ""
    elif path.name == "composer.json":
        try:
            payload = json.loads(content)
            identity.update(
                {
                    "package": payload.get("name", ""),
                    "autoload": payload.get("autoload", {}),
                }
            )
        except json.JSONDecodeError:
            identity["invalid"] = True
    elif path.name == "Package.swift":
        match = re.search(r"\bname\s*:\s*\"([^\"]+)\"", content)
        identity["package"] = match.group(1) if match else ""
    elif path.suffix in {".csproj", ".fsproj"}:
        match = re.search(r"<(?:AssemblyName|RootNamespace)>([^<]+)</", content)
        identity["package"] = match.group(1) if match else path.stem
    elif path.name == "pom.xml":
        groups = re.findall(r"<(?:groupId|artifactId)>([^<]+)</", content)
        identity["coordinates"] = groups[:2]
    elif path.name.startswith("settings.gradle"):
        match = re.search(r"rootProject\.name\s*=\s*['\"]([^'\"]+)", content)
        identity["package"] = match.group(1) if match else ""
    return identity


def is_contract_path(path: str | Path) -> bool:
    candidate = Path(path)
    if candidate.name in MANIFEST_NAMES or candidate.name in LOCKFILE_NAMES:
        return True
    if any(pattern.match(candidate.name) for pattern in CONFIG_CONTRACT_PATTERNS):
        return True
    if candidate.suffix in {".csproj", ".fsproj", ".gemspec", ".proto"}:
        return True
    lowered = {part.lower() for part in candidate.parts}
    return bool(lowered & SHARED_PARTS)


def build_contract_snapshot(root: Path) -> dict[str, Any]:
    root = root.resolve()
    manifests: list[dict[str, Any]] = []
    protected_paths: list[str] = []
    placeholders: list[str] = []
    source_roots: set[str] = set()
    public_symbols: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(root)
        if any(part in IGNORED_NAMES or part == ".git" for part in relative.parts):
            continue
        relative_text = relative.as_posix()
        if is_contract_path(relative):
            protected_paths.append(relative_text)
        if len(relative.parts) > 1 and path.suffix.lower() in ANALYZABLE_SUFFIXES:
            source_roots.add(relative.parts[0])
        if path.suffix.lower() in ANALYZABLE_SUFFIXES:
            fact = parse_file(root, relative_text)
            if fact:
                public_symbols.extend(
                    {
                        "name": symbol.name,
                        "kind": symbol.kind,
                        "path": relative_text,
                        "line_start": symbol.line_start,
                        "line_end": symbol.line_end,
                    }
                    for symbol in fact.symbols
                    if symbol.exported or symbol.kind in {"interface", "type"}
                )
        if path.name in MANIFEST_NAMES or path.suffix in {".csproj", ".fsproj", ".gemspec"}:
            content = text(path)
            identity = manifest_identity(relative, content)
            identity["fingerprint"] = hashlib.sha256(content.encode()).hexdigest()
            manifests.append(identity)
            if PLACEHOLDER_PATTERN.search(content):
                placeholders.append(relative_text)
    snapshot = {
        "version": 1,
        "manifests": manifests,
        "protected_paths": sorted(set(protected_paths)),
        "source_roots": sorted(source_roots),
        "placeholder_files": sorted(placeholders),
        "public_symbols": public_symbols[:2000],
    }
    serialized = json.dumps(snapshot, sort_keys=True, ensure_ascii=False)
    snapshot["fingerprint"] = hashlib.sha256(serialized.encode()).hexdigest()
    return snapshot


def ensure_project_contract(
    db: Session,
    project: Project,
    *,
    root: Path | None = None,
) -> ProjectContractRevision:
    repository = (root or Path(project.path)).resolve()
    snapshot = build_contract_snapshot(repository)
    capabilities = list(
        db.scalars(select(SharedCapability).where(SharedCapability.project_id == project.id)).all()
    )
    snapshot["capabilities"] = [
        {
            "stable_key": item.stable_key,
            "name": item.name,
            "category": item.category,
            "provider": item.provider,
            "status": item.status,
            "instructions": item.instructions,
        }
        for item in capabilities
    ]
    snapshot["capability_fingerprint"] = hashlib.sha256(
        json.dumps(snapshot["capabilities"], ensure_ascii=False, sort_keys=True).encode()
    ).hexdigest()
    serialized = json.dumps(snapshot, sort_keys=True, ensure_ascii=False)
    snapshot["fingerprint"] = hashlib.sha256(serialized.encode()).hexdigest()
    latest = db.scalar(
        select(ProjectContractRevision)
        .where(ProjectContractRevision.project_id == project.id)
        .order_by(ProjectContractRevision.revision.desc())
    )
    if latest and latest.fingerprint == snapshot["fingerprint"]:
        return latest
    revision = (
        db.scalar(
            select(func.max(ProjectContractRevision.revision)).where(
                ProjectContractRevision.project_id == project.id
            )
        )
        or 0
    ) + 1
    row = ProjectContractRevision(
        project_id=project.id,
        revision=revision,
        source_commit_sha=current_commit(repository),
        fingerprint=snapshot["fingerprint"],
        snapshot=snapshot,
    )
    db.add(row)
    db.flush()
    return row


def validate_contract_snapshot(root: Path, snapshot: dict[str, Any]) -> list[str]:
    current = build_contract_snapshot(root)
    problems: list[str] = []
    if current["placeholder_files"]:
        problems.append("依赖或模块清单仍包含占位标识：" + "、".join(current["placeholder_files"]))
    identities: dict[str, set[str]] = {}
    for manifest in current["manifests"]:
        package = str(manifest.get("module") or manifest.get("package") or "").strip()
        if package:
            identities.setdefault(manifest["name"], set()).add(package)
    for manifest_name, values in identities.items():
        if len(values) > 1 and manifest_name not in {
            "package.json",
            "Cargo.toml",
            "pyproject.toml",
        }:
            problems.append(f"{manifest_name} 存在互相冲突的模块标识：{'、'.join(sorted(values))}")
    return problems


def validate_local_references(
    root: Path,
    source_paths: set[str] | None = None,
) -> list[str]:
    problems: list[str] = []
    def included(path: Path) -> bool:
        if source_paths is None:
            return True
        relative = path.relative_to(root).as_posix()
        return any(
            relative == candidate or relative.startswith(f"{candidate.rstrip('/')}/")
            for candidate in source_paths
        )

    go_modules: list[tuple[Path, str]] = []
    for go_mod in root.rglob("go.mod"):
        if any(part in IGNORED_NAMES or part == ".git" for part in go_mod.parts):
            continue
        match = re.search(r"(?m)^module\s+(\S+)", text(go_mod))
        if match:
            go_modules.append((go_mod.parent, match.group(1)))
    for module_root, module in go_modules:
        for source in module_root.rglob("*.go"):
            if any(part in IGNORED_NAMES for part in source.parts):
                continue
            if not included(source):
                continue
            for imported in re.findall(r'["`]([^"`\s]+)["`]', text(source)):
                if imported.startswith(f"{module}/"):
                    target = module_root / imported.removeprefix(f"{module}/")
                    if not target.exists():
                        problems.append(
                            f"{source.relative_to(root)} 引用不存在的本地 Go 包：{imported}"
                        )
                elif PLACEHOLDER_PATTERN.search(imported):
                    problems.append(f"{source.relative_to(root)} 使用占位 Go import：{imported}")
    relative_import = re.compile(
        r"""(?x)
        (?:from\s+|import\s+|require\()\s*["'](\.{1,2}/[^"']+)["']
        """
    )
    for suffix in ("*.ts", "*.tsx", "*.js", "*.jsx"):
        for source in root.rglob(suffix):
            if any(part in IGNORED_NAMES for part in source.parts):
                continue
            if not included(source):
                continue
            for imported in relative_import.findall(text(source)):
                base = (source.parent / imported).resolve()
                candidates = [
                    base,
                    *(
                        Path(f"{base}{extension}")
                        for extension in (".ts", ".tsx", ".js", ".jsx", ".json")
                    ),
                    *(base / f"index{extension}" for extension in (".ts", ".tsx", ".js", ".jsx")),
                ]
                if not any(candidate.exists() for candidate in candidates):
                    problems.append(f"{source.relative_to(root)} 引用不存在的本地模块：{imported}")
    for project_file in [*root.rglob("*.csproj"), *root.rglob("*.fsproj")]:
        if any(part in IGNORED_NAMES for part in project_file.parts):
            continue
        if not included(project_file):
            continue
        for reference in re.findall(r'<ProjectReference\s+Include="([^"]+)"', text(project_file)):
            target = (project_file.parent / reference).resolve()
            if not target.exists():
                problems.append(f"{project_file.relative_to(root)} 引用不存在的项目：{reference}")
    return list(dict.fromkeys(problems))


def validate_scoped_contract_files(root: Path, paths: set[str]) -> list[str]:
    problems: list[str] = []
    for raw_path in paths:
        path = root / raw_path
        if not path.is_file():
            continue
        if (
            path.name in MANIFEST_NAMES
            or path.suffix in {".csproj", ".fsproj", ".gemspec"}
        ):
            content = text(path)
            if contains_placeholder_identity(content):
                problems.append(f"{raw_path} 包含占位模块、包名或仓库标识")
    return problems


def project_validation_commands(root: Path) -> list[str]:
    commands: list[str] = []
    for go_mod in sorted(root.rglob("go.mod")):
        if any(part in IGNORED_NAMES or part == ".git" for part in go_mod.parts):
            continue
        relative = go_mod.parent.relative_to(root).as_posix()
        commands.append("go test ./..." if relative == "." else f"cd {relative} && go test ./...")
    for cargo in sorted(root.rglob("Cargo.toml")):
        if any(part in IGNORED_NAMES or part == ".git" for part in cargo.parts):
            continue
        relative = cargo.parent.relative_to(root).as_posix()
        command = "cargo test --workspace"
        commands.append(command if relative == "." else f"cd {relative} && {command}")
    for package in sorted(root.rglob("package.json")):
        if any(part in IGNORED_NAMES or part == ".git" for part in package.parts):
            continue
        try:
            payload = json.loads(text(package))
        except json.JSONDecodeError:
            continue
        scripts = payload.get("scripts") or {}
        script = "test" if "test" in scripts else "build" if "build" in scripts else ""
        if not script:
            continue
        manager = (
            "pnpm"
            if (package.parent / "pnpm-lock.yaml").exists()
            else "yarn"
            if (package.parent / "yarn.lock").exists()
            else "npm"
        )
        relative = package.parent.relative_to(root).as_posix()
        command = f"{manager} run {script}"
        commands.append(command if relative == "." else f"cd {relative} && {command}")
    for pyproject in sorted(root.rglob("pyproject.toml")):
        if any(part in IGNORED_NAMES or part == ".git" for part in pyproject.parts):
            continue
        if not any((pyproject.parent / name).exists() for name in ("tests", "test")):
            continue
        relative = pyproject.parent.relative_to(root).as_posix()
        command = "python -m pytest"
        commands.append(command if relative == "." else f"cd {relative} && {command}")
    for pubspec in sorted(root.rglob("pubspec.yaml")):
        if any(part in IGNORED_NAMES or part == ".git" for part in pubspec.parts):
            continue
        if not (pubspec.parent / "test").exists():
            continue
        relative = pubspec.parent.relative_to(root).as_posix()
        command = "flutter test"
        commands.append(command if relative == "." else f"cd {relative} && {command}")
    for solution in sorted(root.glob("*.sln")):
        commands.append(f"dotnet test {solution.name}")
    return list(dict.fromkeys(commands))


# ── Contract Violation Repair ──


def _extract_placeholder_files(root: Path, problems: list[str]) -> set[str]:
    """从问题描述中提取存在占位标识的文件路径。"""
    placeholder_files: set[str] = set()
    for problem in problems:
        if "占位" not in problem:
            continue
        for sep in (" 包含", "："):
            if sep in problem:
                candidate = problem.split(sep)[0].strip()
                if candidate:
                    test = root / candidate
                    if test.is_file():
                        placeholder_files.add(candidate)
                        break
    return placeholder_files


async def auto_fix_placeholder_identities(
    root: Path,
    problems: list[str],
    client: "OpenAICompatibleClient",
) -> list[dict[str, Any]]:
    """LLM 驱动的占位标识修复。将文件内容交给大模型判定如何替换占位标识。
    返回修复文件列表。"""
    from app.services.prompts import PRODUCT_DESIGNER

    placeholder_files = _extract_placeholder_files(root, problems)
    if not placeholder_files:
        return []

    files: list[dict[str, Any]] = []
    for rel_path in sorted(placeholder_files):
        target = root / rel_path
        content = target.read_text(errors="replace")
        prompt = f"""以下文件包含占位模块标识、包名或仓库标识，请识别并替换为合理的项目名。

文件路径：{rel_path}
文件内容：
```
{content}
```

要求：
1. 识别所有占位标识（如 your-org、your-app、example、changeme、your-scope 等）
2. 根据文件类型（Go module、npm package、Python project、Rust crate、PHP composer、Ruby gem、.NET project 等）选择合适的替换名称
3. 对于 Go module 路径，使用合理的组织/用户名替代 your-org/your-username
4. 对于 npm scope，使用合理的 scope 名替代 @your-scope
5. 对于 Python/Rust/Dart/Ruby 的包名，使用 autodemand 或合理的项目名
6. 对于 PHP composer，使用合理的 vendor/package 格式
7. 对于 .NET，使用合理的命名空间和程序集名称
8. 只修改占位标识，保持文件结构和格式不变
9. 返回修复后的完整文件内容"""

        result = await client.complete_json(
            system=PRODUCT_DESIGNER.format(language="zh-CN"),
            prompt=prompt,
            schema=type(
                "PlaceholderFix",
                (),
                {
                    "__annotations__": {
                        "path": str,
                        "action": str,
                        "content": str,
                    },
                    "path": "",
                    "action": "update",
                    "content": "",
                },
            ),
        )
        if hasattr(result, "content") and result.content and result.content != content:
            target.write_text(result.content)
            files.append({
                "path": rel_path,
                "action": getattr(result, "action", "update") or "update",
                "content": result.content,
            })
    return files


def build_contract_problem_context(root: Path, problems: list[str]) -> dict[str, Any]:
    """构建契约问题的上下文描述，用于 LLM 修复。包含受影响文件的完整内容。"""
    snapshot = build_contract_snapshot(root)

    # 从问题描述中提取受影响的文件路径，读取其内容
    affected_files: dict[str, str] = {}
    for problem in problems:
        for sep in (" 包含", "："):
            if sep in problem:
                candidate = problem.split(sep)[0].strip()
                if candidate:
                    test = root / candidate
                    if test.is_file():
                        try:
                            affected_files[candidate] = test.read_text(errors="replace")[:8000]
                        except OSError:
                            pass
                    break
        # Also check for paths in the problem text (e.g. "path/to/file 引用不存在...")
        for token in problem.replace("：", " ").split():
            token = token.strip().rstrip("：。，,")
            if token and "/" in token and token not in affected_files:
                test = root / token
                if test.is_file():
                    try:
                        affected_files[token] = test.read_text(errors="replace")[:8000]
                    except OSError:
                        pass

    return {
        "problems": problems,
        "placeholder_files": snapshot["placeholder_files"],
        "manifests": snapshot["manifests"][:30],
        "source_roots": snapshot["source_roots"],
        "affected_file_contents": affected_files,
    }


async def repair_contract_violations(
    db: Session,
    project: Project,
    root: Path,
    problems: list[str],
    client: "OpenAICompatibleClient",
) -> list[dict[str, Any]]:
    """LLM 驱动的契约问题修复。先尝试 LLM 修复占位标识，再处理其他契约问题。返回修复文件列表。"""
    from app.services.prompts import PRODUCT_DESIGNER

    # 1. LLM 修复占位标识
    auto_fixed = await auto_fix_placeholder_identities(root, problems, client)
    if auto_fixed:
        return auto_fixed

    # 2. 通用 LLM 修复（本地引用断链、模块冲突等）
    context = build_contract_problem_context(root, problems)
    prompt = f"""以下项目在执行项目级操作后，契约校验发现了以下问题：

{json.dumps(context, ensure_ascii=False, indent=2)}

请为每个问题生成修复方案。返回一个 JSON 对象，包含 files 数组，每个元素包含：
- path: 需要修改的文件路径（相对于项目根目录）
- action: "update" 或 "create"
- content: 修复后的完整文件内容

注意：
1. affected_file_contents 中包含了出问题文件的当前内容，请基于此修复
2. 对于占位模块标识，请使用合理的项目名替换
3. 对于模块标识冲突，请统一为一个合理的标识
4. 对于不存在的本地引用：
   - 如果是 import 路径错误，修正 import 路径
   - 如果引用的文件/模块需要创建，在 files 中创建它
   - 如果引用已过时，移除该 import
5. 对于共享类型/接口提升导致的引用变化，需要同时更新所有引用该类型的文件
6. 只修复确实存在问题的文件，不要修改无关文件"""

    result = await client.complete_json(
        system=PRODUCT_DESIGNER.format(language="zh-CN"),
        prompt=prompt,
        schema=type(
            "ContractRepairPlan",
            (),
            {
                "__annotations__": {"files": list[dict[str, Any]]},
                "files": [],
            },
        ),
    )
    return list(result.files) if hasattr(result, "files") and result.files else []


def revalidate_contracts(
    root: Path,
    changed_paths: set[str],
    mode: str,
) -> list[str]:
    """重新运行契约校验，返回仍存在的问题列表。"""
    if mode == "project_integration":
        return [
            *validate_contract_snapshot(root, build_contract_snapshot(root)),
            *validate_local_references(root),
        ]
    return [
        *validate_scoped_contract_files(root, changed_paths),
        *validate_local_references(root, changed_paths),
    ]
