# DeerPort (v2)

本地优先（Local-First）、支持局域网（LAN）跨设备访问、AI 原生与高度可扩展的通用知识与数字资产管理底座。

> 仓库演进自课程项目「仓鼠盒（HamsterBox）」（`fenghouyanchengwen/hamsterbox`），原课程终版基线 `1178dfb` 已通过标签 `v1-hamsterbox` 永久归档。

## 核心特性（Phase 1）

- **本地优先 + 仅限局域网跨端访问**：默认监听 `127.0.0.1`，可显式开启受信任局域网（LAN）绑定与私网白名单，禁止暴露至公网；配合单一口令登录（HttpOnly Session Cookie）与分权 API Token。
- **通用节点与双链模型（SQLite SSOT + FTS5）**：支持自定义 `NodeTypeSchema` 动态属性校验、Markdown 正文 `[[wiki-link]]` 自动双链同步、显式类型化关系、标签分类与全文搜索。
- **双轨媒体存储与流式预览**：支持宿主机白名单根目录原位索引（`linked`）与网页/移动端上传托管去重（`managed` Vault）、RFC 7233 HTTP Range 音视频流式播放、可选本机系统程序打开，以及物理删除二次确认与安全回收站。
- **读写一体化 MCP + 暂存收件箱安全边界**：基于官方 MCP Python SDK 同时支持 `Streamable HTTP`（局域网）与 `stdio`（本机）；AI 默认写入 `inbox` 草稿与 `Proposal` 待审提案，支持受信任 Token 直写与 `AuditLog` 回滚；物理删除硬红线严禁 AI 绕过。
- **混合分层插件内核**：声明式 `manifest.json`、Python Capability SDK、异步事件总线与内置参考插件 `local_media_kit`（本地目录扫描 + 基础媒体元数据/缩略图提取）。
- **React + TypeScript + Tailwind + PWA 前端**：支持桌面端与移动端自适应布局、节点工作台、在线媒体预览与上传、收件箱 Diff 审批与回滚、插件与 Token 设置中心。

## 架构文档

详见 [docs/architecture.md](docs/architecture.md)。

## 本地开发与启动

### 1. 后端

```powershell
cd backend
python -m pip install -e ".[dev]"
alembic upgrade head
deerport serve --host 127.0.0.1 --port 8000
```

或使用 `deploy/start-local.ps1` 一键启动本地服务。

### 2. 前端

```powershell
cd frontend
npm install
npm run dev
```

生产构建（构建后可由后端单端口直接托管）：

```powershell
cd frontend
npm run build
```

### 3. 本地 stdio MCP Server

```powershell
deerport mcp-stdio
```

## 测试与检查

```powershell
# 后端测试与代码检查
cd backend
pytest -q
ruff check src tests

# 前端类型检查、单元测试与生产构建
cd frontend
npm run typecheck
npm test
npm run build
```

## 里程碑验收与审阅规则

- **当前状态**：Phase 1 已完成核心交付、安全边界修复与自动化回归验证，正式验收通过。
- **审阅分级准入规则**：本项目在引入外部审阅模型或人工评审时，**仅 P0 / P1 级缺陷**（影响程序正常运行、数据覆盖/泄露、本地文件误删或越权安全问题）阻断里程碑验收；**审核模型给出的 P2 级建议不构成阻拦项目验收的条件**，按需纳入后续迭代优化。详见 [docs/architecture.md](docs/architecture.md#61-里程碑审阅与验收准入规则review-gate-policy)。
