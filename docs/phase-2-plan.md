# DeerPort v2 Phase 2 目标与实施方案

| 文档属性 | 内容 |
| :--- | :--- |
| **项目名称** | DeerPort（v2） |
| **文档版本** | v1.0（Phase 2 实施前置评审稿） |
| **适用范围** | Phase 2 全周期（Phase 2.1 ~ Phase 2.4） |
| **基线提交** | `df98694`（Phase 1 验收签收基线，已完成本机独立发行版实测与双传输 MCP 验证） |
| **审阅层级** | `hobby`（个人兴趣开源软件，务实工程范围，禁止过度工程化） |
| **网络边界** | 仅本机（`127.0.0.1` / `::1`）与家庭/个人可信局域网（LAN），明确不向公网暴露 |
| **核心技术栈** | Python 3.12+ / FastAPI / SQLAlchemy 2 / SQLite (WAL + FTS5) / Alembic / Official MCP Python SDK / React 19 + TypeScript + Vite 6 + Tailwind CSS v4 + TanStack Query + PWA |

---

## 1. Phase 2 目标总览与设计原则

Phase 1 已交付 DeerPort v2 的核心底座：通用节点与动态 `NodeTypeSchema`、Markdown 双链（`[[wiki-link]]`）、双轨存储（`linked` 白名单 + `managed` Vault CAS）、1-10 标签评分、读写一体化 MCP（Streamable HTTP + stdio）、`Inbox / Proposal / AuditLog` 安全边界，以及插件内核与基础参考插件。

Phase 2 的核心目标是从「可运行的底座」演进为「日常高频好用的个人资产与知识工作台」，按价值优先级拆分为四个可独立交付、逐段验收的子阶段：

1. **Phase 2.1 — 实地体验补强**：围绕真实使用反馈，落地封面/图标双视觉资产、零偏移标签筛选清除交互、白名单本地挂载与本机/外部协议拉起、详情页动态属性补齐以及受控 MCP 工具扩展。
2. **Phase 2.2 — 首批实用导入器与事件驱动入库流水线**：交付零外网依赖的 Steam 本地库与 `librarycache` 离线导入器，并打通基于 `EventBus` 的自动化入库与按需外部刮削流水线。
3. **Phase 2.3 — BYOK 多模型路由层与内置流式 AI 副驾**：建立多模型统一接入层（OpenAI 兼容 / Gemini 原生 / 本地 Ollama），并在 Web 端集成复用 `ToolRegistry` 的 SSE 流式副驾。
4. **Phase 2.4 — 多视图能力补齐**：复用统一节点查询协议，上线高密度 Table 表格视图与交互式 Graph 关系图谱视图。

### 1.1 设计原则

- **本地优先与局域网边界不变**：不引入云端数据库或外部中间件（Redis/Celery 等）；离线可用性优先（如 Steam 离线导入、Ollama 本地模型）；所有仅本机能力严格保留 `127.0.0.1` / `::1` 回环校验。
- **渐进可验收（Incremental Delivery）**：每个子阶段（2.1 ~ 2.4）均可独立编译、迁移、测试并在本地真实库直接投入使用，不要求四阶段全部完成后才产生用户价值。
- **单一事实源与统一策略层**：REST API、外部 MCP 客户端与内置 Web 副驾共享同一套 `NodeService`、`StorageService`、`ProposalService` 与 `ToolRegistry`，避免权限判断或数据校验分叉。
- **安全硬红线不可松动**：任何 AI / MCP / 自动化插件路径均严禁直接执行磁盘物理文件删除，且严禁向外部 Agent 暴露宿主机任意路径或可执行文件拉起权限。

### 1.2 明确非目标（Non-Goals）

为契合个人开源项目（`hobby` 审阅层级）的复杂度控制，以下内容明确不纳入 Phase 2：

- 不实现多用户/多租户 RBAC、OAuth2 或公网暴露/反向代理证书自动化。
- 不实现前端 `ui_slot` 沙箱 `iframe` 完整生态与第三方插件市场（排期至 Phase 3）。
- 不引入向量数据库或 Embedding 语义混合检索（排期至 Phase 3）。
- 不实现 v1 HamsterBox `library.db` 历史数据迁移插件与 Tauri 桌面壳封装（排期至 Phase 3）。
- 不构建分布式任务队列或复杂工作流可视化编排器；异步流水线继续基于进程内 `asyncio` 事件总线实现。

---

## 2. 子阶段详细目标与技术方案

### 2.1 Phase 2.1 — 实地体验补强：双视觉资产、零偏移筛选、本地启动与 MCP 扩展

#### 2.1.1 独立封面（Cover）与图标（Icon）双视觉资产体系

**现状缺口**：Phase 1 `Node` 模型仅包含单个 `cover_resource_id`，且 `NodesPage.tsx` 卡片未区分横/竖版封面与独立图标，导致游戏/影视海报（横版 16:9 与竖版 2:3 混存）及小尺寸应用图标难以同时获得良好展示效果。

