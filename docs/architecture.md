# DeerPort v2 架构设计与分阶段演进蓝图

| 文档属性 | 内容 |
| :--- | :--- |
| **项目名称** | DeerPort（v2） |
| **文档版本** | v1.1（本地优先与局域网边界修订版） |
| **项目定位** | 个人开源 / 本地优先（Local-First）、局域网跨端、AI 原生与高度可扩展的通用知识与数字资产管理底座 |
| **网络边界** | 仅本机（`127.0.0.1`）与家庭/个人可信局域网（LAN）内跨设备访问，明确不向公网暴露 |
| **代码仓库** | `Yangftqi/DeerPort`（Fork 自 `fenghouyanchengwen/hamsterbox`，保留历史血缘） |
| **本地工作区** | `<workspace>/DeerPort`（按本机环境配置） |
| **核心技术栈** | Python 3.12+ / FastAPI / SQLAlchemy 2 / SQLite (WAL + FTS5) / MCP Python SDK / React + TypeScript + Vite + Tailwind CSS + shadcn/ui + PWA |

---

## 1. 执行摘要与核心定位

**DeerPort v2** 是基于原课程小组项目「仓鼠盒（HamsterBox）」业务沉淀发起的**深度架构重塑与技术实验田**。项目坚持**本地优先（Local-First）**核心原则——所有结构化数据、全文索引、系统配置与媒体资产完全驻留于用户本地设备，无云端强制依赖（仅在用户主动启用外部刮削器或云端 BYOK 模型时发起出站请求，并可通过本地 Ollama 实现全离线运行）。在此前提下，项目突破桌面单机窗口局限，重点解决三大核心诉求：

1. **本地优先与局域网跨端服务端化**：彻底剥离 PyWebView 桌面窗口耦合，转型为 `FastAPI 本地自托管服务端 + 现代响应式 Web/PWA` 形态，默认绑定本机并在用户显式开启后支持家庭/个人可信局域网（LAN）内的桌面浏览器、手机与平板无缝访问（明确不向公网暴露）；后续可按需封装 Tauri 等轻量桌面壳。
2. **AI 原生与读写 MCP**：以官方 MCP Python SDK 构建同时支持 `Streamable HTTP` 与 `stdio` 的读写一体化 MCP 服务，并内置 Web 端流式 AI 副驾与事件驱动自动入库整理流水线；通过「暂存收件箱（Inbox）+ 修改提案（Proposal）+ 审计日志（AuditLog）」建立安全可控的人机协作边界。
3. **面向未来的混合分层插件内核**：在初期即夯实声明式 `manifest.json` 规范、Python Capability SDK、异步事件总线（Event Bus）与前后端五大扩展点，将外部平台刮削、格式解析、工作流自动化与自定义视图全部解耦至插件层，实现核心精简、生态按需渐进演进。

### 1.1 仓库演进与重写策略

- **历史血缘保留**：仓库源自 `fenghouyanchengwen/hamsterbox`（终版基线提交 `1178dfb`），已 Fork 至个人账号 `Yangftqi/hamsterbox`。
- **归档与更名**：在 `1178dfb` 基线打 `v1-hamsterbox` 标签永久归档后，于 GitHub 更名为 `Yangftqi/DeerPort`。
- **v2 洁净架构推倒重写**：仅参考 v1 的业务领域经验，前后端代码与数据库 Schema 均按新架构从零搭建，不承接历史技术债。
- **数据迁移策略**：现阶段不内置 v1 `library.db` 数据迁移逻辑，未来按需以标准 `importer` 插件形式补齐。

---

## 2. 系统总体架构

DeerPort v2 采用**洁净分层架构（Clean Layered Architecture）**，将接口传输层（REST API / Streamable HTTP MCP / stdio MCP）、应用服务与编排层、领域核心层、插件内核以及基础设施层严格分离，确保 Web 前端、外部 Agent 与内部自动化流水线共享同一套业务规则、权限校验与数据模型。

```mermaid
flowchart TD
    subgraph Clients["本机与可信局域网 (LAN) 客户端接入层"]
        WebPWA["本机 / 局域网桌面与移动端 Web/PWA\n(React + TS + Tailwind + shadcn/ui)"]
        LanAgent["本机 / 局域网内 AI Agent\n(MCP over Streamable HTTP)"]
        LocalAgent["本机 CLI / IDE Agent\n(MCP over stdio)"]
        HostDesktop["宿主机本机访问\n(可选系统默认程序打开)"]
    end

    subgraph Edge["接入、局域网边界与鉴权层"]
        AuthGuard["统一鉴权与局域网边界中间件\n(LAN 口令 Cookie + 分权 API Token + 私网白名单)"]
        RestAPI["FastAPI REST / SSE / Streaming API"]
        McpGateway["MCP Server Gateway\n(官方 MCP Python SDK)"]
    end

    subgraph Application["应用服务与编排层"]
        NodeSvc["节点与双链服务\n(Node / Schema / Link / Tag)"]
        StorageSvc["双轨存储与流式媒体服务\n(Linked 索引 + Managed Vault + HTTP Range)"]
        ProposalSvc["提案收件箱与审计服务\n(Inbox / Proposal / AuditLog / Rollback)"]
        ToolRegistry["统一 Tool Registry\n(MCP 与内置 AI 副驾共享)"]
        CopilotSvc["Web 内置 AI 副驾服务\n(流式对话与工具调用)"]
        LLMRouter["BYOK 多模型路由层\n(OpenAI 兼容 / Gemini 原生 / Ollama)"]
    end

    subgraph PluginKernel["混合分层插件内核"]
        ManifestLoader["Manifest Loader 与生命周期管理"]
        CapRegistry["Capability Registry\n(scraper / importer / adapter / hook / ui_slot)"]
        EventBus["异步事件总线 (Event Bus)"]
        ExtBridge["外部子进程 / 外部 MCP 桥接抽象层"]
    end

    subgraph Infra["持久化与基础设施层"]
        SQLiteDB["SQLite 单一事实源\n(WAL 模式 + FTS5 全文索引 + Alembic)"]
        LinkedFS["宿主机媒体根目录\n(Library Roots 路径白名单)"]
        VaultFS["本地托管目录\n(Managed Vault 哈希去重)"]
        TrashFS["安全回收站区\n(二次确认物理删除)"]
    end

    WebPWA --> AuthGuard
    HostDesktop --> AuthGuard
    LanAgent --> AuthGuard
    LocalAgent --> McpGateway

    AuthGuard --> RestAPI
    AuthGuard --> McpGateway

    RestAPI --> NodeSvc
    RestAPI --> StorageSvc
    RestAPI --> ProposalSvc
    RestAPI --> CopilotSvc
    RestAPI --> CapRegistry

    McpGateway --> ToolRegistry
    CopilotSvc --> ToolRegistry
    CopilotSvc --> LLMRouter

    ToolRegistry --> NodeSvc
    ToolRegistry --> ProposalSvc
    ToolRegistry --> StorageSvc

    NodeSvc --> EventBus
    StorageSvc --> EventBus
    EventBus --> CapRegistry
    CapRegistry --> ProposalSvc
    CapRegistry --> LLMRouter
    ManifestLoader --> CapRegistry
    CapRegistry --> ExtBridge

    NodeSvc --> SQLiteDB
    ProposalSvc --> SQLiteDB
    StorageSvc --> SQLiteDB
    StorageSvc --> LinkedFS
    StorageSvc --> VaultFS
    StorageSvc --> TrashFS
```

