import os

import httpx


TAVILY_URL = "https://api.tavily.com/search"
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY") or ""

async def web_search_func(query: str) -> str:
    """搜索互联网，返回标题、链接和摘要。"""
    payload = {
        "query": query[:400],          # Tavily query 长度上限
        "max_results": 5,
        "search_depth": "basic",
        "include_answer": False,
        "include_raw_content": False,
    }

    if TAVILY_API_KEY:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {TAVILY_API_KEY}",
        }
    else:
        headers = {
            "Content-Type": "application/json",
            "X-Tavily-Access-Mode": "keyless",
        }

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(TAVILY_URL, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()
    except httpx.TimeoutException:
        return "搜索超时，请稍后重试。"
    except httpx.HTTPStatusError as e:
        return f"搜索失败（HTTP {e.response.status_code}），请稍后重试。"
    except Exception as e:
        return f"搜索异常：{e}"

    results = data.get("results") or []
    if not results:
        return f'未找到关于 "{query}" 的搜索结果。'

    lines = [f'关于 "{query}" 的搜索结果：']
    for i, r in enumerate(results, 1):
        title = (r.get("title") or "").strip()
        url = (r.get("url") or "").strip()
        snippet = (r.get("content") or "").strip()[:300]
        lines.append(f"{i}. {title}\n   {url}\n   {snippet}")

    return "\n".join(lines)