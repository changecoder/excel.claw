from typing import Dict, List

from app.services.build_initial_messages import build_initial_messages
from app.services.llm_invoke import llm_invoke
from app.services.render_system_prompt import execute_tool
from app.services.parse_response import parse_response

async def async_run_react_agent(user_query: str, history=None, max_iterations=10):
    """
    异步运行ReactAgent，处理用户查询并返回结果。
    """
    messages = build_initial_messages(user_query, history)

    for step in range(max_iterations):
        reply = await llm_invoke(messages, temperature=0.0)
        messages.append({"role": "assistant", "content": reply})

        parsed = parse_response(reply)

        if parsed["type"] == "final":
            yield {"type": "final", "text": parsed["answer"]}
            return

        if parsed["type"] == "error":
            observation = f"格式错误，请按 ReAct 格式重新输出。原始输出：{parsed['raw'][:200]}"
            yield {"type": "error", "text": observation}
        else:
            yield {"type": "thought", "text": parsed.get("thought", "")}
            action_input = {
                str(key).strip().strip('"').strip("'"): value
                for key, value in parsed["input"].items()
            }

            if parsed["action"] == "web_search" and not action_input.get("query"):
                action_input["query"] = user_query

            yield {"type": "action", "tool": parsed["action"], "input": action_input}
            observation = await execute_tool(parsed["action"], action_input)
            yield {"type": "observation", "text": observation}

        messages.append({"role": "user", "content": f"Observation: {observation}"})

    yield {"type": "error", "text": "达到最大迭代次数，未能完成。"}