### 2.1 架构分层职责约束

| 架构层级 | 核心职责 | 严格依赖规则 |
| :--- | :--- | :--- |
| **接入与鉴权层** | HTTP 路由、SSE 流、HTTP Range 响应、MCP 协议帧解析、Cookie 与 API Token 校验 | 仅调用应用服务层与 Tool Registry，禁止直接操作 ORM 会话或文件系统 |
| **应用服务与编排层** | 用例编排、事务边界控制、策略鉴权（直写 vs 提案）、事件发布、多模型路由 | 依赖领域模型、仓储接口与插件抽象协议，不绑定具体 HTTP/MCP 传输细节 |
| **领域与数据层** | 通用节点、动态 Schema 校验、`[[wiki-link]]` 解析、双链图谱、提案状态机 | 纯业务逻辑与持久化契约，保持高内聚与可单测性 |
| **混合分层插件内核** | 插件发现、Manifest 校验、能力注册、钩子调度、外部能力桥接 | 通过受控 SDK 与核心交互，禁止插件绕过权限层直接篡改核心表或越权读盘 |
| **基础设施层** | SQLite/SQLAlchemy 仓储、Alembic 迁移、白名单磁盘访问、Vault 哈希存储 | 实现领域层定义的接口，隔离底层存储与外部网络调用 |

---

## 3. 推荐的 v2 仓库目录结构蓝图

为确保前后端工程独立演进、插件开发体验清晰，以及自动化测试与容器化部署开箱即用，推荐采用如下 Monorepo 目录结构：

```text
DeerPort/
├── .github/
│   └── workflows/                  # CI 流水线（后端 lint/pytest、前端 typecheck/build）
├── backend/
│   ├── pyproject.toml              # Python 3.12+ 依赖管理、Ruff/Pytest 配置
│   ├── alembic.ini                 # Alembic 迁移配置
│   ├── migrations/                 # Alembic 迁移脚本目录
│   ├── src/
│   │   └── deerport/
│   │       ├── main.py             # FastAPI 应用入口与 Lifespan（插件加载、总线启动）
│   │       ├── cli.py              # CLI 入口（启动服务、stdio MCP、初始化口令）
│   │       ├── config.py           # Pydantic Settings（默认 127.0.0.1 / 局域网绑定、本地数据目录、Library Roots 等）
│   │       ├── api/                # REST API / SSE / 流式媒体路由与依赖注入
│   │       │   ├── v1/             # nodes / schemas / links / resources / proposals / auth / plugins / copilot
│   │       │   └── middleware/     # 鉴权、安全头、请求审计
│   │       ├── domain/             # 领域实体、值对象、Schema 验证器、WikiLink 解析器
│   │       ├── services/           # 应用服务（Node / Storage / Proposal / Audit / Copilot / LLMRouter）
│   │       ├── infra/              # 基础设施（SQLAlchemy 模型、SQLite WAL/FTS5、文件系统白名单）
│   │       ├── mcp/                # 官方 MCP Python SDK 集成（Tool Registry、Streamable HTTP、stdio）
│   │       └── plugins/            # 混合分层插件内核（Manifest Loader、SDK、Event Bus、Bridge）
│   ├── builtin_plugins/            # 内置参考插件（Phase 1：本地目录扫描与基础格式适配器）
│   └── tests/                      # 单元测试、集成测试、MCP 契约测试、安全边界测试
├── frontend/
│   ├── package.json                # React + TypeScript + Vite + Tailwind + shadcn/ui + vite-plugin-pwa
│   ├── index.html
│   ├── public/                     # PWA 图标与静态资产
│   └── src/
│       ├── app/                    # 路由、全局 Provider、PWA 注册
│       ├── features/               # 按业务域拆分的特性模块
│       │   ├── auth/               # 单一口令/PIN 登录与会话管理
│       │   ├── nodes/              # 节点列表（Gallery/Table）、详情、Markdown 与动态属性编辑
│       │   ├── graph/              # 双链关系图谱视图（Phase 2）
│       │   ├── inbox/              # 暂存收件箱与 Proposal 差异审批台
│       │   ├── media/              # 跨端流式预览器、上传组件与资源挂载管理
│       │   ├── copilot/            # 内置流式 AI 副驾侧边栏（Phase 2）
│       │   └── settings/           # Library Roots、Token 权限、BYOK 模型与插件管理
│       ├── plugins/                # 前端 UI Slot 容器、JSON Schema 表单渲染器、沙箱 iframe 桥接
│       ├── components/ui/          # shadcn/ui 基础组件库
│       └── lib/                    # API Client、类型定义、工具函数
├── docs/                           # 架构说明、插件开发指南、API 与 MCP 使用手册
├── deploy/                         # 本地启动脚本、Dockerfile / docker-compose.yml 与局域网绑定配置示例（不提供公网暴露模板）
└── README.md
```

---

## 4. 五大核心子系统详细设计

### 4.1 运行形态、双轨存储、跨端流式服务与安全鉴权

