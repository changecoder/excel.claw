from typing import Any

import openai
from openai import AsyncOpenAI

from table_agent.core.config import LLMConfig
from table_agent.core.exceptions import TableAgentError
from table_agent.core.logging import get_logger


logger = get_logger(__name__)


class LLMClientError(TableAgentError):
    code = "llm_error"
    http_status = 502

class LLMClient:
    def __init__(self, config: LLMConfig) -> None:
        self._config = config
        self._client: AsyncOpenAI | None = None

    # ------------------------------------------------------------------
    # 生命周期
    # ------------------------------------------------------------------
    async def startup(self) -> None:
        kwargs: dict[str, Any] = {
            "timeout": self._config.timeout_seconds,
            "max_retries": self._config.max_retries,
        }
        if self._config.api_key is not None:
            kwargs["api_key"] = self._config.api_key.get_secret_value()
        if self._config.base_url:
            kwargs["base_url"] = self._config.base_url
        self._client = AsyncOpenAI(**kwargs)
        logger.info(
            "openai client ready: model=%s base_url=%s",
            self._config.model,
            self._config.base_url or "default",
        )

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.close()
            self._client = None

    async def chat(
        self,
        *,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """调用 OpenAI Chat Completions。

        入参：
            messages: OpenAI 消息数组（system / user / assistant / tool）
            tools:    OpenAI function calling 格式的工具列表；None 或空列表表示本次不允许调用工具
            temperature / max_tokens: 覆盖配置中的默认值，None 时用 config 里的值

        返回：
            {
                "content":    str | None,          # 文本内容；模型纯调工具时为 None
                "reasoning":  str | None,          # 推理内容；模型不返回则为 None
                "tool_calls": [
                    {
                        "id": str,
                        "function": {
                            "name": str,
                            "arguments": str,      # JSON 字符串，由 TableAgent 解析
                        },
                    },
                    ...
                ],
                "finish_reason": str | None,       # "stop" | "tool_calls" | "length" | ...
            }

        异常：
            LLMClientError：API 错误、认证失败、网络超时、响应异常
        """
        if self._client is None:
            raise LLMClientError(
                "LLMClient not started; call startup() first",
                code="llm_not_started",
            )

        request: dict[str, Any] = {
            "model": self._config.model,
            "messages": messages,
            "temperature": (
                self._config.temperature if temperature is None else temperature
            ),
            "max_tokens": (
                self._config.max_tokens if max_tokens is None else max_tokens
            ),
        }
        # 只有 tools 非空时才传给 API；传空列表会触发 400
        if tools:
            request["tools"] = tools
            request["tool_choice"] = "auto"

        try:
            response = await self._client.chat.completions.create(**request)
        except openai.APIError as exc:
            # APIError 覆盖：AuthenticationError / RateLimitError / BadRequestError /
            # APIConnectionError / APITimeoutError / InternalServerError
            logger.warning(
                "openai API error: %s (status=%s)",
                exc,
                getattr(exc, "status_code", None),
            )
            raise LLMClientError(f"OpenAI API error: {exc}") from exc
        except Exception as exc:
            logger.exception("unexpected openai error")
            raise LLMClientError(f"unexpected LLM error: {exc}") from exc

        return self._parse_response(response)

    def _parse_response(self, response: Any) -> dict[str, Any]:
        """把 ChatCompletion 转为 chat() 契约的 dict。"""
        if not response.choices:
            logger.warning("openai response has no choices")
            return {
                "content": None,
                "reasoning": None,
                "tool_calls": [],
                "finish_reason": None,
            }

        choice = response.choices[0]
        message = choice.message

        tool_calls: list[dict[str, Any]] = []
        for tc in message.tool_calls or []:
            tool_calls.append({
                "id": tc.id,
                "function": {
                    "name": tc.function.name,
                    "arguments": tc.function.arguments,
                },
            })

        return {
            "content": message.content,
            "reasoning": self._extract_reasoning(message),
            "tool_calls": tool_calls,
            "finish_reason": choice.finish_reason,
        }

    @classmethod
    def from_config(cls, config: LLMConfig) -> "LLMClient":
        return cls(config)
    
    @staticmethod
    def _extract_reasoning(message: Any) -> str | None:
        """兼容不同模型暴露推理内容的方式。"""
        reasoning = getattr(message, "reasoning", None)
        if isinstance(reasoning, str) and reasoning:
            return reasoning

        extra = getattr(message, "model_extra", None) or {}
        rc = extra.get("reasoning_content")
        if isinstance(rc, str) and rc:
            return rc
        return None