**选定数据模型方案（向后兼容且零列表 N+1 开销）**：
在 `nodes` 表保留既有 `cover_resource_id` 作为**横版/默认封面指针**，并新增两个可空外键列：

| 表/字段 | 类型与约束 | 语义说明 |
| :--- | :--- | :--- |
| `nodes.cover_resource_id`（既有） | `VARCHAR(32)` FK `resources.id` `ON DELETE SET NULL` | **横版封面（Landscape Cover / 默认封面）**，如 16:9 Steam Header、横屏剧照；既有 Phase 1 数据零迁移自动兼容 |
| `nodes.cover_portrait_resource_id`（新增） | `VARCHAR(32)` FK `resources.id` `ON DELETE SET NULL` | **竖版封面（Portrait Cover）**，如 2:3 书封、海报、Steam `library_600x900` |
| `nodes.icon_resource_id`（新增） | `VARCHAR(32)` FK `resources.id` `ON DELETE SET NULL` | **独立方形图标（Icon）**，小尺寸高辨识度图标，固定展示于卡片左上角标题上方与详情页标题旁 |
| `node_resources.role`（语义扩展） | `VARCHAR(32)` | 扩展支持 `primary` / `attachment` / `cover_landscape` / `cover_portrait` / `icon` / `gallery`（保留历史 `cover` 兼容语义，等价于 `cover_landscape`） |

**选择该方案的工程理由**：
1. `NodeService.list_nodes` 渲染画廊列表时直接读取 `Node` 标量外键，无需额外关联聚合查询，且 `ON DELETE SET NULL` 自动保证资源移除时无悬空引用。
2. 与 `ProposalService` 的字段级 Diff 与 `AuditLog` 选择性回滚机制天然契合：仅需将 `cover_portrait_resource_id`、`icon_resource_id` 纳入 `node_snapshot` 与 `_diff_node_snapshots` 的标量字段清单。

**后端校验与接口增量**：
- `CreateNodeBody` / `UpdateNodeBody`（`POST /api/v1/nodes`、`PATCH /api/v1/nodes/{node_id}`）新增：
  - `cover_portrait_resource_id: str | None = None`、`clear_cover_portrait: bool = False`
  - `icon_resource_id: str | None = None`、`clear_icon: bool = False`
- `NodeSummary` / `NodeDetail` 响应同步返回 `cover_resource_id`、`cover_portrait_resource_id`、`icon_resource_id` 及对应 `has_thumbnail` 辅助标记（或由前端按 `icon` 走原图 `stream`、封面优先走 `thumbnail`/回退 `stream`）。
**视觉指针与资源关联唯一事实源规则**：
- `nodes` 表三个标量外键（`cover_resource_id`、`cover_portrait_resource_id`、`icon_resource_id`）是当前视觉槽位选中状态的**唯一事实源（SSOT）**；`node_resources.role` 仅作为辅助分类元信息，不作为判定“当前是否被选为封面/图标”的独立判据。
- **统一视觉绑定服务**：REST API、MCP `set_node_visuals`、导入插件与 `AuditLog` 回滚统一经由 `NodeService.set_node_visuals(...)` 执行：
  - 目标资源必须存在且 `mime_type.startswith("image/")`（拒绝非图片文件）；
  - 若该资源尚未关联至当前节点，则自动在 `node_resources` 补建对应 `role` 记录；若该资源已以其他角色（如 `attachment`、`primary` 或另一视觉槽位）挂载于当前节点，则**复用既有 `node_resources` 记录而不强行覆盖其原角色**，天然支持同一图片同时绑定多个槽位或由已有附件直接设为封面/图标；
  - 取消指定某视觉槽位（`clear_* = true`）或替换封面时，仅清空/更新对应标量外键，**保留原图片资源的 `node_resources` 附件关联**（不隐式解除资源挂载）；
  - 用户显式解除某资源挂载（或删除该资源记录）时，在同一事务内将该节点指向该资源的所有视觉外键置为 `NULL`（删除资源行本身则由 `ON DELETE SET NULL` 兜底）。

**前端展示与优雅回退规则**：
- **画廊版式切换**：`NodesPage.tsx` 工具栏新增「横版（16:9）/ 竖版（2:3）」画廊版式切换按钮（状态持久化至 `localStorage`）。
  - **横版模式回退链**：`cover_resource_id` -> `cover_portrait_resource_id`（`object-cover object-center` 裁剪渲染，避免拉伸变形） -> 无封面时展示紧凑文字卡片或轻量默认占位。
  - **竖版模式回退链**：`cover_portrait_resource_id` -> `cover_resource_id`（`object-cover object-center` 或模糊背景衬底 + `object-contain` 保持关键标题可读） -> 无封面时展示统一比例占位。