#### 4.1.1 本地优先运行形态与局域网跨端访问
- **本地优先（Local-First）架构**：所有数据库（SQLite）、全文索引、系统配置与托管媒体资产（Vault）均完整驻留于用户本地设备目录，零云端存储依赖，确保数据主权与长期离线可用性。
- **单端口本地与局域网（LAN）服务**：后端由 `Uvicorn + FastAPI` 单进程异步驱动，直接托管构建后的前端静态资源，实现单端口零外部组件部署。服务端**默认仅绑定本机回环地址 `127.0.0.1`**；当需要家庭/个人可信局域网内的手机、平板或其他电脑访问时，由用户显式切换至可信局域网网卡绑定。系统**明确限定仅在可信局域网内运行，不向公网暴露**，不依赖公网反向代理、公网穿透或公网证书体系。
- **响应式 Web 与 PWA 体验**：前端集成 `vite-plugin-pwa`，本机访问支持完整 PWA 安装与静态壳缓存，局域网内的移动端与平板浏览器支持响应式 Web 交互与主屏快捷访问（移动端离线深度缓存作为 Phase 3 增强项）。

#### 4.1.2 双轨媒体存储模型

| 存储模式 | 核心定位 | 路径与安全机制 | 哈希与去重 | 典型场景 |
| :--- | :--- | :--- | :--- | :--- |
| **`linked`（原位索引）** | 不搬移宿主机已有大文件，按需原位建立索引与关联 | 管理员在配置中显式声明允许访问的 `Library Roots`（根目录白名单）；所有浏览、扫描、读取操作均经 `realpath` 规范化并校验路径严格落在白名单根内，彻底防御路径穿越（`..` / 符号链接逃逸） | 计算或按需惰性计算 `sha256`（超大文件可辅以快速指纹 + 后台异步完整哈希） | 本地海量游戏、动画、音乐库、电子书与已有归档目录 |
| **`managed`（网页上传托管）** | 由本地服务端统一托管跨设备网页上传的资产 | 存入本地专属 `Vault` 目录，采用内容寻址分桶路径（如 `vault/ab/cd/<sha256>.<ext>`），与宿主机任意目录完全隔离 | 上传流式计算 `sha256` 并执行去重校验，相同内容复用物理副本 | 同局域网手机拍照/截屏上传、其他局域网设备浏览器上传 PDF/封面/附件、AI 生成物归档 |

- **路径隐私保护**：面向前端与外部 API 的 `Resource` 响应默认仅返回 `resource_id`、`root_id` 与相对路径或显示名称，严禁向未授权接口泄漏宿主机敏感绝对路径。
- **跨端流式预览与下载**：
  - 音视频端点完整实现 RFC 7233 `HTTP Range`（`206 Partial Content`、`Accept-Ranges: bytes`、`Content-Range`），保障局域网内移动端与桌面浏览器拖拽进度条流畅播放。
  - 原生支持图片、PDF、纯文本/Markdown 在线预览与原文件下载；特殊格式交由 `adapter` 插件生成 Web 友好缩略图或预览流。
- **宿主机可选增强能力**：当检测到请求来自受信任本机回环访问（`127.0.0.1` / `::1`）且用户显式开启该开关时，提供「调用宿主系统默认程序打开」与「在系统文件管理器中定位」接口；非本机回环（如局域网内其他设备）请求默认隐藏且服务端二次校验拒绝执行。
- **物理删除安全策略**：所有涉及磁盘文件删除的操作（无论来自 Web、插件还是 MCP）必须执行二次人工确认，并优先移入系统/应用安全回收站区，禁止无保护直删。

#### 4.1.3 鉴权与安全边界（本地优先与局域网信任模型）
DeerPort v2 严格限定为**个人单用户、仅限本机与家庭/个人可信局域网（LAN）使用、不暴露至公网**的信任边界，避免引入不必要的公网 HTTPS / 反向代理复杂度，同时在局域网内保留必要的身份防护与权限隔离：
- **默认绑定与私网边界保护**：服务默认仅监听 `127.0.0.1`；启用局域网访问模式时，支持配置允许访问的私有网段白名单（默认仅放行本机回环及 RFC 1918 局域网段，如 `192.168.0.0/16`、`10.0.0.0/8`、`172.16.0.0/12`），防止因误配置导致非受信任网络接入。
- **Web 端局域网基础口令/PIN 登录**：采用单一口令/PIN 认证（口令使用 `Argon2id` 加盐哈希本地存储），防止局域网同网段其他设备误访；登录成功后签发带 `HttpOnly`、`SameSite=Lax` 属性的 Session/JWT Cookie（原生兼容纯内网 HTTP 访问，不依赖公网 HTTPS `Secure` Cookie），并保留登录失败速率限制。
- **API Token 分权机制**：面向本机及局域网内的 MCP 客户端、自动化脚本与外部桥接插件提供可创建、可吊销、可设过期时间的 API Token（服务端仅存哈希值与前缀），用于精准控制 AI 与插件的读写权限边界。每个 Token 绑定细粒度 Scope：
  - `read:nodes` / `read:resources`：只读检索与读取媒体元信息；
  - `write:proposals`：允许创建 `inbox` 节点草稿与提交 `Proposal`（默认推荐写权限）；
  - `write:direct`：允许受信任直写（需显式授权，仍受审计日志记录）；
  - `admin:plugins` / `admin:system`：插件与系统配置管理权限（高危，默认不授予外部 Agent）。

---

### 4.2 通用节点与双链领域数据模型

#### 4.2.1 单一事实源（SSOT）与 SQLite 优化
- **SQLite 为唯一事实源**：所有结构化节点、动态类型 Schema、双链关系、标签、资源索引、AI 提案与审计记录均持久化在 SQLite 中，配合 Alembic 管理 Schema 演进。
- **运行时配置**：启动时强制开启 `PRAGMA journal_mode=WAL`、`PRAGMA foreign_keys=ON`、`PRAGMA busy_timeout=5000`，确保并发读写（Web 浏览 + 后台扫描 + MCP 调用）稳定无锁冲突。
- **全文检索（FTS5）**：建立虚拟表 `nodes_fts` 索引 `title`、`summary`、`markdown_body` 及提取后的关键文本属性，通过应用层服务或触发器保持同步，支持快速中英文关键词与短语检索。
- **时间规范**：所有实体时间戳统一以 UTC（ISO-8601）存储，前端按用户本地时区渲染。

#### 4.2.2 领域实体关系图（ER Diagram）

