# 表格 Claw

## 使用

安装

```
curl -LsSf https://astral.sh/uv/install.sh | sh
```

创建环境并安装核心依赖

```
uv venv --python 3.11
source .venv/bin/activate
uv pip install -e .
```

## 工程目录

```
excel-claw/
├── README.md
├── pyproject.toml                  # 依赖与工具配置（ruff/mypy/pytest）
├── .env
├── .gitignore
├── configs/
│   ├── default.yaml                # 全局配置（模型、超时、限制）
│   ├── llm.yaml                    # 模型供应商与参数
│   └── prompts/
│       ├── planner.yaml            # 规划 Prompt
├── src/
│   └── table_agent/
│       ├── main.py                 # 应用入口（FastAPI）
│       │
│       ├── api/                    # 对外接口层
│       │   ├── routes/
│       │   │   ├── chat.py         # 对话式问答
│       │   │   ├── excel.py       # 表格上传/管理
│       │   │   └── sessions.py     # 会话管理
│       │   ├── schemas/            # Pydantic 请求/响应模型
│       │
│       ├── core/                   # 基础设施
│       │   ├── config.py           # 配置加载（YAML + env）
│       │   ├── logging.py
│       │
│       ├── agents/                 # ★ Agent 编排层
│       │   ├── base.py             # BaseAgent 抽象
│       │   ├── table_agent.py      # 主 Agent：循环/决策
│       │   ├── planner.py          # 任务分解（可选）
│       │   └── state.py            # Agent 运行状态机
│       │
│       ├── llm/                    # ★ LLM 抽象层
│       │   ├── client.py           # 统一调用接口
│       │   └── prompt_loader.py    # 从 configs/prompts 加载
│       │
│       ├── tools/                  # ★ 工具层（Function Calling）
│       │   ├── base.py             # Tool 协议 + 参数 Schema
│       │   ├── registry.py         # 注册与发现
│       │   ├── excel_ops.py        # filter/sort/group/join/agg
│       │   ├── schema_tool.py      # 表结构与样本查询
│       │   ├── sql_tool.py         # DuckDB/SQL 查询
│       │   ├── code_executor.py    # Python 代码执行工具
│       │
│       ├── parsers/                # 表格解析与 Schema 推断
│       │   ├── excel.py
│       │   ├── csv.py
│       │   └── normalizer.py       # 表头/空值/编码清洗
│       │
│       ├── session/                # 会话与记忆
│       │   ├── manager.py          # 会话生命周期
│       │   ├── memory.py           # 短期对话 + 表格上下文
│       │   └── store.py            # Redis / SQLite 持久化
│       │
│       ├── services/               # 业务服务层
│       │   ├── table_service.py    # 表格 CRUD、版本
│       │   └── query_service.py    # 编排 tools 完成任务
│       │
│       ├── models/                 # 领域模型
│       │   ├── message.py
│       │   └── task.py
│       │
│       └── utils/
│           ├── tokenizer.py        # token 计数与截断
│           └── dataframe.py        # pandas 辅助

```