- **独立图标（Icon）渲染规范**：
  - 图标**不参与**封面回退链，保持独立语义。
  - 在画廊卡片信息区**左上角、节点名称正上方**固定展示（`28×28px` 圆角方形容器，直接使用 `/api/v1/resources/{icon_resource_id}/stream` 保留 PNG/ICO 透明通道与锐度）；在 `NodeDetailPage.tsx` 头部展示于节点标题左侧。
  - 当 `icon_resource_id` 为 `null` 时隐藏图标容器，不占用多余空白，确保有无图标卡片的标题排版清爽统一。
- **详情页一键指定**：在 `NodeDetailPage.tsx` 已挂载图片资源行上提供三个清晰动作按钮：「设为横版封面」「设为竖版封面」「设为图标」（已选中态高亮并支持再次点击取消）。

#### 2.1.2 节点库标签筛选栏零偏移原地清除交互

**现状问题**：当前 `NodesPage.tsx`（L208–L218）在选中标签后，于 `<TagIcon>` 与首个 `#tag` 胶囊之间动态插入「清除标签」文字胶囊，导致整行 `#tag` 胶囊向右位移，用户无法在原位快速连续切换或取消标签。

**改造方案（Zero Layout Shift）**：
- 移除条件插入的「清除标签」文字胶囊按钮。
- 将筛选栏最左侧的 `<TagIcon>` 包装为固定盒模型尺寸（`h-6 w-6 shrink-0` 居中按钮）的原地清除触发器：
  - **未选中标签（`selectedTag === ""`）**：按钮设为 `disabled`，图标保持空心描边透明填充（`fill="none"`、`text-slate-400`），不可点击，鼠标无指针手势。
  - **已选中标签（`selectedTag !== ""`）**：按钮解除禁用，图标切换为实心填充态（`fill="currentColor"`，配主题色如 `text-emerald-600 bg-emerald-50`），添加 `title="清除当前标签筛选"` 与 `aria-label="清除当前标签筛选"`，点击即清空 `selectedTag`。
- 全程左侧清除按钮宽/高与外边距恒定不变，右侧全部 `#tag` 胶囊零像素偏移。

#### 2.1.3 本地可执行文件挂载、本机启动、外部协议拉起与动态属性补齐

1. **白名单目录浏览与挂载（详情页集成）**：
   - `NodeDetailPage.tsx` 资源区新增「从本地库挂载」弹窗，复用既有 `GET /api/v1/roots`、`GET /api/v1/roots/{root_id}/browse` 与 `POST /api/v1/resources/link`，允许用户逐级浏览已配置的 `LibraryRoot`，选择本地文件（如 `.exe`、脚本、文档、媒体或封面图）并指定挂载 `role` 关联至当前节点。
2. **本机可执行文件一键启动与安全边界**：
   - 复用 `POST /api/v1/resources/{resource_id}/host-open`（后端已强制要求 `require_owner_session` + `settings.allow_host_open` + `is_loopback_ip(client_ip)`，非本机 LAN 访问严格返回 `403 HOST_OPEN_LOOPBACK_ONLY`）。
   - **安全加固**：对可执行扩展名（`.exe`、`.bat`、`.cmd`、`.ps1`、`.msi`、`.lnk`、`.sh`、`.appimage`、`.command`）：
     - 服务端**禁止对 `storage_mode == "managed"`（网页上传托管）的可执行文件执行直接打开**（仅允许 `reveal_in_folder=true` 定位或返回 `403 EXECUTABLE_MANAGED_OPEN_FORBIDDEN`），防止同局域网上传恶意文件后在本机误触发；仅允许 `linked` 白名单目录内的已信任本地文件直接启动。
     - `/api/v1/auth/status` 响应增量返回 `host_open_available: bool`（由后端根据 `settings.allow_host_open` 与当前请求 `client_ip` 是否为回环地址实时计算），前端据此在非本机访问时自动隐藏「本机启动/打开」按钮。
     - 前端对可执行文件展示「本机启动」标识并在触发前弹出轻确认框（明确显示文件显示名与 `normalized_rel_path`），防止误触执行。
3. **基于 `properties.external_ref` 的外部协议启动与商店跳转**：
   - 内置 `item` / `media` Schema 已包含 `external_ref`（类型 `external_id`，结构 `{platform, id, url?}`）。
   - 当节点包含有效 `external_ref` 时，在详情页头部与画廊卡片快捷区渲染对应动作入口：
     - `platform.toLowerCase() === "steam"` 且 `id` 严格匹配 `^\d+$`：提供「Steam 启动」（`steam://rungameid/<id>`）与「商店页面」（优先 `external_ref.url`，缺省为 `https://store.steampowered.com/app/<id>/`）。
     - 其他平台存在合法 `external_ref.url` 时提供外链跳转入口（`target="_blank" rel="noopener noreferrer"`）。
   - **URI 协议白名单防注入校验**：
     - 后端 `schema_validator.py` 校验 `external_id.url` 时，强制解析 `urllib.parse.urlsplit`，仅放行 `http` / `https` 协议，拒绝 `javascript:`、`data:`、`file:`、`vbscript:` 等危险协议；
     - 前端协议启动构建器仅允许受控白名单协议（首批仅开放 `steam://rungameid/<digits>`），不接受任意未校验协议拼装。