```mermaid
erDiagram
    NODE_TYPE_SCHEMA ||--o{ NODE : "defines schema for"
    NODE ||--o{ NODE_LINK : "source_node_id"
    NODE ||--o{ NODE_LINK : "target_node_id"
    NODE ||--o{ NODE_TAG : "has"
    TAG ||--o{ NODE_TAG : "tagged on"
    TAG_CATEGORY ||--o{ TAG : "groups"
    NODE ||--o{ NODE_RESOURCE : "attaches"
    RESOURCE ||--o{ NODE_RESOURCE : "mounted to"
    RESOURCE |o--o{ NODE : "cover_resource_id"
    NODE |o--o{ PROPOSAL : "target_node_id"
    PROPOSAL |o--o{ AUDIT_LOG : "applied via"
    NODE |o--o{ AUDIT_LOG : "tracks changes of"

    NODE_TYPE_SCHEMA {
        string type_key PK
        string display_name
        string icon
        string owner_plugin
        json fields_schema_json
        boolean is_builtin
        datetime updated_at_utc
    }

    NODE {
        string id PK
        string type_key FK
        string title
        string summary
        string markdown_body
        json properties_json
        string lifecycle_state
        string cover_resource_id FK
        datetime created_at_utc
        datetime updated_at_utc
    }

    NODE_LINK {
        string id PK
        string source_node_id FK
        string target_node_id FK
        string relation_type
        json metadata_json
        string origin
        datetime created_at_utc
    }

    TAG_CATEGORY {
        string id PK
        string name
        string color
        int sort_order
    }

    TAG {
        string id PK
        string category_id FK
        string name
        string slug
    }

    NODE_TAG {
        string node_id PK
        string tag_id PK
        int rating
    }

    RESOURCE {
        string id PK
        string storage_mode
        string root_id
        string normalized_rel_path
        string sha256
        string mime_type
        int size_bytes
        string availability
        json parsed_metadata_json
        datetime created_at_utc
    }

    NODE_RESOURCE {
        string node_id PK
        string resource_id PK
        string role
        int sort_order
    }

    PROPOSAL {
        string id PK
        string action_type
        string target_node_id FK
        json payload_json
        json diff_preview_json
        string status
        string source_actor
        string rationale
        datetime created_at_utc
        datetime reviewed_at_utc
    }

    AUDIT_LOG {
        string id PK
        string actor_type
        string actor_id
        string action
        string entity_type
        string entity_id
        json before_snapshot_json
        json after_snapshot_json
        string proposal_id FK
        datetime created_at_utc
    }
```

#### 4.2.3 核心实体关键设计说明

1. **`Node`（通用节点）与 `NodeTypeSchema`（动态类型定义）**：
   - 系统内置基础类型（如 `item` 通用条目、`media` 媒体作品、`note` 笔记），同时允许用户在 UI 或插件通过 `manifest.json` 注册自定义类型（如 `game`、`anime`、`album`、`paper`）。
   - `fields_schema_json` 支持强类型字段定义：`text`、`number`、`date`、`enum`、`rating`（单一评分）、`multi_rating`（多维评分，如画面/剧情/音乐）、`external_id`（绑定平台与 ID）、`json`。写入 `properties_json` 时由后端 Pydantic 动态模型严格校验。
   - `lifecycle_state` 明确区分三个生命周期状态：`inbox`（暂存待整理/AI 新建草稿）、`active`（正式入库可见）、`archived`（归档隐藏但保留引用）。
2. **`NodeLink`（显式类型化双向链接）与 `[[wiki-link]]` 同步**：
   - `relation_type` 支持语义化关系（如 `related`、`ost_of`、`review_of`、`part_of`、`references`），并可由插件扩展。
   - 保存 `markdown_body` 时，服务端解析 `[[目标节点标题或ID]]` 与 `[[target|relation]]` 语法，自动增量同步 `origin = "wiki_link"` 的 `NodeLink` 记录，且不误删 `manual` 或已批准的 `ai_proposal` 显式关系。
3. **`Resource` & `NodeResource`（0..N 资源挂载）**：
   - 节点可挂载 0 个（纯笔记/愿望单）至 N 个资源（本体文件、OST 音频、攻略 PDF、多张截图），并通过 `NodeResource.role` 区分用途（如 `primary`、`attachment`、`cover`、`gallery`）。
   - `availability` 标记磁盘状态（`available` / `missing` / `offline_root`），支持移动硬盘拔出后保留节点记录而不丢失元数据。
4. **多视图抽象**：
   - 同一套节点查询与过滤协议（按 `type_key`、`lifecycle_state`、`tag`、`properties` 与 FTS5 检索）无缝驱动四种核心视图：**Gallery（网格/画廊视图）**、**Table（表格视图）**、**Graph（星图演进版关系图谱视图）**、**Inbox（暂存与提案收件箱视图）**，并预留插件注册自定义视图的能力。

---

### 4.3 AI 原生能力、读写 MCP 架构与暂存收件箱安全边界

#### 4.3.1 读写一体化双传输 MCP 与统一 Tool Registry
- 基于**官方 MCP Python SDK** 实现，提供两种运行模式：
  1. **`Streamable HTTP` 模式**：挂载于 FastAPI 服务内（如 `/mcp`），通过标准 `Authorization: Bearer <API_TOKEN>` 鉴权，供本机及家庭/个人可信局域网（LAN）内的桌面或移动端 AI 客户端接入（不面向公网开放）。
  2. **`stdio` 模式**：通过 `deerport mcp-stdio` CLI 启动，面向本机 IDE/CLI Agent，与服务端共享配置、SQLite 数据库（WAL 并发安全）与相同的业务服务层。
- **统一 Tool Registry**：所有面向 AI 暴露的能力（如 `search_nodes`、`get_node_detail`、`list_node_types`、`create_node_draft`、`propose_node_update`、`propose_link`、`list_pending_proposals` 等）统一注册在 Tool Registry 中，供外部 MCP Server 与 Web 端内置 AI 副驾共同调用，消除两套工具实现分裂。

#### 4.3.2 分级权限与安全确认机制（人机协作边界）

> [!IMPORTANT]
> **不可逾越的安全硬红线**：任何物理文件删除（无论是 `linked` 原位文件还是 `managed` Vault 文件）及系统级破坏性操作（如清空库、批量不可逆覆盖），**严禁**对 AI 或自动化流水线开放直写免确认通道，一律强制经过人类在 Web 端的显式二次确认。

