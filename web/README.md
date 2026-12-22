# 表格 Claw Web

## 启动

先按 `server/README.md` 启动后端，并确认服务监听在 `127.0.0.1:8000`。前端开发服务器会将 `/api` 和 `/health` 请求代理到该地址。

```sh
npm install
npm run dev
```

在浏览器打开 Vite 输出的本地地址即可开始对话。按 Enter 发送，Shift+Enter 换行；`⌘ K`（Windows/Linux 使用 Ctrl+K）新建对话。

## 构建

```sh
npm run build
npm run preview
```