4. **详情页侧栏动态属性表单补齐**：
   - 补齐 `NodeDetailPage.tsx` `renderFieldInput` 缺失的字段渲染器：
     - `external_id`：复合输入控件（平台名 `platform`、外部 ID `id`、可选链接 `url`）；
     - `string_list`：支持增删条目的列表编辑器（用于 `aliases` 别名、`references` 参考来源）；
     - `boolean`：勾选开关控件（完善 `SUPPORTED_FIELD_TYPES` 覆盖度）。

#### 2.1.4 MCP 工具集扩展与安全边界

在 `ToolRegistry.__init__` 中注入 `StorageService`（与既有 `NodeService`、`ProposalService` 并列），通过 `build_mcp_server` 同步暴露至 Streamable HTTP 与 stdio 双传输通道：

| 工具名 | 注解 / 所需 Scope | 功能描述 | 写入模式与安全边界 |
| :--- | :--- | :--- | :--- |
| `list_library_roots` | `read_only` / `read:resources` | 列出已启用的 `LibraryRoot`（`id`、`name`、`enabled`、`online`） | 复用 `StorageService.serialize_root`，**严禁返回宿主机 `abs_path`** |
| `browse_library_root` | `read_only` / `read:resources` | 浏览指定 `root_id` 下相对路径的目录项（含 `limit` 参数，默认 100、上限 500） | 复用 `resolve_safe_path_under_root`，拦截 `..` 路径穿越与逃逸符号链接 |
| `link_local_file` | `write_safe` / 默认 `write:proposals`，直写需 `write:direct` | 将白名单内本地文件建立 `linked` 索引并挂载至目标节点（指定 `node_id` 与 `role`） | 目标节点为 `inbox` 草稿或调用方显式传 `direct_write=True`（且持有 `write:direct`）时直接挂载并记 `AuditLog`；目标为 `active`/`archived` 正式节点且默认模式时生成 `action_type="attach_resource"` 待审批 `Proposal` |
| `set_node_visuals` | `write_safe` / 默认 `write:proposals`，直写需 `write:direct` | 设置或清除节点的横版封面（`cover_resource_id`）、竖版封面（`cover_portrait_resource_id`）或图标（`icon_resource_id`） | 后端校验目标资源为 `image/*`；`inbox` 节点或 `direct_write=True`（持有 `write:direct`）直写并记 `AuditLog`；正式节点默认模式生成 `update_node` `Proposal`（含视觉变更 Diff） |

**MCP 安全红线重申**：
- 绝不向 MCP 暴露 `host-open` 或任何可执行文件拉起工具。
- `ProposalService` 新增 `attach_resource` 提案类型，并在审批时重新校验 `LibraryRoot` 启用状态与路径白名单。
- 物理文件删除硬红线维持不变：`ToolRegistry.delete_physical_file_guard` 与 `StorageService.delete_resource`（`actor_type != "user"` 拒绝）继续作为不可绕过守卫。

---

### 2.2 Phase 2.2 — 首批实用导入器与事件驱动自动入库流水线

#### 2.2.1 Steam 本地库与 `librarycache` 离线导入插件

实现内置插件 `deerport.builtin.steam-local-importer`（`runtime: "python_inproc"`，能力类型：`importer`），实现**零外网依赖**一键入库本机 Steam 游戏：