| 写入场景 | 默认策略（安全优先） | 受信任直写策略（按 Token / 客户端显式开启） | 审计与可逆性保障 |
| :--- | :--- | :--- | :--- |
| **新建节点** | 创建 `lifecycle_state = "inbox"` 节点草稿，同时在收件箱展示待审核卡片 | 允许直接创建 `active` 状态节点（仍需通过 `NodeTypeSchema` 校验） | 写入 `AuditLog` 记录完整创建快照，支持一键撤回/移回 `inbox` |
| **修改已有节点元数据 / 标签 / 双链** | 不直接修改正式记录，生成 `status = "pending"` 的 `Proposal`（附字段级 `diff_preview_json` 与修改理由 `rationale`），等待用户逐条或批量批准 | 直接合并写入目标节点与 `NodeLink` / `NodeTag` | 写入 `AuditLog` 保存 `before_snapshot_json` 与 `after_snapshot_json`，支持任意时刻单步回滚 |
| **物理文件删除 / 高危操作** | **禁止 AI 执行**，仅可提交标记建议；必须由用户在 Web 端触发二次确认并走安全回收站 | **同样禁止免确认直删（硬红线不可关闭）** | 全程记录操作者、目标资源哈希与回收站路径 |

#### 4.3.3 AI 提案收件箱与直写策略时序图

```mermaid
sequenceDiagram
    actor User as "用户 (Web/PWA)"
    participant Agent as "外部 MCP Agent / 内置 AI 副驾 / 自动入库流水线"
    participant Gateway as "MCP Gateway / Tool Registry"
    participant Policy as "权限策略与 Schema 校验器"
    participant ProposalSvc as "Proposal 与 Audit 服务"
    participant NodeSvc as "Node 核心服务"
    participant DB as "SQLite (SSOT)"

    Agent->>Gateway: "调用写工具 (如更新属性 / 新增双链 / 新建节点)"
    Gateway->>Policy: "校验 Token Scope 与 NodeTypeSchema"

    alt 涉及物理文件删除或高危破坏操作
        Policy-->>Agent: "拒绝执行 (硬红线: 仅允许人类 Web 二次确认)"
    else 默认安全模式 (write:proposals)
        Policy->>ProposalSvc: "生成 Proposal (pending) 或 inbox 草稿"
        ProposalSvc->>DB: "持久化 Proposal 与 diff_preview_json"
        ProposalSvc-->>Agent: "返回 proposal_id 与待审核状态"
        User->>ProposalSvc: "在 Web 收件箱查看 Diff 并点击批准 (单条/批量)"
        ProposalSvc->>NodeSvc: "事务内应用变更并校验冲突"
        NodeSvc->>DB: "更新 Node / NodeLink / NodeTag + 写入 AuditLog"
        ProposalSvc-->>User: "变更生效 (可随时基于 AuditLog 回滚)"
    else 显式授权受信任直写 (write:direct)
        Policy->>NodeSvc: "事务内直接应用变更"
        NodeSvc->>DB: "更新目标实体 + 记录 before/after AuditLog"
        NodeSvc-->>Agent: "返回生效结果与 audit_log_id"
    end
```

#### 4.3.4 自动化入库流水线与 BYOK 多模型路由层
- **事件驱动自动入库与智能整理**：
  - 当新文件通过目录扫描（`linked`）或网页上传（`managed`）入库时，触发 `resource.created` 事件；
  - 流水线依次调度匹配的 `adapter`（提取元信息/封面） -> `scraper`（匹配外部平台信息） -> AI 分析器（归纳摘要、补全结构化属性、推荐标签与已有节点的双链关系），最终统一产出 `inbox` 节点草稿或 `Proposal` 供用户确认。
- **Web 端内置 AI 副驾**：
  - 位于前端侧边栏，通过 SSE 流式输出对话与工具调用轨迹，支持自然语言检索库内资产、交叉品味分析、关联推荐及辅助撰写长评，复用统一 Tool Registry。
- **统一 BYOK 多模型路由层（LLM Router）**：
  - 支持多 Provider 凭据管理：**OpenAI 兼容协议**（覆盖 OpenAI、DeepSeek、OpenRouter 等）、**Google Gemini 原生协议**、**本地 Ollama**。
  - 支持**按任务类型静态/策略路由**：
    - `fast_extract`（批量入库清洗、自动打标、结构化属性抽取）：路由至低成本快模型或本地 Ollama；
    - `copilot_chat`（内置副驾深度对话、长评辅助、品味洞察）：路由至高推理能力强模型；
    - `vision_caption`（可选，封面/截图理解）：路由至支持多模态的模型。

---

### 4.4 面向未来的混合分层插件内核与 Manifest 契约

#### 4.4.1 设计原则与渐进策略
- **内核先行、插件渐进**：在 Phase 1 先把插件清单规范、加载器、Capability Registry、异步事件总线和权限边界打牢，**不在初期盲目堆砌大量业务插件**；首期仅内置 **1~2 个极薄参考插件**（如本地目录扫描 `importer` + 基础媒体元信息/缩略图 `adapter`）完成全链路端到端验证。

#### 4.4.2 五大预留扩展点

| 扩展点标识 | 职责定义 | 典型未来插件示例 |
| :--- | :--- | :--- |
| **`scraper`** | 根据标题、文件名或外部 ID 从外部平台抓取结构化元数据与封面，输出标准节点/提案载荷 | Steam、Bangumi、TMDB、豆瓣、B站、VNDB 刮削器 |
| **`importer`** | 从本地监听目录、外部导出包或历史数据库批量导入条目与资源 | 本地目录监听扫描器、v1 HamsterBox `library.db` 导入器、RSS/收藏夹导入器 |
| **`adapter`** | 负责特定文件格式的深度元信息解析、缩略图/封面提取及 Web 友好预览格式转换 | 音视频元信息（FFprobe/Mutagen）、EPUB/PDF 封面提取、漫画归档（CBZ）分页预览 |
| **`hook / pipeline`** | 订阅系统异步事件总线，编排多步自动化整理、AI 标注或外部通知流水线 | 新入库自动刮削+AI打标流、Markdown 双向导出同步、定期失效链接巡检 |
| **`ui_slot`** | 扩展前端界面：轻量配置/面板通过声明式 JSON Schema 渲染；富交互视图通过沙箱 iframe 槽位承载 | 专有详情信息卡、漫画/音频专用查看器、自定义统计仪表盘 |

