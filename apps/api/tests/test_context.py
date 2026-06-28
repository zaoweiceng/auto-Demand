import asyncio

from app.models import ContextSummaryCache, Project, ProviderConfig
from app.services.context import ContextSection, ContextSummaryResult, TaskContextAssembler


class FakeSummaryClient:
    def __init__(self) -> None:
        self.calls = 0

    async def complete_json(self, **kwargs):
        self.calls += 1
        return ContextSummaryResult(
            summary="保留接口 ID、签名、失败根因和来源。",
            source_refs=["src/large.py:1"],
        )


def test_context_assembler_compresses_and_reuses_cached_summary(db, tmp_path):
    project = Project(
        name="Context",
        slug="context",
        goal="Compress relevant context",
        path=str(tmp_path),
        kind="existing",
    )
    provider = ProviderConfig(
        name="Test",
        base_url="https://example.invalid/v1",
        model_name="test",
        context_window_tokens=5000,
        output_reserve_tokens=1000,
    )
    db.add_all([project, provider])
    db.commit()
    client = FakeSummaryClient()
    section = ContextSection(
        "code",
        "大型代码",
        "def important():\n" + ("    return 'value'\n" * 3000),
        ["src/large.py:1"],
        100,
    )

    first = asyncio.run(
        TaskContextAssembler(db, project, provider, client=client).assemble(
            task="实现当前组件",
            sections=[section],
            fixed_prompt_tokens=500,
        )
    )
    first_calls = client.calls
    db.commit()
    second = asyncio.run(
        TaskContextAssembler(db, project, provider, client=client).assemble(
            task="实现当前组件",
            sections=[section],
            fixed_prompt_tokens=500,
        )
    )

    assert "保留接口 ID" in first
    assert first == second
    assert client.calls == first_calls
    assert db.query(ContextSummaryCache).count() == 1