- **白名单输入约束**：用户先将 Steam 主目录（及可选的额外 SteamLibrary 目录）添加为 `LibraryRoot`；插件仅通过 `PluginContext` 受控读取用户指定的白名单 `root_id`，不越权扫描未授权磁盘位置。
- **离线解析链路**：
  1. 解析 `steamapps/libraryfolders.vdf`（内置轻量 VDF/KeyValues 解析器，不引入重型第三方依赖）获取已安装 AppID 与库目录列表；
  2. 解析各 `steamapps/appmanifest_<appid>.acf`，提取 `appid`、`name`、`installdir`、`SizeOnDisk`、`LastUpdated`；
  3. 扫描本机 `appcache/librarycache/`，采用**两级确定性离线识别策略**识别横版封面、竖版封面与图标：
     - **第一级（显式语义文件名匹配，最高优先级）**：
       - 传统平铺布局（`librarycache/<appid>_*.jpg`）：横版封面匹配 `<appid>_header.jpg` / `<appid>_library_header.jpg`；竖版封面匹配 `<appid>_library_600x900.jpg` / `<appid>_library_capsule.jpg`；图标匹配 `<appid>_icon.jpg` / `<appid>_icon.png`。
       - 新版子目录布局（`librarycache/<appid>/<hash>/<semantic>` 或 `librarycache/<appid>/<semantic>`）：横版封面匹配 `library_header.jpg` / `header.jpg`（可选回退 `library_hero.jpg`）；竖版封面匹配 `library_capsule.jpg` / `library_600x900.jpg`；图标匹配 `icon.jpg` / `icon.png` / `icon.ico`（跳过 `library_hero_blur.jpg` 与透明标题图 `logo.png`）。
     - **第二级（纯哈希文件名保守尺寸/宽高比兜底）**：对于不带语义的文件名（如 Steam 2024+ 常见图标路径 `librarycache/<appid>/<40位十六进制哈希>.jpg`），仅读取图片头获取 `(width, height)` 并按保守阈值分类：
       - **图标候选**：近似方形（`0.9 <= w/h <= 1.1`）且边长满足 `16 <= max(w, h) <= 256`（优先常见 `32×32`~`128×128`）；
       - **竖版封面候选**：竖图比例（`0.55 <= w/h <= 0.80`，如 2:3）且 `height >= 300`；
       - **横版封面候选**：横图比例（`1.6 <= w/h <= 2.6`，如 `460×215` / `920×430`）且 `width >= 300`。
       - 多候选冲突时按「显式语义匹配 > 尺寸比例兜底 > 分辨率降序 > 相对路径字典序」确定性选取；**任一视觉槽位无法可靠识别时保持 `null`，绝不阻断游戏草稿入库**。
  4. 按 `linked` 原位索引挂载图片资产（同时提供可选配置项 `import_assets_to_vault: bool = false`，开启时可将小体积封面/图标复制到 Vault 防止 Steam 清理缓存）。
- **过滤与幂等去重**：
  - 内置过滤非游戏运行库与系统工具（如 `228980` Steamworks Common Redistributables、Proton / Steam Linux Runtime 等），支持插件配置 `ignore_appids` 与 `ignore_name_patterns` 扩展；
  - 以 `properties.external_ref.platform == "steam"` 且 `properties.external_ref.id == "<appid>"` 作为幂等唯一键：
    - 首次导入：生成 `type_key = "item"`、`properties.category = "game"`、`lifecycle_state = "inbox"` 节点草稿，自动写入 `external_ref` 并绑定横版封面、竖版封面与图标；
    - 重复执行：跳过已存在节点（可选「仅补齐缺失封面/图标」模式，以 `Proposal` 方式建议补充，不覆盖用户手写标题、简介与评测）。

#### 2.2.2 事件驱动自动入库流水线与按需外部刮削器

- **流水线编排与防循环机制**：
  - 完善进程内异步 `EventBus`（`deerport/plugins/event_bus.py`）：支持订阅者优先级排序、异常隔离、有界并发控制（`asyncio.Semaphore`）以及事件上下文防重入标记（如 `origin="pipeline"`），彻底防止「事件触发更新 -> 再次发布 `node.updated` -> 无限递归」。
  - 标准自动化管线：`本地扫描 / 网页上传` -> `resource.created` -> `adapter`（提取基础元信息与缩略图） -> `scraper`（可选，仅在用户显式启用时执行外部平台匹配） -> `AI fast_extract`（Phase 2.3 接入后可选开启） -> 统一落盘为 `inbox` 草稿或待审批 `Proposal`。
- **外部平台刮削器（按需渐进）**：
  - 在插件契约层统一 `scraper` 接口（输入 `query / external_ref`，输出标准候选列表与节点补丁载荷），按个人高频优先级渐进提供 Steam Store / Bangumi / TMDB 刮削插件；
  - 所有外部刮削器默认处于**手动触发或显式启用**状态，无全局后台静默外联请求，严格遵守 Local-First 定位。

---

### 2.3 Phase 2.3 — BYOK 多模型路由层与 Web 端内置流式 AI 副驾

#### 2.3.1 BYOK 多模型路由层（`LLMRouterService`）

- **支持的三类 Provider 协议**：
  1. `openai_compatible`：覆盖 OpenAI、DeepSeek、OpenRouter、硅基流动及任意兼容 `/v1/chat/completions` 的服务；
  2. `gemini`：Google Gemini 原生接口；
  3. `ollama`：本机或局域网 Ollama 服务（无需 API Key，支持完全离线运行）。
- **场景化路由策略**：
  - 支持将以下任务场景分别绑定至不同 Provider 与模型名，并配置超时与 `max_tokens`：
    - `fast_extract`：入库元信息清洗、摘要提炼、标签建议（推荐轻量快模型或本地 Ollama）；
    - `copilot_chat`：Web 端副驾问答、品味分析、长评润色与双链推荐（推荐强推理模型）；
    - `vision_caption`：可选，封面/截图内容描述与视觉打标（多模态模型）。