#### 4.4.3 声明式 `manifest.json` 契约示例

每个插件目录包含唯一的 `manifest.json`（由内核使用 Pydantic 严格校验），明确声明能力、所需权限、配置表单 Schema 与订阅事件：

```json
{
  "plugin_id": "deerport.builtin.local-media-kit",
  "name": "Local Media Scanner & Basic Adapter",
  "version": "0.1.0",
  "api_version": "2.0",
  "runtime": "python_inproc",
  "entrypoint": "plugin:register",
  "capabilities": [
    { "type": "importer", "id": "local_dir_scanner", "title": "本地白名单目录扫描" },
    { "type": "adapter", "id": "basic_media_adapter", "mime_globs": ["image/*", "audio/*", "video/*", "application/pdf"] }
  ],
  "permissions": [
    "fs:read_library_roots",
    "proposals:create",
    "events:subscribe:resource.created"
  ],
  "hooks": [
    { "event": "resource.created", "handler": "on_resource_created", "priority": 50 }
  ],
  "node_type_schemas": [],
  "config_schema": {
    "type": "object",
    "properties": {
      "ignore_patterns": {
        "type": "array",
        "items": { "type": "string" },
        "default": [".DS_Store", "Thumbs.db", "*.tmp"]
      },
      "auto_extract_thumbnail": {
        "type": "boolean",
        "default": true
      }
    }
  },
  "ui_slots": []
}
```

#### 4.4.4 运行协议、异步事件总线与外部能力桥接
- **Python Capability SDK**：内核向插件注入受控的 `PluginContext`（仅暴露插件在 `permissions` 中声明且被管理员批准的最小能力，如只读查询接口、提案提交接口、受限日志与配置存储），阻断插件直接操作数据库连接。
- **异步事件总线（Event Bus）**：采用进程内异步发布/订阅机制（`asyncio` 任务队列 + 异常隔离 + 重试/死信记录），首批标准事件包括 `node.created`、`node.updated`、`resource.created`、`resource.missing`、`proposal.approved`。单个插件异常绝不阻塞或拖垮主请求链路。
- **外部子进程与外部 MCP Server 桥接抽象层**：
  - `manifest.json` 中的 `runtime` 字段除 `python_inproc` 外，预留 `subprocess_rpc`（非 Python 语言或强隔离依赖插件）与 `mcp_bridge`（将第三方外部 MCP Server 的 Tools 直接桥接注册为 DeerPort 的 `scraper` 或 `hook` 能力）。
  - Phase 1 先完成抽象接口定义与进程内实现，外部进程与 MCP 桥接运行时在 Phase 2/3 按需启用。

---

### 4.5 前端 React/PWA 架构与 UI Slot 扩展机制

#### 4.5.1 技术选型与响应式交互布局
- **基础栈**：`React 19 + TypeScript + Vite + Tailwind CSS + shadcn/ui + TanStack Query`，保证强类型 API 契约、极速构建与桌面/移动端一致的现代交互质感。
- **自适应双端布局**：
  - **桌面端**：左侧可折叠导航栏（节点视图、收件箱、标签、设置） + 中央主工作区 + 右侧按需滑出的 AI 副驾/详情属性抽屉。
  - **移动端 / PWA**：底部 Tab 导航栏 + 顶部快速搜索与上传入口 + 手势友好的卡片流与审批队列。
- **核心功能模块（Phase 1 优先交付）**：
  1. **单一口令登录与会话守护**：支持快速 PIN/口令解锁及安全登出。
  2. **节点列表与详情工作台**：支持 Gallery 卡片视图、按类型与标签筛选、全文搜索；详情页集成 Markdown 渲染与编辑（支持 `[[wiki-link]]` 联想与点击跳转）、基于 `NodeTypeSchema` 动态生成的结构化属性表单、双链关系面板、以及在线音视频/图片/PDF 预览与文件上传。
  3. **暂存收件箱（Inbox）与提案审批台**：清晰呈现新入库草稿与 `Proposal` 的新旧值 Diff 对比、AI/来源理由，支持一键批量批准、单条批准或驳回，并可进入审计历史执行回滚。
  4. **系统与扩展设置中心**：配置 `Library Roots` 目录白名单、管理分权 API Token、查看已加载插件状态并动态配置插件参数。

#### 4.5.2 `ui_slot` 双层前端扩展机制
为兼顾简单扩展的零成本与复杂视图的安全性，前端预留两层 `ui_slot` 渲染模型：
1. **声明式 JSON Schema 槽位（Phase 1 起支持）**：插件在 `manifest.json` 中提供标准 JSON Schema，前端统一通过 `SchemaFormRenderer` 渲染插件设置页、刮削触发参数面板与轻量属性卡片，无需前端重新编译。
2. **沙箱 iframe 槽位（Phase 1 预留接口，Phase 4 完整启用）**：面向专用详情卡或文件查看器，加载于 `<iframe sandbox="allow-scripts">` 隔离环境中，仅通过带 Origin 与 Capability 校验的 `window.postMessage` 协议向宿主请求当前节点的只读上下文或发起受控操作，彻底杜绝插件 XSS 窃取用户主站会话 Cookie。

---

## 5. 分阶段演进路线图

```mermaid
flowchart LR
    P0["Phase 0: 基建落盘\n仓库更名 / v1归档 / v2骨架与CI"]
    P1["Phase 1: 核心底座与MCP闭环\nFastAPI + SQLite + 双轨存储\n读写MCP + 插件内核 + React/PWA"]
    P2["Phase 2: 视觉体验与AI副驾\n双封面图标 / Steam导入\nBYOK副驾 / Table与Graph视图"]
    P3["Phase 3: 平台解耦与插件体系\n去图谱 / Steam插件化 / 自定义启动\nAI侦察与Vault入库 / .dpplugin生态"]
    P4["Phase 4: 生态拓展与多端深化\n多平台插件 / ui_slot沙箱\n向量检索 / MD同步 / 可选Tauri壳"]

    P0 --> P1 --> P2 --> P3 --> P4
```

