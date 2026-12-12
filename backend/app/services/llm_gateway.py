"""统一大模型网关：兼容外部 OpenAI 协议 API 与本地 Ollama/LM Studio/vLLM，支持 JSON 强校验重试与可选隐私脱敏。"""

from __future__ import annotations

import json
import re
import time
from typing import Any, TypeVar

from openai import AsyncOpenAI
from pydantic import BaseModel, ValidationError

from app.config import PROMPTS_DIR
from app.database import DEFAULT_LLM_CONFIG, db_session, get_setting
from app.services.security import decrypt_secret

T = TypeVar("T", bound=BaseModel)


class Desensitizer:
    """可逆敏感字段脱敏器（银行账号、身份证号、手机号），仅在外部 API 且开启开关时生效。"""

    _PATTERNS: list[tuple[str, re.Pattern[str]]] = [
        ("ID", re.compile(r"\b[1-9]\d{5}(?:19|20)\d{2}(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])\d{3}[\dXx]\b")),
        ("BANK", re.compile(r"(?<!\d)(?:\d{4}[ -]?){3,5}\d{3,4}(?!\d)")),
        ("PHONE", re.compile(r"(?<!\d)1[3-9]\d{9}(?!\d)")),
    ]

    def __init__(self) -> None:
        self._forward: dict[str, str] = {}
        self._reverse: dict[str, str] = {}
        self._counters: dict[str, int] = {"ID": 0, "BANK": 0, "PHONE": 0}

    def mask_text(self, text: str) -> str:
        masked = text
        for label, pat in self._PATTERNS:
            def _repl(match: re.Match[str], _label: str = label) -> str:
                raw = match.group(0)
                digits_only = re.sub(r"\D", "", raw)
                # 避免把短编号/金额/日期误当作银行账号
                if _label == "BANK" and not (15 <= len(digits_only) <= 22):
                    return raw
                if raw in self._forward:
                    return self._forward[raw]
                self._counters[_label] += 1
                token = f"[{_label}_{self._counters[_label]}]"
                self._forward[raw] = token
                self._reverse[token] = raw
                return token

            masked = pat.sub(_repl, masked)
        return masked

    def restore_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            out = obj
            for token, raw in self._reverse.items():
                out = out.replace(token, raw)
            return out
        if isinstance(obj, list):
            return [self.restore_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.restore_obj(v) for k, v in obj.items()}
        return obj


def extract_json_text(raw: str) -> str:
    """从大模型回复中提取纯 JSON 文本（自动剥离思考过程 <think> 标签和 Markdown 代码块）。"""
    cleaned = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()

    fence_match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", cleaned, flags=re.IGNORECASE)
    if fence_match:
        return fence_match.group(1).strip()

    first_brace = cleaned.find("{")
    first_bracket = cleaned.find("[")
    starts = [i for i in (first_brace, first_bracket) if i != -1]
    if not starts:
        return cleaned
    start = min(starts)
    open_ch = cleaned[start]
    close_ch = "}" if open_ch == "{" else "]"
    end = cleaned.rfind(close_ch)
    if end > start:
        return cleaned[start : end + 1].strip()
    return cleaned


class _PingSchema(BaseModel):
    status: str
    reply: str