- **本地凭据安全策略**：
  - 数据库 `llm_providers` 表仅保存加密后的 `api_key_encrypted`（采用服务端本地密钥文件派生的对称加密，如 Fernet；密钥文件存放于数据目录且不进入 Git）；
  - 设置页读取接口仅返回脱敏后缀（如 `****abcd`）与 `has_api_key: bool`，**严禁**在任何 REST 响应、错误堆栈或日志中输出明文 API Key。
  - 新增连通性测试端点 `POST /api/v1/llm/providers/{provider_id}/test`，便于在设置页快速验证模型配置。

#### 2.3.2 Web 端内置流式 AI 副驾（Copilot）

- **后端 SSE 流式接口与前端流式消费契约**：
  - 请求契约：`POST /api/v1/copilot/chat`，请求体为 `Content-Type: application/json`（携带会话 ID、用户输入与可选引用 `node_id`）；响应为 `Content-Type: text/event-stream`（禁用缓冲 `Cache-Control: no-cache`），流式输出 `token`、`tool_call`、`tool_result`、`done`、`error` 五类事件；
  - 前端流式消费：鉴于浏览器原生 `EventSource` 仅支持 `GET` 请求，前端统一采用 `fetch` + `AbortController` + `response.body.getReader()` 配合 `TextDecoder(..., { stream: true })` 增量解析按 `\n\n` 分隔的 SSE 帧，完整处理四类场景：① 正常完成（收到 `done`）；② 服务端 `error` 事件或非 2xx HTTP 状态码；③ 跨网络分块（chunk 边界截断单条 JSON/UTF-8 多字节字符）；④ 用户主动点击取消（`AbortController.abort()` 中断请求并收敛 UI 状态）；
  - 复用统一 `ToolRegistry` 执行工具调用（检索节点、读取详情、查询标签、创建 `inbox` 草稿、生成更新/双链/视觉资产 `Proposal`），硬性限制单轮最大工具调用步数（默认 `max_tool_steps = 6`）与总超时时间，防止死循环与 Token 失控；
  - **默认安全权限**：内置副驾固定以 `read:nodes` + `read:resources` + `write:proposals` 权限集调用 `ToolRegistry`（不自动授予 `write:direct`），所有写建议统一进入收件箱审批，确保人类最终决策权。
- **前端侧边栏交互**：
  - 桌面端右侧可折叠抽屉、移动端全屏弹出层；
  - 支持「引用当前打开节点」作为上下文，辅助撰写/润色长评、发掘潜在双链关联与交叉检索；
  - 气泡内折叠展示工具调用轨迹，当生成 `Proposal` 或 `inbox` 草稿时直接渲染跳转「收件箱审批」按钮。

---

### 2.4 Phase 2.4 — 多视图能力补齐（Table 表格视图 + Graph 关系图谱视图）

复用统一节点查询协议（`GET /api/v1/nodes` 的 FTS5 `q`、`type_key`、`lifecycle_state`、`tag`、`rating_min`/`rating_max`、`sort`），在 `NodesPage.tsx` 顶部提供统一视图切换器（`画廊 Gallery` | `表格 Table` | `图谱 Graph`），所有筛选条件跨视图无缝保持：

1. **Table 表格视图**：
   - 高密度表格呈现：独立图标 / 微缩封面、标题（点击进详情）、类型徽章、1-10 标签均分、标签列表、动态属性列（按当前选中 `type_key` 自动展示其 Schema 字段，全部类型时展示核心通用列）、资源数、双链数、更新时间与快捷操作（外部协议启动 / 本机打开）；
   - 支持前端列显示定制（保存于 `localStorage`）与列头点击切换后端排序（`updated_desc` / `created_desc` / `title_asc` / `rating_desc`）。
2. **Graph 双链关系图谱视图**：
   - 后端新增图谱查询端点 `GET /api/v1/graph`：
     - 复用节点筛选条件，额外支持 `center_node_id` 与 `depth`（`1` 或 `2`）用于单点局部星图聚焦；
     - 强制节点数上限（默认 `max_nodes=200`，最大 `500`），返回精简 `nodes`（`id`、`title`、`type_key`、`icon_resource_id`、`average_tag_rating`、`degree`）与 `edges`（`id`、`source`、`target`、`relation_type`、`origin`），避免大规模库导致前端渲染卡顿。
   - 前端交互式渲染：
     - 选用轻量 2D Canvas 力导向图方案（如 `force-graph` / `react-force-graph-2d`），按 `type_key` 区分节点色系，支持在节点内绘制独立图标；
     - 支持缩放、平移、悬停高亮一跳邻居、显示关系边 `relation_type` 标签、点击节点弹出轻量摘要卡片并一键跳转详情页或切换为局部聚焦中心。

---

## 3. 数据库迁移与向后兼容策略

Phase 1 已包含迁移脚本 `0001_initial_schema.py` 与 `0002_node_tag_rating.py`。Phase 2 严格遵循「增量迁移、零破坏、可回滚测试」原则，规划两次 Alembic 迁移：

