import json
import re
from typing import TypeVar

import httpx
from json_repair import repair_json
from pydantic import BaseModel, ValidationError

from app.models import ProviderConfig
from app.secrets import get_api_key

SchemaT = TypeVar("SchemaT", bound=BaseModel)


class ModelConfigurationError(RuntimeError):
    pass


class ModelResponseError(RuntimeError):
    pass


def estimate_tokens(value: str) -> int:
    return max(1, (len(value.encode("utf-8")) + 3) // 4)


def extract_json(text: str) -> dict:
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = re.sub(r"^```(?:json)?\s*", "", stripped)
        stripped = re.sub(r"\s*```$", "", stripped)
    try:
        value = json.loads(stripped)
    except json.JSONDecodeError:
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start < 0 or end <= start:
            raise ModelResponseError("模型响应中未包含 JSON 对象") from None
        body = stripped[start : end + 1]
        try:
            value = json.loads(body)
        except json.JSONDecodeError:
            try:
                repaired = repair_json(body)
                value = json.loads(repaired)
            except json.JSONDecodeError:
                # repair_json may have produced an array; wrap as object and retry
                try:
                    repaired = repair_json('{"data":' + body + "}")
                    value = json.loads(repaired)
                    if isinstance(value, dict) and "data" in value:
                        value = value["data"]
                except Exception as exc:
                    raise ModelResponseError(f"模型返回了无效 JSON：{exc}") from exc
    # If the result is a list, try to extract the first dict element
    if isinstance(value, list):
        dict_items = [item for item in value if isinstance(item, dict)]
        if dict_items:
            value = dict_items[0]
    if not isinstance(value, dict):
        raise ModelResponseError("模型响应必须是 JSON 对象")
    _sanitize_files(value)
    return value


def _sanitize_files(value: dict) -> None:
    """Remove malformed entries that the LLM may have leaked into the
    ``files`` array: non-dict values and dicts missing a valid ``path``."""
    files = value.get("files")
    if isinstance(files, list):
        value["files"] = [
            f
            for f in files
            if isinstance(f, dict) and isinstance(f.get("path"), str) and f["path"].strip()
        ]


class OpenAICompatibleClient:
    def __init__(self, provider: ProviderConfig) -> None:
        api_key = get_api_key(provider.secret_ref)
        if not api_key:
            raise ModelConfigurationError("API Key 不可用，请重新保存模型配置")
        self.base_url = provider.base_url.rstrip("/")
        self.model = provider.model_name
        self.api_key = api_key
        self.context_window_tokens = provider.context_window_tokens
        self.output_reserve_tokens = provider.output_reserve_tokens

    async def complete_json(
        self,
        *,
        system: str,
        prompt: str,
        schema: type[SchemaT],
        retries: int = 3,
    ) -> SchemaT:
        schema_json = json.dumps(schema.model_json_schema(), ensure_ascii=False)
        messages = [
            {
                "role": "system",
                "content": (
                    f"{system}\nReturn only one JSON object matching this JSON Schema:\n"
                    f"{schema_json}"
                ),
            },
            {"role": "user", "content": prompt},
        ]
        input_tokens = sum(estimate_tokens(str(item["content"])) for item in messages)
        input_budget = self.context_window_tokens - self.output_reserve_tokens
        if input_tokens > input_budget:
            raise ModelConfigurationError(
                "模型输入上下文超过预算："
                f"{input_tokens} > {input_budget} tokens；"
                "请先通过任务上下文装配器压缩相关项目上下文"
            )
        last_error = ""
        async with httpx.AsyncClient(timeout=120) as client:
            for attempt in range(retries + 1):
                if attempt:
                    messages.append(
                        {
                            "role": "user",
                            "content": (
                                f"Your previous response was rejected. "
                                f"Error: {last_error}\n"
                                "Fix the issue and return ONLY valid JSON matching "
                                "the schema. Do not include explanations or markdown."
                            ),
                        }
                    )
                current_tokens = sum(
                    estimate_tokens(str(item["content"])) for item in messages
                )
                if current_tokens > input_budget:
                    raise ModelConfigurationError(
                        "模型重试上下文超过预算："
                        f"{current_tokens} > {input_budget} tokens；"
                        "已停止重试，避免静默丢失项目上下文"
                    )
                response = await client.post(
                    f"{self.base_url}/chat/completions",
                    headers={
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": self.model,
                        "messages": messages,
                        "temperature": 0.2,
                    },
                )
                response.raise_for_status()
                payload = response.json()
                content = ""
                try:
                    content = payload["choices"][0]["message"]["content"]
                    parsed = extract_json(content)
                    return schema.model_validate(parsed)
                except (KeyError, TypeError, ValidationError, ModelResponseError) as exc:
                    last_error = str(exc)
                    messages.append({"role": "assistant", "content": str(content)})
        raise ModelResponseError(last_error or "模型未返回有效响应")

    async def complete_text(
        self,
        *,
        system: str,
        prompt: str,
        max_tokens: int = 4096,
    ) -> str:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        ]
        async with httpx.AsyncClient(timeout=120) as client:
            response = await client.post(
                f"{self.base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "messages": messages,
                    "temperature": 0.2,
                    "max_tokens": max_tokens,
                },
            )
            response.raise_for_status()
            payload = response.json()
            return payload["choices"][0]["message"]["content"]
