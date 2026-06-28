import hashlib
import json
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.locale import ui_language_name
from app.models import ContextSummaryCache, Project, ProviderConfig
from app.services.llm import OpenAICompatibleClient, estimate_tokens

ContextType = Literal[
    "code",
    "design",
    "project_log",
    "test_output",
    "interface_document",
    "repair_history",
    "repository",
]

SUMMARY_PROMPTS: dict[str, str] = {
    "code": "保留公开声明、签名、调用关系、错误处理、路径和行号；删除无关实现细节。",
    "design": "保留当前任务职责、边界、依赖、接口和验收条件；删除无关模块描述。",
    "project_log": "保留失败时间线、命令、退出码、首个根因和已尝试方案；合并重复日志。",
    "test_output": "保留失败测试、断言、堆栈根因、文件行号和环境问题；删除成功噪音。",
    "interface_document": "保留接口 ID、所有者、签名、状态、消费者、桩和证据路径。",
    "repair_history": "保留失败指纹、已尝试补丁、无效策略和仍未解决的根因。",
    "repository": "保留与任务目标、拥有路径、接口依赖和失败符号直接相关的文件与清单。",
}


class ContextSummaryResult(BaseModel):
    summary: str
    key_facts: list[str] = Field(default_factory=list)
    source_refs: list[str] = Field(default_factory=list)


@dataclass
class ContextSection:
    content_type: ContextType
    name: str
    content: Any
    source_refs: list[str]
    priority: int = 50


def _serialize(content: Any) -> str:
    if isinstance(content, str):
        return content
    return json.dumps(content, ensure_ascii=False, sort_keys=True)


def _fingerprint(content_type: str, text: str, source_refs: list[str]) -> str:
    payload = json.dumps(
        {"type": content_type, "text": text, "refs": source_refs},
        ensure_ascii=False,
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def _chunks(text: str, max_tokens: int) -> list[str]:
    max_bytes = max_tokens * 4
    data = text.encode("utf-8")
    chunks: list[str] = []
    start = 0
    while start < len(data):
        end = min(len(data), start + max_bytes)
        while end > start:
            try:
                chunks.append(data[start:end].decode("utf-8"))
                break
            except UnicodeDecodeError:
                end -= 1
        if end <= start:
            raise ValueError("无法按 UTF-8 边界切分项目上下文")
        start = end
    return chunks


class TaskContextAssembler:
    def __init__(
        self,
        db: Session,
        project: Project,
        provider: ProviderConfig,
        *,
        client: OpenAICompatibleClient | None = None,
    ) -> None:
        self.db = db
        self.project = project
        self.provider = provider
        self.client = client or OpenAICompatibleClient(provider)
        self.input_budget = int(
            getattr(provider, "context_window_tokens", 128000)
        ) - int(getattr(provider, "output_reserve_tokens", 8000))
        if self.input_budget < 2048:
            raise ValueError("模型上下文窗口与输出预留配置无效")

    async def _summarize(self, section: ContextSection, text: str) -> str:
        source_fingerprint = _fingerprint(
            section.content_type,
            text,
            section.source_refs,
        )
        cached = self.db.scalar(
            select(ContextSummaryCache).where(
                ContextSummaryCache.project_id == self.project.id,
                ContextSummaryCache.content_type == section.content_type,
                ContextSummaryCache.source_fingerprint == source_fingerprint,
                ContextSummaryCache.prompt_version == "v1",
            )
        )
        if cached:
            return cached.summary
        chunk_budget = max(1000, min(12000, self.input_budget // 3))
        partials: list[str] = []
        for index, chunk in enumerate(_chunks(text, chunk_budget), start=1):
            result = await self.client.complete_json(
                system=(
                    "你是任务上下文压缩器。只能提取原文中存在的事实，不得补全、猜测或改变签名。"
                ),
                prompt=(
                    f"内容类型：{section.content_type}\n"
                    f"任务：{section.name}\n"
                    f"压缩规则：{SUMMARY_PROMPTS[section.content_type]}\n"
                    f"来源：{json.dumps(section.source_refs, ensure_ascii=False)}\n"
                    f"分块：{index}\n原文：\n{chunk}"
                ),
                schema=ContextSummaryResult,
            )
            partials.append(result.summary)
        summary = "\n".join(partials)
        if estimate_tokens(summary) > chunk_budget and len(partials) > 1:
            result = await self.client.complete_json(
                system="你是任务上下文压缩器。不得引入输入中不存在的事实。",
                prompt=(
                    f"内容类型：{section.content_type}\n"
                    f"压缩规则：{SUMMARY_PROMPTS[section.content_type]}\n"
                    f"请合并以下分块摘要并保留来源：\n{summary}"
                ),
                schema=ContextSummaryResult,
            )
            summary = result.summary
        self.db.add(
            ContextSummaryCache(
                project_id=self.project.id,
                content_type=section.content_type,
                source_fingerprint=source_fingerprint,
                prompt_version="v1",
                source_refs=section.source_refs,
                summary=summary,
                token_estimate=estimate_tokens(summary),
            )
        )
        self.db.flush()
        return summary

    async def assemble(
        self,
        *,
        task: str,
        sections: list[ContextSection],
        fixed_prompt_tokens: int = 0,
    ) -> str:
        available = self.input_budget - fixed_prompt_tokens
        if available < 1024:
            raise ValueError("固定提示词已占满模型上下文，无法装配项目上下文")
        ordered = sorted(sections, key=lambda item: (-item.priority, item.name))
        prepared: list[dict[str, Any]] = []
        remaining = available
        for section in ordered:
            text = _serialize(section.content)
            tokens = estimate_tokens(text)
            if tokens > max(512, remaining):
                text = await self._summarize(section, text)
                tokens = estimate_tokens(text)
            if tokens > remaining:
                text = await self._summarize(
                    section,
                    "\n".join(_chunks(text, max(256, remaining // 2))),
                )
                tokens = estimate_tokens(text)
            if tokens > remaining:
                raise ValueError(
                    f"上下文 {section.name} 压缩后仍超过预算，已停止调用而非静默截断"
                )
            prepared.append(
                {
                    "type": section.content_type,
                    "name": section.name,
                    "source_refs": section.source_refs,
                    "content": text,
                    "token_estimate": tokens,
                }
            )
            remaining -= tokens
        return json.dumps(
            {
                "task": task,
                "language": ui_language_name(),
                "sections": prepared,
                "token_budget": available,
                "token_estimate": available - remaining,
            },
            ensure_ascii=False,
        )
