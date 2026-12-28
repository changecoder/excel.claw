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

启动开发服务（`--app-dir src` 确保加载工作区源码）：

```bash
uvicorn table_agent.main:app --app-dir src --reload
```

## 表格存储与版本

上传 CSV/XLSX 时必须提供 `session_id`。服务保留原始文件名和字节内容，并将工作簿的每个工作表转换为 Parquet。每个表格按 `<session_id>/<table_id>/` 隔离：原始文件放在 `original/<原文件名>`，各工作表的 Parquet 与可下载的 Excel 工作簿放在 `versions/<8位版本号>/`。例如 `sess_x/tbl_y/versions/00000002/sales.parquet` 和 `sales.xlsx`；多工作表的 Parquet 文件以工作表名命名。CSV 作为单工作表 `Sheet1` 导入。配置了 `s3` 区块时，这些对象存入 bucket；删除 `s3` 区块时则使用 `./data/tables/` 下相同目录结构。服务启动时会从对应存储恢复表格。

S3 通过 `s3.bucket_name`、`s3.region` 和 `s3.endpoint_url` 配置。目标 bucket 必须预先创建，并允许列举、读取、写入和删除对象。凭证优先使用环境变量或 `.env` 中的 `S3__ACCESS_KEY` 与 `S3__SECRET_KEY`；未显式提供时使用 AWS SDK 默认凭证链。endpoint 可以省略协议（默认 HTTPS）。启动时会访问 bucket，凭证、权限或 endpoint 错误会导致启动失败，而不会回退到本地存储。

兼容旧版 S3 数据：若当前版本只有 Parquet 而没有对应的 `.xlsx` 对象，服务启动时会从该版本的 Parquet 重建下载用工作簿，不会修改原始文件或 Parquet 对象。

表格 API 按会话隔离：上传时传入已有 `session_id`，查询、修改、工作表操作、导出、版本查看和删除接口都必须带同一会话的 `session_id` 查询参数；`GET /api/v1/tables?session_id=...` 只返回该会话的表格。Agent 工具自动使用当前聊天会话范围，不能读取或修改其他会话的表格。会话详情和会话列表返回该会话关联的表格 ID；删除会话时也会删除其表格及版本。

通过 `PATCH /api/v1/tables/{table_id}?session_id=<session_id>` 使用 DuckDB SQL 修改数据，只允许一条 `INSERT`、`UPDATE` 或 `DELETE` 语句，表名使用 `table_id`：

```json
{"sql": "UPDATE tbl_12345678 SET status = 'done' WHERE status = 'pending'"}
```

每次成功修改都会生成新的 Parquet 版本，旧版本和原始上传文件保持不变。版本号为 8 位补零，例如 `versions/00000001/sales.parquet`。用 `GET /api/v1/tables/{table_id}/versions?session_id=...` 查看版本；删除表格会同时删除其原件和版本文件。

Agent 支持查询多个工作表、在用户明确要求时执行单条 `INSERT`、`UPDATE` 或 `DELETE`，以及创建/删除工作表。创建工作表时需提供至少一个列名；不能删除最后一个工作表。任何数据或工作表变更都会生成新的完整工作簿版本，原始上传文件和旧版本保留。通过 `GET /api/v1/tables/{table_id}/sheets?session_id=...` 查看工作表，`POST /api/v1/tables/{table_id}/sheets?session_id=...` 创建工作表，`DELETE /api/v1/tables/{table_id}/sheets/{sheet_name}?session_id=...` 删除工作表，`GET /api/v1/tables/{table_id}/export?session_id=...` 下载当前 `.xlsx` 工作簿。

## 会话存储

默认使用 SQLite 持久化会话和消息，数据库位置由 `session.sqlite_path` 配置（默认 `./data/sessions.db`）。服务重启后会话、消息顺序、时间戳与 JSON metadata 均可恢复；删除会话会级联删除其消息。将 `session.backend` 设为 `memory` 可切回仅驻留内存的后端。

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