### Phase 0：基建落盘（预备阶段）
- **仓库治理**：在 `Yangftqi/hamsterbox` 的 `1178dfb` 提交创建 `v1-hamsterbox` Tag 归档；将 GitHub 仓库更名为 `Yangftqi/DeerPort` 并同步本地工作区远端地址。
- **洁净目录初始化**：归档或清理旧目录，创建 `backend/`、`frontend/`、`docs/`、`deploy/` v2 洁净骨架。
- **工程基线**：配置 Python `pyproject.toml`（Ruff、Pytest）、前端 Vite/TypeScript/ESLint 配置及基础 GitHub Actions CI 工作流。

### Phase 1：核心底座 + 读写 MCP + 插件内核骨架（当前首要目标）
- **后端核心交付**：
  - FastAPI 洁净分层应用骨架、配置管理与单用户口令（HttpOnly Cookie）+ 分权 API Token 鉴权中间件。
  - SQLite（WAL + FTS5）+ SQLAlchemy 2 + Alembic 初始迁移脚本，落地全部核心实体：`Node`、`NodeTypeSchema`（含内置基础类型）、`NodeLink`（含 `[[wiki-link]]` 自动同步）、`Tag`/`TagCategory`/`NodeTag`、`Resource`/`NodeResource`、`Proposal`、`AuditLog`。
  - 双轨存储服务（`linked` 白名单浏览/索引 + `managed` Vault 上传/SHA-256 去重）、RFC 7233 `HTTP Range` 流式媒体预览、可选宿主机本机打开开关、安全回收站与物理删除二次确认。
  - 读写一体化 MCP Server（同时支持 `Streamable HTTP` + `stdio`）、统一 Tool Registry、默认 `inbox` + `Proposal` 写入策略与受信任 Token 直写 + `AuditLog` 回滚。
  - 混合分层插件内核骨架：`Manifest Loader`、`Capability Registry`、`Event Bus`、外部桥接抽象协议，以及 **1 个内置参考插件**（本地白名单目录扫描 `importer` + 基础媒体元信息/缩略图 `adapter`）跑通全链路。
- **前端核心交付**：
  - React + TypeScript + Vite + Tailwind CSS + shadcn/ui + PWA 基础框架（桌面与移动端响应式布局）。
  - 口令登录页、节点列表（Gallery）与详情工作台（Markdown + 动态属性 + 双链 + 在线预览与网页上传）、暂存收件箱（Inbox）与 `Proposal` 审批页（含回滚入口）、设置页（Library Roots、API Token、插件状态与 JSON Schema 配置表单）。

### Phase 2：实地体验增强 + AI 副驾 + 自动入库刮削流水线 + 多视图升级
- **画廊视觉与筛选交互体验升级（Phase 2.1 优先落地）**：
  - **独立封面（Cover）与图标（Icon）双视觉资产体系**：明确区分封面（用于填充节点卡片，支持横版/竖版双形态与画廊版式切换）与图标（独立方形小图标，展示于卡片左上角标题上方与详情页头部以提升辨识度），详情页支持一键指定横竖封面与图标。
  - **标签筛选栏零偏移原地清除交互**：移除选中标签后在最前方动态插入「清除标签」文字胶囊导致的布局位移；改为复用标签栏最左侧的标签图标——未选标签时保持透明描边且不可点击，选中标签后切换为实心填充并可点击一键清除筛选。
  - **本地挂载启动、外部协议拉起与动态属性补齐**：支持节点挂载白名单目录内的本地可执行文件并在本机回环访问下直接启动（遵循 `host-open` 本机安全守卫），支持基于 `external_ref` 的外部协议一键启动（如 Steam `steam://rungameid/<appid>`），并补齐详情页对 `external_id` 与 `string_list`（别名）字段的展示与编辑。
  - **MCP 工具集扩展**：在严格遵守 `LibraryRoot` 白名单、Scope 隔离、默认 `inbox`/`Proposal` 边界及「严禁 AI 物理删除」硬红线的前提下，扩展资源浏览/挂载与封面/图标设置工具，支持外部 Agent 一步完成条目创建、本地文件挂载与视觉资产绑定。
- **BYOK 多模型路由层**：接入 OpenAI 兼容协议、Gemini 原生协议与本地 Ollama，支持按任务场景分配模型与预算控制。
- **Web 端内置流式 AI 副驾**：接入统一 Tool Registry，提供侧边栏流式问答、库内语义归纳、关联推荐与长评辅助写作。
- **事件驱动自动入库与智能整理流水线**：基于 `Event Bus` 串联目录扫描/上传 -> `adapter` -> `scraper` -> AI 抽取与双链建议 -> 自动生成 `inbox` 草稿或 `Proposal`。
- **首批实用导入与元数据刮削插件**：优先落地本地 Steam 游戏库与 `librarycache` 封面/图标离线导入器，并按个人高频使用优先级渐进交付 Steam、Bangumi、TMDB 等外部刮削器。
- **多视图能力补齐**：上线高密度 **Table（表格视图）**（支持列自定义与行内筛选）及星图演进版 **Graph（关系图谱视图）**。
- 详细分期目标、数据模型增量与验收标准见 [docs/phase-2-plan.md](phase-2-plan.md)。

### Phase 3：架构解耦、通用启动总控、AI 侦察入库与完整插件系统
- **架构减法与平台解耦（Phase 3.0）**：彻底移除前端与后端图谱模式（保留底层 `node_links` 双链模型与详情页双链关系），聚焦画廊与表格双视图；彻底剥离核心层对 Steam 的强绑定，确立标准插件功能分类体系与版本化宿主扩展 SDK，使 Steam 降级为平等内置插件。
- **通用启动目标与自定义默认启动项（Phase 3.1）**：建立平台无关的启动目标模型，支持节点自由指定默认启动项（本地可执行文件、第三方 Mod 启动器或白名单平台协议 URI），统一驱动画廊与表格一键启动。
- **AI + MCP 本地侦察、自动视觉绑定与 Vault 托管入库（Phase 3.2）**：新增受控只读文本预览（`read_local_text_preview`）、防 SSRF 远程图片入库（`import_remote_image`）、一步式封面与图标自动绑定及可选 `.exe`/`.ico` 静态图标提取，实现“本地优先、缺失按线索联网寻源、资产落盘本地 Vault”完整闭环。
- **完整插件包体系与受控 MCP 插件管理（Phase 3.3）**：确立 `.dpplugin`（`.zip`）标准插件包格式，支持插件动态开关、手动导入与安全移除、一键打包导出与骨架生成、纯声明式外观主题（CSS Variables 白名单）以及严格防 RCE 的 MCP 插件辅助工作流。
- 详细分期方案与验收标准见 [docs/phase-3-plan.md](phase-3-plan.md)。