| 迁移版本 | 所属阶段 | 变更内容 | 向后兼容保障 |
| :--- | :--- | :--- | :--- |
| `0003_node_visual_assets` | Phase 2.1 | 采用 SQLite 原生增量 DDL（`ALTER TABLE nodes ADD COLUMN cover_portrait_resource_id VARCHAR(32) REFERENCES resources(id) ON DELETE SET NULL` 与 `ALTER TABLE nodes ADD COLUMN icon_resource_id VARCHAR(32) REFERENCES resources(id) ON DELETE SET NULL`）并单独执行 `CREATE INDEX`，**避免使用 `batch_alter_table` 重建 `nodes` 表**；升级结束执行 `PRAGMA foreign_key_check` 校验引用完整性 | 不触碰既有 `nodes` 表结构、被其他表（`node_resources`、`node_tags`、`node_links`、`proposals`）引用的外键关系以及潜在的自定义触发器；既有 `cover_resource_id` 列与存量值完全保留 |
| `0004_llm_and_copilot` | Phase 2.3 | 纯增量新建 `llm_providers`、`llm_routes`、`copilot_sessions`、`copilot_messages` 四张表 | 零修改 Phase 1/2.1 既有业务表，不影响已有节点、标签、资源与审计数据 |

**升级执行、备份与验证要求**：
1. **避免重建表约束**：`0003` 禁止触发 SQLite 删表重建路径；如未来迁移确需重建核心表，必须在连接级显式管理 `PRAGMA foreign_keys=OFF/ON`、先导出并恢复全部索引与自定义触发器，并在迁移末尾执行 `PRAGMA foreign_key_check`。
2. 每次迁移脚本必须在两种环境通过自动化测试验证：
   - **空库冷启动**：`alembic upgrade head` 从零建表无报错；
   - **存量库无损升级**：基于 Phase 1 基线库（含既有节点、`cover_resource_id`、节点资源关联、1-10 标签评分、双链记录、`Proposal` 与 `AuditLog`）执行升级后，逐项校验上述关联数据 100% 完整、`PRAGMA foreign_key_check` 为空，并**实际执行升级后的节点新增、修改与删除操作**，验证 FTS5 索引（`nodes_fts`）仍正常同步更新。
3. **SQLite WAL 模式一致性备份指引**：由于本项目启用了 SQLite WAL 模式，运行期间最新提交可能驻留在 `-wal` 文件中，单独复制 `.db` 主文件不能保证一致性。文档与发布说明应指引用户：
   - 优先使用 SQLite Online Backup API（例如通过 Python 单行命令调用 `sqlite3.Connection.backup()` 导出完整快照）；
   - 如采用手动文件复制备份，必须先停止全部 DeerPort Web 服务与 stdio MCP 连接（确保 WAL 完成 checkpoint 合并后再复制，或同时确认无活跃写入后一并备份）。

---

## 4. 实施顺序、依赖关系与演进流程

```mermaid
flowchart TD
    B0["基线: Phase 1 已签收 (commit df98694)"]
    P21A["Phase 2.1a: 双视觉资产迁移与后端校验\n(0003 迁移 / cover_portrait & icon / AuditLog 回滚)"]
    P21B["Phase 2.1b: 前端体验升级\n(横竖版画廊与回退 / 零偏移标签清除 / 动态属性表单)"]
    P21C["Phase 2.1c: 本地挂载启动、白名单协议与 MCP 扩展\n(host-open 加固 / steam:// 校验 / 4 个新 MCP 工具)"]
    P22A["Phase 2.2a: Steam 本地离线导入插件\n(VDF/ACF 与 librarycache 离线资产自动绑定)"]
    P22B["Phase 2.2b: EventBus 自动化入库流水线\n(防循环编排 + 按需外部刮削器契约)"]
    P23A["Phase 2.3a: BYOK 多模型路由层\n(0004 迁移 / OpenAI & Gemini & Ollama / 凭据加密)"]
    P23B["Phase 2.3b: Web 端流式 AI 副驾 (SSE)\n(复用 ToolRegistry / 默认 Proposal 边界)"]
    P24["Phase 2.4: 多视图补齐\n(Table 表格视图 + Graph 关系图谱视图)"]

    B0 --> P21A
    P21A --> P21B
    P21A --> P21C
    P21B --> P22A
    P21C --> P22A
    P22A --> P22B
    P21C --> P23A
    P22B --> P23A
    P23A --> P23B
    P21B --> P24
    P23B -. "默认排期（非强依赖）" .-> P24
```

**关键依赖说明**：
- **Phase 2.1 是整个 Phase 2 的前置基石**：Steam 离线导入器（2.2）直接依赖 2.1 的横/竖版封面、独立图标、白名单协议启动及 `external_id` 表单展示；AI 副驾（2.3）直接受益于 2.1 扩展后的统一 `ToolRegistry`；Table / Graph 视图（2.4）直接复用 2.1 的 `icon_resource_id` 增强可视化辨识度。
- **Phase 2.4 与 Phase 2.3 解耦**：若实际开发节奏需要，Table 表格视图可在 2.1 完成后即提前并行交付，无需等待 2.3 全部结束。

