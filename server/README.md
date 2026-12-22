# 表格 Claw Server

## 启动

激活虚拟环境

```
source .venv/bin/activate
```

安装依赖

```
python3 -m pip install -r requirements.txt
```

启动1

```
python3 -m fastapi dev app/main.py
```

启动2

```
python3 -m uvicorn app.main:app --reload --port 8000
```
