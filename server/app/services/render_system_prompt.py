from app.agent.tools.web_search import web_search_func
from typing import Optional

REACT_SYSTEM_PROMPT = """你是一个能够使用工具的智能助手。

可用工具：
{tools}

严格按照以下格式输出，每次只输出一个 Thought 和一个 Action：

Thought: 你当前的推理过程
Action: 工具名称，必须是 [{tool_names}] 中的一个
Action Input: 工具参数，必须是合法的 JSON，例如 {{\\"query\\": \\"北京天气\\"}}

当你已经获得足够信息可以回答用户时，输出：
Thought: 我现在知道最终答案了
Final Answer: 你的最终回答

注意：
- Action 名称必须与工具列表完全一致，不要自由发挥
- Action Input 必须是合法 JSON，例如 {{\\"query\\": \\"北京天气\\"}}
- 不要自己编造 Observation，它由系统提供
"""

TOOLS = {
    "web_search": {
        "description": "搜索互联网获取实时信息，返回相关网页摘要",
        "func": web_search_func,          # 实际执行函数
        "params": ["query"],
        "param_schema": {
            "query": {"type": "string", "description": "搜索关键词"}
        },
    }
}

async def execute_tool(name: str, arguments: dict) -> str:
    tool = TOOLS.get(name)
    if not tool:
        return f"错误：工具 '{name}' 不存在，可用工具：{list(TOOLS.keys())}"
    try:
        result = tool["func"](**arguments)
        if hasattr(result, "__await__"):
            result = await result
        return str(result)
    except Exception as e:
        return f"工具执行错误：{e}"
    
def format_tools(tools: Optional[dict] = None) -> str:
    tools = tools or TOOLS
    lines = []
    for name, meta in tools.items():
        schema = meta.get("param_schema", {})
        param_desc = "; ".join(
            f"{k}({v['type']}): {v['description']}" for k, v in schema.items()
        )
        lines.append(f"- {name}: {meta['description']}  参数: {param_desc}")
    return "\n".join(lines)

def render_system_prompt() -> str:
    """渲染 ReAct system prompt，结果缓存，工具集变更需重启生效。"""
    return REACT_SYSTEM_PROMPT.format(
        tools=format_tools(TOOLS),
        tool_names=", ".join(TOOLS.keys()),
    )