class LLMGateway:
    """统一 OpenAI-Compatible 大模型客户端。"""

    def load_config(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        with db_session() as conn:
            cfg = get_setting(conn, "llm_config", DEFAULT_LLM_CONFIG)
        resolved = {
            "mode": cfg.get("mode", "api"),
            "base_url": cfg.get("base_url", DEFAULT_LLM_CONFIG["base_url"]),
            "model": cfg.get("model", DEFAULT_LLM_CONFIG["model"]),
            "api_key": decrypt_secret(cfg.get("api_key_enc", "")),
            "temperature": float(cfg.get("temperature", 0.1)),
            "timeout_sec": int(cfg.get("timeout_sec", 90)),
            "mask_pii": bool(cfg.get("mask_pii", False)),
        }
        if override:
            for k, v in override.items():
                if v is not None:
                    resolved[k] = v
        return resolved

    def _build_client(self, cfg: dict[str, Any]) -> AsyncOpenAI:
        api_key = cfg["api_key"] or ("ollama" if cfg["mode"] == "local" else "")
        if not api_key and cfg["mode"] == "api":
            raise ValueError("尚未配置外部大模型 API Key，请先在「系统设置 -> 大模型配置」中填写")
        return AsyncOpenAI(
            base_url=cfg["base_url"].rstrip("/"),
            api_key=api_key,
            timeout=float(cfg["timeout_sec"]),
        )

    def render_prompt(self, prompt_name: str, variables: dict[str, Any]) -> str:
        prompt_path = PROMPTS_DIR / f"{prompt_name}.md"
        if not prompt_path.exists():
            raise FileNotFoundError(f"Prompt 模板文件不存在：{prompt_path}")
        template = prompt_path.read_text(encoding="utf-8")
        rendered = template
        for k, v in variables.items():
            rendered = rendered.replace(f"{{{{{k}}}}}", str(v))
        return rendered

    async def _raw_chat(
        self,
        client: AsyncOpenAI,
        model: str,
        messages: list[dict[str, str]],
        temperature: float,
        want_json: bool = True,
    ) -> str:
        kwargs: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": temperature,
        }
        if want_json:
            kwargs["response_format"] = {"type": "json_object"}
        try:
            resp = await client.chat.completions.create(**kwargs)
        except Exception as exc:
            # 某些本地模型或兼容接口不支持 response_format，降级为纯文本 JSON 提示
            if want_json and ("response_format" in str(exc).lower() or "400" in str(exc)):
                kwargs.pop("response_format", None)
                resp = await client.chat.completions.create(**kwargs)
            else:
                raise
        return (resp.choices[0].message.content or "").strip()

    async def invoke_structured(
        self,
        *,
        schema_cls: type[T],
        system_prompt: str,
        user_prompt: str,
        max_retries: int = 2,
        config_override: dict[str, Any] | None = None,
    ) -> T:
        cfg = self.load_config(config_override)
        client = self._build_client(cfg)
        desensitizer: Desensitizer | None = None

        effective_user_prompt = user_prompt
        if cfg["mode"] == "api" and cfg["mask_pii"]:
            desensitizer = Desensitizer()
            effective_user_prompt = desensitizer.mask_text(user_prompt)

        schema_json = json.dumps(schema_cls.model_json_schema(), ensure_ascii=False)
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    f"{system_prompt}\n\n"
                    f"你必须严格输出合法 JSON 对象，不得包含多余解释文本，字段必须符合以下 JSON Schema：\n"
                    f"{schema_json}"
                ),
            },
            {"role": "user", "content": effective_user_prompt},
        ]

        last_error = ""
        for attempt in range(max_retries + 1):
            raw = await self._raw_chat(
                client=client,
                model=cfg["model"],
                messages=messages,
                temperature=cfg["temperature"],
                want_json=True,
            )
            json_text = extract_json_text(raw)
            try:
                parsed_dict = json.loads(json_text)
                if desensitizer is not None:
                    parsed_dict = desensitizer.restore_obj(parsed_dict)
                return schema_cls.model_validate(parsed_dict)
            except (json.JSONDecodeError, ValidationError) as exc:
                last_error = str(exc)
                if attempt >= max_retries:
                    break
                messages.append({"role": "assistant", "content": raw})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"上一次返回的 JSON 校验失败，请修复并仅输出合法 JSON：\n{last_error}"
                        ),
                    }
                )

        raise ValueError(f"大模型结构化输出校验失败（已重试 {max_retries} 次）：{last_error}")

    async def test_connection(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self.load_config(override)
        start = time.perf_counter()
        try:
            res = await self.invoke_structured(
                schema_cls=_PingSchema,
                system_prompt="你是本地合同管理系统的连通性测试助手。",
                user_prompt='请返回 JSON：{"status": "ok", "reply": "模型连通正常"}',
                max_retries=1,
                config_override=override,
            )
            latency_ms = int((time.perf_counter() - start) * 1000)
            return {
                "ok": True,
                "latency_ms": latency_ms,
                "model": cfg["model"],
                "message": "模型连通性及 JSON 结构化输出测试通过",
                "sample_reply": res.reply,
            }
        except Exception as exc:
            latency_ms = int((time.perf_counter() - start) * 1000)
            return {
                "ok": False,
                "latency_ms": latency_ms,
                "model": cfg["model"],
                "message": f"连接失败：{exc}",
                "sample_reply": "",
            }


llm_gateway = LLMGateway()
