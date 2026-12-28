from collections.abc import AsyncIterator
from dataclasses import dataclass
import json
import time
from typing import Any
import uuid

from table_agent.agents.emitter import EventEmitter
from table_agent.core.config import AgentConfig
from table_agent.core.exceptions import TableAgentError
from table_agent.core.logging import get_logger
from table_agent.llm.client import LLMClient
from table_agent.llm.prompt_loader import PromptLoader
from table_agent.session.base import Message
from table_agent.session.manager import SessionManager
from table_agent.tools.registry import ToolRegistry
from table_agent.agents.events import Event, done_event, error_event, final_event, start_event, table_event, thinking_event, token_event, tool_call_event, tool_result_event

logger = get_logger(__name__)

# 历史消息最多保留条数，控制 token 用量
_MAX_HISTORY_MESSAGES = 20

# 降级发射 token 时的分块大小（LLM 未流式返回时使用）
_TOKEN_CHUNK_SIZE = 8

@dataclass
class ToolCall:
    id: str | None
    name: str
    arguments: dict[str, Any]


@dataclass
class LLMResponse:
    content: str | None
    reasoning: str | None
    tool_calls: list[ToolCall]

class TableAgent:
    """Excel Agent"""

    def __init__(
        self,
        *,
        llm: LLMClient,
        tools: ToolRegistry,
        config: AgentConfig,
        session_manager: SessionManager,
        prompt_loader: PromptLoader,
        system_prompt_name: str,
    ) -> None:
        self._llm = llm
        self._tools = tools
        self._config = config
        self._sessions = session_manager
        self._prompt_loader = prompt_loader

        meta = prompt_loader.get_meta(system_prompt_name)
        self._system_prompt_text = meta.template
        logger.info(
            "loaded system prompt: name=%s version=%d chars=%d",
            meta.name, meta.version, len(meta.template),
        )

    # ---------------------------
    # 流式入口：ReAct 循环 + 事件发射
    # ---------------------------

    async def astream_events(
            self, *, session_id: str, question: str
        ) -> AsyncIterator[Event]:
            emitter = EventEmitter()

            try:
                # --- 1. 启动事件 ---
                yield emitter.emit(start_event(session_id, question))

                # --- 2. 加载会话历史 + 持久化用户消息 ---
                history = await self._sessions.get_messages(session_id)
                messages = self._build_messages(history, question)
                await self._sessions.add_message(
                    session_id, Message(role="user", content=question)
                )

                # --- 3. ReAct 主循环 ---
                final_answer: str | None = None

                for iteration in range(self._config.agent.max_iterations):
                    is_last_iteration = iteration == self._config.agent.max_iterations - 1
                    # 最后一次迭代禁用工具，强制模型输出文本
                    tool_schemas: list[dict[str, Any]] | None = None
                    if not is_last_iteration:
                        schemas = self._tools.schemas()
                        if schemas:
                            tool_schemas = schemas

                    # 3.1 Reasoning：调用 LLM
                    response = await self._call_llm_safe(
                        messages, tool_schemas, emitter
                    )

                    if response is None:  
                        # LLM 调用失败已发 error 事件
                        yield emitter.emit(done_event())
                        return

                    # 3.2 发射 thinking
                    if response.reasoning:
                        yield emitter.emit(thinking_event(response.reasoning))

                    # 3.3 无工具调用 → 最终答案
                    if not response.tool_calls:
                        final_answer = (response.content or "").strip()
                        # 降级发射：完整答案切片成 token 事件
                        for chunk in self._chunk_text(final_answer):
                            yield emitter.emit(token_event(chunk))
                        break

                    # 3.4 Acting + Observation：执行工具并回写消息
                    # assistant 消息必须包含 tool_calls，否则后续 tool 消息在 OpenAI 协议下无效
                    messages.append(self._assistant_tool_call_message(response))

                    async for event in self._execute_tool_calls(
                        response.tool_calls, messages, emitter, session_id
                    ):
                        yield event

                # --- 4. 收尾 ---
                if final_answer is None:
                    final_answer = "已达到最大推理步数，无法给出完整回答。"
                    logger.warning(
                        "agent hit max_iterations=%d for session=%s",
                        self._config.max_iterations,
                        session_id,
                    )
                    yield emitter.emit(token_event(final_answer))

                # final 是权威答案；持久化 assistant 消息
                yield emitter.emit(final_event(final_answer))
                await self._sessions.add_message(
                    session_id, Message(role="assistant", content=final_answer)
                )
                yield emitter.emit(done_event())

            except TableAgentError as exc:
                logger.warning(
                    "domain error in agent stream, session=%s, code=%s: %s",
                    session_id, exc.code, exc,
                )
                yield emitter.emit(error_event(exc.code, str(exc)))
                yield emitter.emit(done_event())
            except Exception:
                logger.exception("unexpected error in agent stream, session=%s", session_id)
                yield emitter.emit(error_event("internal_error", "内部错误"))
                yield emitter.emit(done_event())

    # ------------------------------------------------------------------
    # 工具执行：逐个调用 + 事件发射 + 结果回写
    # ------------------------------------------------------------------
    async def _execute_tool_calls(
        self,
        tool_calls: list[ToolCall],
        messages: list[dict[str, Any]],
        emitter: EventEmitter,
        session_id: str,
    ) -> AsyncIterator[Event]:
        """执行一批工具调用，逐个发射事件并回写 tool 消息到 messages。"""
        for tc in tool_calls:
            # 发射 tool_call 事件
            yield emitter.emit(tool_call_event(tc.name, tc.arguments, tc.id))

            # 执行工具（捕获异常，不中断循环）
            start = time.monotonic()
            ok = True
            error_msg: str | None = None
            result: Any = None
            try:
                result = await self._tools.execute(
                    tc.name, tc.arguments, session_id=session_id
                )
            except TableAgentError as exc:
                ok = False
                error_msg = f"{exc.code}: {exc}"
                logger.warning("tool %s domain error: %s", tc.name, exc)
            except Exception as exc:
                ok = False
                error_msg = str(exc)
                logger.warning("tool %s failed: %s", tc.name, exc, exc_info=True)
            elapsed_ms = int((time.monotonic() - start) * 1000)

            # 发射 tool_result 事件（成功或失败都发）
            yield emitter.emit(
                tool_result_event(
                    tc.id,
                    tc.name,
                    ok,
                    result=self._summarize_result(result),
                    error=error_msg,
                    elapsed_ms=elapsed_ms,
                )
            )

            # 从结果中提取表格数据，单独发 table 事件
            if ok:
                table_event_obj = self._extract_table_event(result, emitter)
                if table_event_obj is not None:
                    yield table_event_obj

            # 回写 tool 消息到 messages，供下一轮 LLM 观察
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tc.id,
                    "content": json.dumps(
                        result if ok else {"error": error_msg},
                        ensure_ascii=False,
                        default=str,
                    ),
                }
            )
   
    # ------------------------------------------------------------------
    # 消息构造
    # ------------------------------------------------------------------
    def _build_messages(
        self, history: list[Message], question: str
    ) -> list[dict[str, Any]]:
        """把会话历史 + 当前问题转为 OpenAI 兼容的消息列表。"""
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._system_prompt()}
        ]
        # 只保留最近的 user/assistant 对话，不保留工具调用细节
        recent = history[-_MAX_HISTORY_MESSAGES:]
        for msg in recent:
            if msg.role in ("user", "assistant"):
                messages.append({"role": msg.role, "content": msg.content})
        messages.append({"role": "user", "content": question})
        return messages

    # ------------------------------------------------------------------
    # LLM 调用：错误隔离 + 响应规范化
    # ------------------------------------------------------------------
    async def _call_llm_safe(
        self,
        messages: list[dict[str, Any]],
        tool_schemas: list[dict[str, Any]] | None,
        emitter: EventEmitter,
    ) -> LLMResponse | None:
            """调用 LLM；失败时发出 error 事件并返回 None。"""
            try:
                raw = await self._llm.chat(
                    messages=messages,
                    tools=tool_schemas,
                    temperature=self._config.llm.temperature,
                    max_tokens=self._config.llm.max_tokens,
                )
            except TableAgentError as exc:
                logger.warning("LLM domain error: %s", exc)
                emitter.emit(error_event(exc.code, str(exc)))  # 注意：这里不是 yield，调用方统一处理
                return None
            except Exception as exc:
                logger.exception("LLM call failed")
                emitter.emit(error_event("llm_error", f"LLM 调用失败: {exc}"))
                return None

            return self._normalize_llm_response(raw)

    # ------------------------------------------------------------------
    # 响应规范化
    # ------------------------------------------------------------------
    def _normalize_llm_response(self, raw: dict[str, Any]) -> LLMResponse:
        """将 LLMClient.chat 的原始 dict 规范化为 LLMResponse。"""
        tool_calls: list[ToolCall] = []
        for idx, tc in enumerate(raw.get("tool_calls") or []):
            fn = tc.get("function") or {}
            args_raw = fn.get("arguments", {})
            if isinstance(args_raw, str):
                try:
                    args = json.loads(args_raw) if args_raw else {}
                except json.JSONDecodeError as exc:
                    logger.warning("invalid tool arguments JSON: %s", exc)
                    args = {"_raw": args_raw, "_parse_error": str(exc)}
            elif isinstance(args_raw, dict):
                args = args_raw
            else:
                args = {}

            tool_calls.append(
                ToolCall(
                    id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                    name=fn.get("name", "unknown"),
                    arguments=args,
                )
            )

        return LLMResponse(
            content=raw.get("content"),
            reasoning=raw.get("reasoning"),
            tool_calls=tool_calls,
        )
    
    def _system_prompt(self) -> str:
        return self._system_prompt_text

    def _assistant_tool_call_message(self, response: LLMResponse) -> dict[str, Any]:
        """构造带 tool_calls 的 assistant 消息。"""
        return {
            "role": "assistant",
            "content": response.content or "",
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments, ensure_ascii=False),
                    },
                }
                for tc in response.tool_calls
            ],
        }

    # ------------------------------------------------------------------
    # 表格数据提取
    # ------------------------------------------------------------------
    def _extract_table_event(
        self, result: Any, emitter: EventEmitter
    ) -> Event | None:
        """从工具结果中识别表格数据并构造 table 事件。

        约定：工具返回 dict 且包含 "table" 键（pandas DataFrame），即视为表格结果。
        """
        if not isinstance(result, dict):
            return None
        df = result.get("table")
        if df is None:
            return None
        try:
            records = df.to_dict(orient="records")
            schema = {str(col): str(dtype) for col, dtype in df.dtypes.items()}
        except Exception as exc:
            logger.warning("failed to serialize table: %s", exc)
            return None
        return emitter.emit(table_event(records, schema))

    # ------------------------------------------------------------------
    # 工具结果摘要（用于 tool_result 事件，避免事件过大）
    # ------------------------------------------------------------------
    @staticmethod
    def _summarize_result(result: Any) -> Any:
        """对工具结果做轻量摘要。

        - DataFrame 不直接放入事件，返回 shape + columns
        - dict 保留小字段；大字段截断
        - 其他类型直接返回（str/int/list 等）
        """
        if result is None:
            return None
        # DataFrame 检测（不 import pandas，按鸭子类型）
        if hasattr(result, "shape") and hasattr(result, "columns"):
            return {
                "_type": "DataFrame",
                "rows": int(result.shape[0]),
                "columns": [str(c) for c in result.columns],
            }
        if isinstance(result, dict):
            summary: dict[str, Any] = {}
            for k, v in result.items():
                if hasattr(v, "shape"):  # 嵌套 DataFrame
                    summary[k] = {
                        "_type": "DataFrame",
                        "rows": int(v.shape[0]),
                    }
                elif isinstance(v, (str, int, float, bool, type(None))):
                    if isinstance(v, str) and len(v) > 500:
                        summary[k] = v[:500] + "...[truncated]"
                    else:
                        summary[k] = v
                else:
                    summary[k] = f"<{type(v).__name__}>"
            return summary
        if isinstance(result, str):
            return result if len(result) <= 500 else result[:500] + "...[truncated]"
        if isinstance(result, list):
            return {
                "_type": "list",
                "length": len(result),
                "sample": result[:3],
            }
        return result

    # ------------------------------------------------------------------
    # 文本分块（降级 token 发射）
    # ------------------------------------------------------------------
    @staticmethod
    def _chunk_text(text: str, size: int = _TOKEN_CHUNK_SIZE) -> list[str]:
        """把完整文本切成小块。空文本返回空列表。"""
        if not text:
            return []
        return [text[i : i + size] for i in range(0, len(text), size)]
    