---

## 5. Phase 2 验收标准清单（DoD）与审阅准入规则

### 5.1 分阶段验收标准（Definition of Done）

| 阶段 | 核心可验证验收项 |
| :--- | :--- |
| **Phase 2.1** | 1. `0003` 原生增量迁移在空库与 Phase 1 存量库无损升级，存量节点/资源关联/标签评分/双链完整、`PRAGMA foreign_key_check` 通过，且升级后新增/修改/删除节点时 FTS5 索引同步正常；节点标量外键作为视觉槽位唯一事实源，支持已有附件转封面/图标、同图多槽位、替换与取消指定，非图片资源被拒绝，历史 `AuditLog` 回滚覆盖新增视觉字段。<br>2. 画廊支持横/竖版式切换与优雅回退；有图标时固定显示于卡片左上角标题上方与详情页标题旁，无图标时排版不塌陷。<br>3. 标签筛选栏选中与清除标签时，左侧 `<TagIcon>` 在空心禁用态与实心可点击态之间切换，右侧全部 `#tag` 胶囊零像素水平位移。<br>4. 详情页支持从白名单 `LibraryRoot` 浏览挂载本地文件、展示并编辑 `external_id` 与 `string_list` 字段；`linked` 可执行文件仅限本机回环访问弹出防误触确认后启动，`managed` 可执行文件禁止 `host-open` 直接执行，非本机 LAN 访问返回 `403`；协议安全分两条独立校验：① `external_ref.url` 存储层仅接受合法 `http`/`https` 绝对链接（拒绝 `javascript:`、`data:`、`file:` 等），② Steam 启动 URI 仅由前端受控构建器基于 `platform=steam` 与纯数字 AppID 生成 `steam://rungameid/<digits>`，不直接拼接存储 URL。<br>5. 外部 MCP 客户端（Streamable HTTP 与 stdio）可调用 `list_library_roots`、`browse_library_root`、`link_local_file`、`set_node_visuals`；路径穿越/符号链接逃逸被拦截；正式节点默认走 `Proposal`，物理删除硬红线测试继续通过。 |
| **Phase 2.2** | 1. 配置本地 Steam 白名单目录后，在断网环境下可一键解析 `libraryfolders.vdf`、`appmanifest_*.acf` 与 `librarycache`，通过传统平铺、新版语义子目录、纯哈希文件名（尺寸/宽高比兜底）及部分资产缺失四类离线测试夹具验证；生成含横竖封面、图标与启动信息的 `inbox` 游戏草稿，无法识别的视觉槽位允许为空而不阻断入库，自动跳过运行库工具项，重复导入幂等不产生重复节点。<br>2. `EventBus` 异步入库流水线具备异常隔离与防死循环机制，单插件失败不影响主服务；外部刮削器默认不静默外联，显式触发后正常产出 `Proposal`。 |
| **Phase 2.3** | 1. 设置页可配置并测试 OpenAI 兼容、Gemini 原生与本地 Ollama Provider，API Key 密文落盘且任意接口/日志均不泄漏明文；支持按 `fast_extract` / `copilot_chat` / `vision_caption` 路由。<br>2. Web 端副驾支持 SSE 流式输出、上下文引用当前节点与工具调用轨迹展示；副驾触发的所有写入默认生成 `inbox` 或 `Proposal` 供人类审批，达到 `max_tool_steps` 时安全终止。 |
| **Phase 2.4** | 1. 节点库支持 `Gallery` / `Table` / `Graph` 三视图无缝切换并共享 FTS5、类型、标签与 1-10 评分筛选条件。<br>2. Table 视图支持列显示定制与排序；`GET /api/v1/graph` 遵循节点上限与局部子图聚焦参数，Graph 视图流畅渲染节点、图标与关系边标签并支持点击跳转详情。 |
| **全局工程质量** | 后端新增核心逻辑、安全边界与 MCP 工具均补充 Pytest 自动化测试并通过；Ruff 静态检查无报错；前端 TypeScript 类型检查与生产构建（`npm run build`）零报错。 |

### 5.2 审阅与验收准入规则（Review Gate Policy）

沿用 [docs/architecture.md](architecture.md) 第 6.1 节既定分级准入规则，并在本次方案前置评审及各子阶段验收中统一执行：

- **阻断准入 / 阻断验收（P0 / P1）**：影响程序正常运行、引发数据损坏或覆盖、造成凭据/路径敏感信息泄露、存在本地文件误删或未授权执行风险、或绕过既有权限与安全边界的缺陷，必须全部修复并通过对应自动化回归测试。
- **不阻断验收（P2）**：常规个人使用场景下不影响核心可用性与数据安全的改进建议（如代码结构微调、非关键路径的边缘场景打磨、视觉细节优化等），记录为后续迭代参考项，不阻拦方案批准或里程碑签收。