### Phase 4：生态拓展与可选桌面壳
- **多平台生态插件扩展**：基于 Phase 3 建成的统一插件契约，渐进扩展 GOG、Epic、itch.io、DLsite、VNDB、Bangumi、TMDB、本地模拟器等外部库与元数据刮削插件。
- **前端插件沙箱生态**：完善 `ui_slot` 沙箱 iframe 与 `postMessage` 协议，支持社区/个人编写专用详情卡与富媒体查看器。
- **检索能力增强**：以可选核心模块或插件形式引入语义/向量混合检索（Hybrid Search：FTS5 + Embedding）。
- **互操作与迁移插件**：实现双向 Markdown 导出/同步插件，以及按需补齐 v1 HamsterBox `library.db` 数据导入插件。
- **多端形态深化**：按需封装轻量 **Tauri 桌面壳**（无感连接自托管服务端或托管本地后端），并强化移动端 PWA 离线缓存与断点续传体验。

---

## 6. Phase 1 验收标准清单（Definition of Done）

Phase 1 完成时，必须逐项通过以下可验证的工程验收标准：

| 验收维度 | 验收标准（可测试项） |
| :--- | :--- |
| **1. 本地优先、局域网跨端部署与鉴权** | 服务端单命令启动后默认仅绑定 `127.0.0.1`，所有数据与资产均留存本地且零云端依赖；显式开启局域网模式后，可通过本机桌面浏览器与同局域网手机/平板浏览器流畅访问（本机支持 PWA 安装）；未登录访问受保护接口返回 `401`；口令/PIN 登录后获得 `HttpOnly` Cookie；不同 Scope 的 API Token 严格按权限放行或返回 `403`，非允许网段来源按配置被拦截。 |
| **2. 通用节点与双链闭环** | 可基于内置或自定义 `NodeTypeSchema` 创建、编辑、全文搜索（FTS5）节点，非法动态属性被 Schema 校验拒绝；在 Markdown 中书写 `[[目标节点]]` 保存后自动生成对应 `NodeLink`，反向链接与显式关系均可在详情页正常展示与跳转。 |
| **3. 双轨存储与安全边界** | 配置 `Library Roots` 后可扫描并 `linked` 挂载本地大文件，任意路径穿越或符号链接逃逸尝试被严格拦截；通过手机/浏览器上传文件可正确存入 `managed` Vault 并触发 SHA-256 去重；视频/音频支持 HTTP Range 拖拽播放；所有物理文件删除均需二次确认且优先进入安全回收站。 |
| **4. 读写 MCP 与暂存收件箱** | 外部 MCP 客户端可分别通过 `Streamable HTTP`（带 Token）与本机 `stdio` 正常连接并调用读写 Tool；默认策略下 AI 写入进入 `inbox` 或生成 `Proposal` 并在 Web 收件箱可视化审批；开启 `write:direct` Token 后直写生效且均可通过 `AuditLog` 成功回滚；物理删除硬红线测试确认 AI 无法绕过。 |
| **5. 插件内核与参考插件验证** | 启动时自动加载并校验内置参考插件 `manifest.json`，在设置页展示插件状态并支持通过 JSON Schema 修改配置；触发本地目录扫描或文件上传后，异步 `Event Bus` 正确调度参考插件提取基础元信息并产出待审批 `inbox` 条目，且插件模拟异常时不影响主服务可用性。 |
| **6. 工程质量与基线** | SQLite Alembic 迁移支持从空库一键升级；后端核心服务、权限边界与 MCP 工具具备自动化 Pytest 覆盖并通过；前端 TypeScript 类型检查与生产构建零报错。 |

### 6.1 里程碑审阅与验收准入规则（Review Gate Policy）

本项目在各阶段里程碑（Phase 1/2/3）验收及外部审阅模型（含双模型交叉审阅）流程中，统一执行以下分级准入规则：

- **阻断验收（P0 / P1）**：影响程序正常运行、引发数据覆盖或丢失、造成敏感信息/路径泄露、存在本地文件误删或篡改风险、或绕过安全边界与权限红线的缺陷，必须全部修复并通过对应回归测试后方可通过验收。
- **不阻断验收（P2）**：常规应用场景下不影响核心可用性与数据安全的改进建议（如代码结构微调、非关键路径的边缘场景优化、文档或交互打磨等），记入后续迭代参考清单，**明确不构成阻拦阶段或项目验收的条件**。

---

## 7. 关键技术风险与缓解策略

| 风险项 | 潜在影响 | 架构缓解措施 |
| :--- | :--- | :--- |
| **误配置导致服务暴露至公网** | 将个人本地媒体资产、口令入口与 AI 写入接口误暴露于公网带来未授权访问风险 | 服务端默认仅绑定 `127.0.0.1`；启用局域网模式时于启动日志显式输出监听地址与安全边界提示，默认启用私有网段白名单校验；文档与 `deploy/` 模板明确不提供公网暴露配置。 |
| **SQLite 并发写入锁竞争** | 后台目录扫描、自动流水线与 Web/MCP 并发写入触发 `database is locked` | 开启 `WAL` 模式与合理 `busy_timeout`；所有写操作收敛至短事务并尽量将磁盘 I/O、哈希计算与外部网络调用移出数据库事务块。 |
| **宿主机文件系统越权访问** | 恶意路径参数或符号链接导致读取 `Library Roots` 之外的隐私文件 | 统一经基础设施层安全路径解析器校验 `resolve().is_relative_to(root)`；对外接口不暴露真实绝对路径。 |
| **AI 误改导致知识库污染** | 外部 Agent 批量修改产生幻觉标签、错误双链或覆盖手写长评 | 默认强制走 `inbox` + `Proposal` 审批隔离；即使启用 `write:direct`，也全量落盘 `AuditLog` 前后快照支持一键回滚。 |
| **插件复杂度前置拖慢交付** | 过早实现复杂沙箱与大量平台刮削器导致核心阶段长期无法闭环 | 严格遵循“内核契约先行、参考插件极薄验证”原则，在 Phase 3 建成声明式与受控插件体系，将 `ui_slot` 沙箱与批量外部平台生态插件明确排期至 Phase 4。 |
