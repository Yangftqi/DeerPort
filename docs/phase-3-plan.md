# DeerPort v2 Phase 3 目标与实施方案

| 文档属性 | 内容 |
| :--- | :--- |
| **项目名称** | DeerPort（v2） |
| **文档版本** | v0.3（Phase 3 实施草案 — 已吸收 Round 1 文档评审全部 P1/P2 修订项，待复审与用户确认，尚未进入编码） |
| **适用范围** | Phase 3 全周期（Phase 3.0 ~ Phase 3.3） |
| **前置基线** | Phase 2 全周期完成态（含 `0001`~`0004` 数据库迁移、双视觉画廊/表格/图谱视图、`steam_local_importer`、BYOK 多模型路由与 Web 端流式副驾） |
| **审阅层级** | `hobby`（个人兴趣开源软件，务实工程范围，禁止过度工程化） |
| **网络边界** | 仅本机（`127.0.0.1` / `::1`）与家庭/个人可信局域网（LAN），明确不向公网暴露 |
| **核心技术栈** | Python 3.14 / FastAPI / SQLAlchemy 2 / SQLite (WAL + FTS5) / Alembic / Official MCP Python SDK (`mcp==2.4.1`) / React 19 + TypeScript + Vite 6 + Tailwind CSS v4 + TanStack Query + PWA |

---

## 1. 阶段定位、总体目标与设计原则

### 1.1 核心产品定位回归

**DeerPort v2** 的核心定位是**「本地优先（Local-First）、局域网可信、AI 原生且具备完整插件扩展能力的通用数字资产与游戏/软件总控台」**，而非绑定于单一平台的 Steam 管理器或重度图谱笔记工具。

在前两阶段的实地使用与架构复盘中，暴露出四类亟待在 Phase 3 集中解决的问题与演进缺口：
1. **核心残留耦合与非高频视图负担**：前端多处硬编码 `steam://` 启动逻辑与“Steam 离线导入”特权按钮，同时维护着日常使用频率偏低的图谱视图（Graph View）；
2. **启动入口单一，难以覆盖第三方启动器**：节点缺少平台无关的启动目标与默认启动项机制，无法将本体 `.exe` 或第三方 Mod/增强启动器（如《RimWorld》的 `RimSort.exe` / `RimPy.exe`、《红色警戒 3》日冕启动器 `CoronaLauncher.exe`）设为画廊与表格的一键默认启动动作；
3. **AI 入库与视觉资产绑定存在断点**：一方面，外部 MCP 客户端尚未打通「本地文本线索侦察 → 联网寻源 → Vault 托管落盘」闭环；另一方面，实地测试表明，当前通过 `link_local_file` 或审批提案挂载图片时，仅写入 `node_resources.role`（如 `cover_landscape` / `cover_portrait` / `icon`），仍需二次手工点击或发起第二轮 `set_node_visuals` 提案才能真正更新节点视觉指针；
4. **插件系统尚停留在骨架期**：Phase 1/2 仅具备基础清单加载与固定内置参考插件，尚未建成面向用户与 AI 协作的完整插件分类、标准打包格式（`.dpplugin`）、动态热启停、安全导入/卸载、骨架打包导出、声明式外观主题扩展以及受控 MCP 插件工作流。

### 1.2 Phase 3 总体目标

Phase 3 遵循**「先做架构减法与插件底座，再落地启动总控与 AI 一步式入库闭环，最终建成完整插件包生态工具链」**的递进顺序，拆分为四个职责清晰、可逐段验收的子阶段：

1. **Phase 3.0 — 架构减法（去图谱）、插件核心契约底座与 Steam 平台解耦（优先执行）**：
   - 彻底移除前后端图谱视图，保留底层双链模型与详情页双链能力，聚焦「画廊」与「高密度表格」双视图；
   - 建立标准插件分类体系（`categories`）、增强型 `manifest.json` 契约、版本化宿主扩展 SDK（`PluginContext`）与运行时热启停刷新机制；
   - 剥离前后端核心模块中的 Steam 强绑定硬编码，将 `steam_local_importer` 降级重构为平权内置插件。
2. **Phase 3.1 — 通用启动目标与自定义默认启动项（Launch Targets & Third-Party Launchers）**：
   - 落地 `node_launch_targets` 数据模型与节点级默认启动项，接入 `launch_provider` 插件扩展点，统一支持本体 `.exe`、第三方 Mod 启动器与经白名单校验的外部平台协议一键拉起，并严格区分持久化配置与提供方插件实时可用性。
3. **Phase 3.2 — AI + MCP「本地侦察 → 智能联网寻源 → 一步式封面自动绑定 → Vault 托管入库」完整闭环**：
   - 全链路落地**一步式封面与图标自动绑定**（`auto_bind_visual` / `overwrite_visual`），并在 `Proposal` 模式下实现“资源挂载 + 视觉绑定”单提案原子事务审批与回滚；
   - 新增安全只读 `read_local_text_preview`、全路径防 SSRF 的 `import_remote_image`（及可选 `upload_managed_image`）与可选内置的纯静态 Windows `.exe`/`.ico` 图标提取增强。
4. **Phase 3.3 — 完整插件包生态工具链（`.dpplugin` 规范、全生命周期管理、声明式外观主题与受控 MCP 插件能力）**：
   - 确立标准 `.dpplugin`（UTF-8 ZIP）打包规范与强制 `checksums.json` 一致性校验；
   - 交付 Web/API/CLI 插件不可变暂存导入、权限预览、Windows 安全的串行覆盖升级与失败回滚、动态启停、安全移除至回收站、一键打包导出与按分类骨架生成；
   - 上线纯声明式 `appearance` 外观主题扩展引擎（CSS Custom Properties 白名单注入，零脚本 XSS）；
   - 交付受控 MCP 插件工具（`list_plugins`、`scaffold_plugin_package`、`export_plugin_package`、`propose_install_plugin`、`propose_toggle_plugin`），统一封堵静默 RCE 提权路径。

### 1.3 设计原则与不可松动的安全红线

- **Local-First 优先本地资产**：始终优先复用本地已有缓存、目录图片与可选静态提取图标；仅在本地缺失且由用户/AI 主动触发寻源时拉取远程视觉资产，并一律落盘至本地 `Vault` 实现永久离线可用。
- **核心平台中立、能力插件化**：DeerPort 核心层不偏向任何单一商店或内容平台；外部库导入、平台协议与启动器适配、声明式外观主题均通过统一插件契约平等注册。
- **单一事实源（SSOT）与权限收敛**：REST API、外部 MCP 客户端（Streamable HTTP / stdio）、内置 Web 副驾与插件 SDK 共享同一套核心服务、权限校验与审计回滚体系。
- **不可逾越的安全硬红线**：
  1. 严禁向任何 AI / MCP 暴露宿主机物理文件删除能力或本地可执行文件拉起能力；
  2. 本机启动（`host-open`）严格限定回环地址（`127.0.0.1` / `::1`）、`linked` 白名单目录与二次确认弹窗，严禁执行 `managed` 托管目录内的可执行文件；
  3. 远程图片抓取严格实施全路径 SSRF 防护（拦截私有/回环/链路本地/保留网段与重定向绕过）并拒绝 SVG 与伪装可执行文件；
  4. **绝对防静默 RCE 红线**：**任何 AI / MCP 身份——无论持有普通权限、`write:direct`、`admin:plugins` 或任意组合 Scope——均绝不允许直接安装、覆盖升级或启用 `python_inproc` 可执行插件**；仅允许提交高危审批提案，且提案批准执行端点必须强制校验独立的 Web 端人类所有者会话（`require_owner_session`），严禁接受任何 MCP / API Token 替代人类会话审批。

---

## 2. Phase 3.0 — 架构减法（去图谱）、插件核心契约底座与 Steam 解耦

### 2.1 彻底去除图谱模式（Graph View Removal）

#### 2.1.1 清理范围清单

| 层级 | 待移除 / 改造目标 | 具体变更要求 |
| :--- | :--- | :--- |
| **前端组件** | `frontend/src/features/nodes/NodesGraphView.tsx` | 完整删除该组件文件及其专属依赖/样式（若存在仅图谱使用的第三方库一并从 `package.json` 清理） |
| **节点库主页面** | `frontend/src/features/nodes/NodesPage.tsx` | 1. 移除 `NodesGraphView` 引入、`graphCenterId`/`graphDepth`/`graphQuery` 状态与查询分支；<br>2. 将 `NodesViewMode` 收敛为 `"gallery" \| "table"`，顶部视图切换器改为「画廊 \| 表格」；<br>3. 对 `localStorage` 持久化视图键执行兼容清洗：读取到历史残留值 `"graph"` 或非法值时，自动静默回退至 `"gallery"` 并覆写修正，确保升级后零白屏 |
| **前端 API 客户端** | `frontend/src/lib/api.ts` | 移除 `api.getGraph` 方法及 `GraphNode`、`GraphEdge`、`GraphResponse` 等图谱专属类型定义 |
| **后端路由与服务** | `backend/src/deerport/api/v1/nodes.py`<br>`backend/src/deerport/services/node_service.py` | 移除 `GET /api/v1/graph` 路由、`NodeService.get_graph` 实现及相关辅助方法与响应模型 |
| **后端测试** | `backend/tests/test_phase2_4_graph.py` | 删除图谱专属测试文件；核查其余测试集确保无残留 `GET /api/v1/graph` 调用 |

#### 2.1.2 明确保留的底层双链能力

本次减法**仅移除图谱可视化视图与图谱聚合接口**，完整保留以下底层知识关联能力：
- SQLite `node_links` 表结构与全部存量双链记录（不删表、不丢数据）；
- 保存 `markdown_body` 时的 `[[wiki-link]]` 自动解析与增量同步机制；
- 显式双链增删 API、MCP `link_nodes` 工具与 `Proposal` 双链审批流；
- 节点详情页（`NodeDetailPage.tsx`）的正向/反向双链关系列表展示与点击跳转。

---

### 2.2 插件功能分类体系、核心 Manifest 契约与宿主扩展 SDK

在现有插件内核（`backend/src/deerport/plugins/manifest.py`、`kernel.py`、`sdk.py`）基础上，Phase 3.0 率先确立平台无关的插件分类、声明式契约与宿主扩展接口，为 3.1（启动器扩展）、3.2（视觉自动绑定与资产提取）与 3.3（完整插件包工具链与外观扩展）奠定统一基础。

#### 2.2.1 插件功能分类体系（Plugin Categories）

在 `manifest.json` 中引入标准多值分类字段 `categories: list[str]`（允许单个插件声明多个分类，如 Steam 内置插件同时属于 `external_library` 与 `launch_provider`），前端设置页据此提供按分类筛选、分组展示与差异化能力卡片渲染：

| 分类标识 | 中文名称 | 核心职责与典型场景 | 运行时形态支持 |
| :--- | :--- | :--- | :--- |
| **`appearance`** | 外观与主题扩展 | 声明式配色/CSS Variables、字体栈、圆角、卡片视觉预设、自定义静态图标包（纯声明式注入，杜绝任意 JS XSS） | `declarative`（纯声明式，无 Python 代码） |
| **`external_library`** | 外部库与平台支持 | Steam、GOG、Epic、itch.io、DLsite、本地媒体/电子书库目录扫描与批量同步导入 | `python_inproc` |
| **`launch_provider`** | 打开方式与启动器支持 | 平台协议 URI 构造（受控 `allowed_schemes`）、第三方 Mod 启动器探测（如 RimSort/CoronaLauncher）、模拟器或特定文件打开方式适配 | `declarative`（纯协议模板）或 `python_inproc`（含探测钩子） |
| **`media_adapter`** | 媒体解析与资产处理 | 缩略图生成、文件元数据抽取、`.exe`/`.ico` 静态图标提取、特殊格式预览适配 | `python_inproc` |
| **`metadata_scraper`** | 元数据与视觉资产刮削 | 按名称或外部 ID 检索外部数据源，输出候选元数据与视觉资产提案（显式触发） | `python_inproc` |
| **`automation_hook`** | 自动化钩子与流水线 | 订阅 `EventBus` 异步事件（如 `resource.created`、`node.created`），编排自动化整理与提案生成 | `python_inproc` |

#### 2.2.2 向插件暴露的核心宿主扩展接口与信任边界（Host Extension Points & Capability SDK）

> [!IMPORTANT]
> **`python_inproc` 信任边界声明**：`python_inproc` 运行时定位为**「用户显式信任的宿主机原生扩展（User-Trusted Host-Native Extension）」**，与 DeerPort 主服务运行在同一 Python 进程内。`manifest.json` 中的 `permissions` 与内核注入的版本化 `PluginContext` 属于**宿主 SDK 调用授权与能力透明声明契约**，**不构成面向不可信任意 Python 代码的操作系统级或解释器级沙箱**（无法阻断已加载代码直接调用 Python 标准库或宿主模块）。因此，真正的前置防线在于 5.2 / 5.4 节规定的“零静默导入 + 人类 Web 端显式审签确认”；面向不可信代码的强进程隔离运行时（`subprocess_rpc`）按计划排期至 Phase 4。

宿主统一通过 `PluginContext` 向合规插件暴露以下稳定、版本化的扩展接口（规范插件应仅通过 `PluginContext` 交互而避免耦合底层表结构）：

| 扩展域 | 宿主暴露接口 / 契约 | 权限授权与契约保障 |
| :--- | :--- | :--- |
| **节点与资源核心能力** | `search_nodes(...)`、`list_external_ref_index(platform_key)`、`stage_inbox_node(...)`、`submit_proposal(...)`、`import_local_file_to_vault(...)`、`import_remote_image(...)`（受限）、`auto_bind_visual(...)` | 经由 `PluginContext._require(perm)` 强校验声明权限（如 `nodes:read`、`fs:read_library_roots`、`proposals:create`、`net:import_remote_image`）；`proposals:create` 仅允许写入自身创建的 `inbox` 草稿或提交待审批 `Proposal`；`import_remote_image` 复用核心 SSRF 防护与 Pillow 校验 |
| **外部库导入扩展点（`external_library`）** | `ctx.register_importer(capability_id, handler)`；清单声明 `requires_library_root`、`input_schema` 与标准返回摘要 `{created_count, skipped_count, proposed_count, message}` | 设置页据此动态生成导入入口与参数表单，彻底消除按特定 `plugin_id` 写死前端按钮 |
| **打开方式与启动扩展点（`launch_provider`）** | 1. 声明式 `platform_spec` / `launch_spec`（注册 `platform_key`、`id_pattern`、`allowed_schemes`、`launch_uri_template`、`store_url_template`、`launch_label`）；<br>2. 可选 `ctx.register_launch_detector(capability_id, handler)`：扫描已挂载白名单目录自动识别第三方启动器或主程序候选（仅返回建议） | 内核严格拦截危险协议（`javascript:`、`data:`、`vbscript:`、`file:`、`cmd:` 等）；`id_pattern` 执行正则 `fullmatch` 防注入；SDK 不暴露任何宿主进程拉起接口 |
| **外观扩展点（`appearance`）** | 声明式 `appearance_spec`（Theme Token 协议，指向包内经路径受限解析的 `theme.json` 或内嵌映射表，涵盖主色、表面色、文字色、边框、圆角、字体栈、卡片阴影/比例预设与静态图标路径） | 仅放行前端白名单 CSS Custom Properties（`--dp-*`）与经校验的安全值（拒绝 `url(javascript:...)`、`expression()` 或任意外部远端 CSS 注入），零 JS 执行风险 |
| **媒体处理与元数据扩展点（`media_adapter` / `metadata_scraper`）** | `ctx.register_adapter(...)`、`ctx.register_scraper(...)` | 适配器输出元数据/缩略图经由统一 StorageService 路径校验与 Vault 落盘；刮削器默认需显式启用/手动触发，不静默外联 |
| **事件总线扩展点（`automation_hook`）** | `ctx.on_event(event_name, handler, priority=50)` | 需显式声明 `events:subscribe:<event_name>` 权限；沿用 Phase 2.2 异常隔离、并发信号量与 `origin` 防重入循环保护 |

---

### 2.3 Steam 强绑定解耦与内置插件平权重构

1. **现有硬编码剥离清单**：
   - `frontend/src/lib/externalLinks.ts`：移除 `buildSteamLaunchUri` 及 `getSafeExternalHttpUrl` 中的 Steam 数字 AppID 硬编码；重构为平台无关的通用 `resolvePlatformActions(extRef, platformRegistry)`，动态读取后端下发的已启用平台注册表（`GET /api/v1/plugins/platforms` 或并入 `GET /api/v1/plugins`）；
   - `frontend/src/features/nodes/NodesPage.tsx`、`NodesTableView.tsx`、`NodeDetailPage.tsx`：移除所有对 `buildSteamLaunchUri` 与固定“Steam 启动”文案的硬编码依赖（统一交由平台契约与 3.1 的默认启动项驱动）；
   - `frontend/src/features/settings/SettingsPage.tsx`：彻底移除 `steamImportMutation` 与硬编码「Steam 离线导入」特权按钮，改为基于后端返回的全部已启用 `external_library` 导入器清单动态渲染“运行导入器”操作与 JSON Schema 参数表单（复用 `SchemaFormRenderer`）。
2. **内置 `steam_local_importer` 降级平权**：
   - 更新 `backend/builtin_plugins/steam_local_importer/manifest.json`，标注 `categories: ["external_library", "launch_provider"]`，声明 `platform_spec`（`platform_key: "steam"`、`id_pattern: "^\\d+$"`、`allowed_schemes: ["steam"]`、`launch_uri_template: "steam://rungameid/{id}"`、`store_url_template: "https://store.steampowered.com/app/{id}/"`）与 `requires_library_root: true`；
   - 当用户在设置页禁用 `deerport.builtin.steam-local-importer` 时，`PluginKernel` 动态卸载其导入器与 Steam 平台协议注册，前端自动不再呈现 Steam 专属导入入口与协议启动模板（既有节点及 `external_ref` 数据保持无损）。
3. **内置 `local_media_kit` 同步对齐新规范**：
   - 标注 `categories: ["external_library", "media_adapter", "automation_hook"]` 并声明 `requires_library_root: true`，使全部内置插件均以同等公民身份接入新内核。

---

## 3. Phase 3.1 — 通用启动目标与自定义默认启动项（Launch Targets & Third-Party Launchers）

### 3.1 业务场景与痛点

一款游戏或桌面软件常存在多个合法启动入口，且日常最常用的入口往往并非官方平台协议：
- **第三方 Mod 启动器**：如《RimWorld》日常使用 `RimSort.exe` / `RimPy.exe`，《上古卷轴/辐射》使用 `ModOrganizer.exe`；
- **大型 Mod / 整合包独立启动器**：如《红色警戒 3》日冕 Mod 使用 `CoronaLauncher.exe`；
- **多来源混合资产**：官方平台协议（由已启用 `launch_provider` 插件提供）、本地游戏本体 `.exe`、绿色便携软件、模拟器快捷脚本或 Web 应用入口。

### 3.2 数据模型与 SSOT 设计

为保证资源解绑时无悬空引用、列表页零 N+1 查询开销、提供方插件状态可追溯，并与 `Proposal` / `AuditLog` 回滚机制完全兼容，采用**「独立启动目标表 `node_launch_targets` + 节点默认指针 `nodes.default_launch_target_id`」**方案：

| 表 / 字段 | 类型与约束 | 语义说明 |
| :--- | :--- | :--- |
| **`node_launch_targets`**（新增表） | — | 存储归属于某节点的显式启动目标列表 |
| `id` | `VARCHAR(32)` PK | 启动目标唯一标识 |
| `node_id` | `VARCHAR(32)` FK `nodes.id` `ON DELETE CASCADE` | 所属节点 ID |
| `target_type` | `VARCHAR(32)` NOT NULL | 枚举：`linked_executable` \| `external_uri` |
| `label` | `VARCHAR(120)` NOT NULL | 自定义显示标签（如 `RimSort Mod 启动器`、`日冕启动器`、`通过 Steam 启动`） |
| `resource_id` | `VARCHAR(32)` NULL FK `resources.id` `ON DELETE CASCADE` | 仅 `linked_executable` 使用；指向已挂载至当前节点的白名单 `linked` 本地可执行文件 |
| `uri` | `VARCHAR(1024)` NULL | 仅 `external_uri` 使用；经安全协议白名单校验的外部启动链接 |
| `platform_key` | `VARCHAR(64)` NULL | 非 `http`/`https` 平台协议目标必填；标识对应平台键 |
| `provider_plugin_id` | `VARCHAR(128)` NULL | 非 `http`/`https` 平台协议目标**强制持久化记录**；追溯提供该协议模板的 `launch_provider` 插件 ID |
| `sort_order` | `INTEGER` DEFAULT `0` | 详情页启动项列表排序 |
| `created_at_utc` / `updated_at_utc` | `DATETIME` NOT NULL | UTC 时间戳 |
| **`nodes.default_launch_target_id`**（新增列） | `VARCHAR(32)` NULL FK `node_launch_targets.id` `ON DELETE SET NULL` | **默认启动项唯一事实源（SSOT）**，指向该节点当前选定的默认启动目标 |

#### 3.2.1 一致性、共享资源节点级清理、协议安全与提供方实时可用性

1. **归属与共享资源的节点级清理（Detach vs Delete 严格区分）**：
   - `nodes.default_launch_target_id` 必须归属于当前 `node_id`；
   - **解除节点资源挂载（Detach `NodeResource`）**：当节点 `X` 解除对资源 `Y` 的挂载时，服务端在同一事务内**仅删除同时满足 `node_id == X AND resource_id == Y` 的 `node_launch_targets` 记录**，并仅在节点 `X` 的 `default_launch_target_id` 指向上述被删记录时将其置为 `NULL`；其他同样挂载了共享资源 `Y` 的节点的启动目标与默认指针保持完全不受影响；
   - **删除资源记录（Delete `Resource`）**：仅当 `resources` 表中的物理/索引记录本身被删除时，才由外键 `ON DELETE CASCADE` 全局清理所有节点引用该资源的启动目标（并由 `ON DELETE SET NULL` 清空对应 `default_launch_target_id`）；
   - 上述节点级清理逻辑由统一服务方法实现，供资源解绑端点与 `AuditLog` 回滚共同复用。
2. **`linked_executable` 校验**：
   - 目标 `resource_id` 必须已挂载至当前节点、满足 `storage_mode == "linked"`（严禁将 `managed` 上传文件设为可执行启动目标）且命中受允许的可执行文件扩展名集合。
3. **`external_uri` 协议白名单与提供方追溯**：
   - 经 `urllib.parse.urlsplit` 解析，严格拒绝 `javascript:`、`data:`、`vbscript:`、`file:`、`blob:`、`about:`、`cmd:` 等危险协议及含控制字符的畸形 URI；
   - 仅放行两类协议：① 当前已启用 `launch_provider` 插件显式声明的 `allowed_schemes`（且符合对应 `platform_key` 模板校验，创建时强制写入 `provider_plugin_id` 与 `platform_key`）；② 合法绝对 `http://` / `https://` 链接（`provider_plugin_id` 可为空）。
4. **持久化配置与提供方插件实时可用性解耦**：
   - 每次构建 `NodeSummary` / `NodeDetail` 响应及触发启动前，均基于当前已启用的平台注册表重新核验显式 `external_uri`（非 `http`/`https`）的 `provider_plugin_id`、协议与模板；
   - 若提供方插件已被禁用、移除，或升级后其模板/协议不再匹配当前 URI：
     - **保持用户的持久化启动目标记录与 `nodes.default_launch_target_id` 完好不动**（不自动删除用户配置，也**严禁静默回退至其他可执行文件或继续触发已撤销协议**）；
     - 响应中返回 `available: false` 与结构化 `unavailable_reason`（如 `PROVIDER_PLUGIN_DISABLED`、`PROVIDER_PLUGIN_REMOVED`、`PROTOCOL_TEMPLATE_MISMATCH`）；
     - 前端据此禁用对应画廊/表格启动按钮，并通过提示引导用户重新启用该插件或在详情页切换其他默认启动项；插件重新启用且模板匹配后自动恢复可用。
5. **无显式默认项时的零配置回退链**：
   - 仅当 `nodes.default_launch_target_id` 为 `NULL` 时，若节点 `properties.external_ref` 命中当前已启用 `launch_provider` 插件的 `launch_uri_template`，自动解析为虚拟默认项（`is_fallback: true`，`available: true`，如 `通过 Steam 启动`）；对于多 `.exe` 本地目录不做盲目自动猜测，避免误选卸载程序，引导用户在详情页一键设为默认。

### 3.3 后端接口、审计回滚与前端交互

- **后端 API**：
  - `GET / POST / PATCH / DELETE /api/v1/nodes/{node_id}/launch-targets`（创建支持 `set_as_default: bool = False` 一步设为默认）；
  - `PATCH /api/v1/nodes/{node_id}` 支持切换 `default_launch_target_id` 或 `clear_default_launch_target: true`；
  - `NodeSummary` 单次预加载返回精简 `default_launch_target` 摘要（含 `id`、`target_type`、`label`、`resource_id`、`display_name`、`normalized_rel_path`、`uri`、`platform_key`、`provider_plugin_id`、`is_fallback`、`available`、`unavailable_reason`），保持零 N+1 开销；
  - `node_snapshot` 与 `AuditLog` 纳入启动目标与默认指针快照，支持一键回滚；**绝不向 MCP 暴露任何本地可执行文件触发接口**。
- **前端交互与安全执行边界**：
  - **节点详情页（`NodeDetailPage.tsx`）**：在每个 `linked` 可执行文件条目与外部平台启动入口旁提供「设为默认启动」一键切换；支持挂载跨目录第三方启动器（如独立存放的 `RimSort.exe` / `CoronaLauncher.exe`）并自定义显示标签；若某显式协议启动目标因提供方插件禁用/移除处于 `available: false`，展示状态徽章与原因提示；
  - **画廊卡片底部（`NodesPage.tsx`）与表格行（`NodesTableView.tsx`）**：统一读取 `default_launch_target` 渲染「启动」按钮，悬停 `title` 与 `aria-label` 明确显示目标名称（如 `启动: RimSort.exe`、`启动: CoronaLauncher.exe` 或 `通过 Steam 启动`）；当 `available === false` 时禁用按钮并显示引导文案，严禁触发已失效协议；
  - **本机执行安全守卫**：触发 `linked_executable` 时继续走 `POST /api/v1/resources/{resource_id}/host-open`（强制 `require_owner_session` + `settings.allow_host_open` + `127.0.0.1` / `::1` 回环限定 + `LibraryRoot` 白名单校验 + `managed` 禁执）；非本机 LAN 访问时前端自动禁用并提示「仅限宿主机本机启动」；本机点击后弹出轻量化二次确认弹窗（明示目标标签、文件名与相对路径）。

---

## 4. Phase 3.2 — AI + MCP「本地侦察 → 智能联网寻源 → 一步式封面自动绑定 → Vault 托管入库」完整闭环

### 4.1 设计理念

Phase 3.2 面向多来源绿色软件、独立游戏、同人作品与冷门单机资产，打通**「Local-First 优先本地侦察与本地缓存 → 本地缺失时由 AI 按特征定向联网寻源 → 视觉资产安全落盘本地 Vault 并一步自动绑定封面/图标」**的端到端自动化闭环，确保所有视觉资产永久离线可用。

---

### 4.2 一步式封面与图标自动设置（One-Step Automatic Visual Slot Binding）

#### 4.2.1 实地测试暴露的问题
在 Phase 2 实测中，通过 MCP `link_local_file`（或经审批的 `attach_resource` 提案）为节点挂载本地封面图或图标时，即便调用方已明确指定 `role = "cover_landscape" | "cover_portrait" | "icon"`，系统仅在 `node_resources` 表中建立了附件关系，并未自动更新 `nodes.cover_resource_id`、`nodes.cover_portrait_resource_id` 或 `nodes.icon_resource_id`。这导致用户或 AI 必须额外执行一次人工点击或发起第二轮 `set_node_visuals` 提案，显著拉长整理链路。

#### 4.2.2 全链路一步式自动绑定方案

1. **统一服务层参数与语义**：
   在 `NodeService` / `StorageService` 统一视觉挂载入口中新增两个标准参数：
   - `auto_bind_visual: bool = True`：当挂载资源的 `mime_type.startswith("image/")` 且 `role` 属于 `{"cover_landscape", "cover_portrait", "icon"}` 时，自动尝试将其绑定至节点对应的标量外键（`cover_landscape` -> `cover_resource_id`、`cover_portrait` -> `cover_portrait_resource_id`、`icon` -> `icon_resource_id`）；
   - `overwrite_visual: bool = False`：默认**仅在目标视觉槽位当前为空（`NULL`）时自动填充**，避免意外覆盖用户已精心挑选的现有封面/图标；当调用方或用户显式传入 `overwrite_visual=True` 时，则替换为新图片（旧图片仍保留在 `node_resources` 附件列表中，遵循 Phase 2.1 SSOT 约定）。
2. **全入口一致覆盖**：
   一步式自动绑定规则统一生效于以下全部资产入库路径：
   - MCP 工具 `link_local_file`；
   - MCP 工具 `import_remote_image`（及可选 `upload_managed_image`）；
   - 本地 `.exe` / `.ico` 静态图标提取（若启用该可选增强）；
   - Web 端节点详情页「上传文件」与「从本地库挂载」弹窗（当用户选择角色为横版封面/竖版封面/图标时默认勾选“自动设为当前封面/图标”，已有封面时明确提示是否覆盖）；
   - `external_library` 导入插件与 `PluginContext.auto_bind_visual` 宿主接口。
3. **`active` 节点单提案原子事务审批与回滚**：
   - 当对 `active` / `archived` 正式节点在默认 `Proposal` 模式下调用 `link_local_file` 或 `import_remote_image`（且携带 `role` 属于视觉槽位、`auto_bind_visual=True`）时，不再拆分为两个割裂的提案；
   - 系统统一生成单条增强型 `attach_resource` / `import_remote_image` 提案（复用现有 `proposals` 表，`payload_json` 与 `diff_preview_json` 同时包含资源挂载信息、来源 URL/路径、缩略图预览及目标视觉槽位变更 Diff）；
   - 用户在 Web 收件箱点击一次「批准」后，服务端在**同一个 SQLite 事务**内原子完成“资源挂载 + 视觉槽位绑定”，并将合并后的完整 `before_snapshot` 与 `after_snapshot` 写入 `AuditLog`，支持单步一键回滚。

---

### 4.3 安全只读 MCP 工具：`read_local_text_preview`

使任意经授权的外部 MCP 客户端与内置 AI 副驾能够在不越权接触宿主机任意路径的前提下，安全读取游戏/软件目录内的文本线索（如 `.url` 商店快捷方式、含 `RJxxxxxx` 编号的日文 `readme.txt`、`.nfo`、`info.json`、`steam_appid.txt`、`.ini`/`.cfg`）。

| 属性 | 规范定义 |
| :--- | :--- |
| **工具名** | `read_local_text_preview` |
| **注解 / 所需 Scope** | `read_only` / `read:resources` |
| **输入参数** | `root_id: str`、`rel_path: str`、`max_bytes: int = 16384`（**严格整数范围 `1 <= max_bytes <= 16384`**）、`encoding: Literal["auto", "utf-8", "cp932", "gb18030", "utf-16"] = "auto"`（可选显式编码重试） |
| **输出字段** | `root_id`、`rel_path`、`size_bytes`、`read_bytes`、`truncated: bool`、`detected_encoding: str`、`encoding_uncertain: bool`、`redacted: bool`、`content: str`（**严禁返回宿主机绝对路径**） |

**强制安全校验、脱敏与解码规范**：
1. **严格输入参数边界**：在 MCP 输入 Schema 与共享服务层同时校验 `max_bytes` 必须为整数且满足 **`1 <= max_bytes <= 16384`**；传入 `<= 0`、`> 16384` 或非法类型时直接返回 `400 VALIDATION_ERROR`，确保底层文件句柄 `read(n)` 绝不接收 `<= 0` 参数。
2. **双路径白名单与防逃逸校验**：
   - 复用 `resolve_safe_path_under_root`（`realpath` 校验），拦截 `..` 穿越、越界符号链接、已禁用 `LibraryRoot` 以及目录/特殊文件；
   - 对**请求的 `rel_path` 与 `realpath` 解析后的真实目标文件名同时执行**纯文本扩展名白名单与敏感文件黑名单校验，防止同白名单目录内的符号链接指向敏感文件绕过检查：
     - 允许扩展名白名单：`.txt`、`.url`、`.nfo`、`.md`、`.json`、`.ini`、`.cfg`、`.toml`、`.yaml`、`.yml`、`.xml`（及可选精确文件名 `README` / `CHANGELOG`）；
     - 拒绝敏感文件名/扩展名黑名单：`.env`、`.env.*`、`*.key`、`*.pem`、`*.p12`、`*.pfx`、`id_rsa*`、`credentials.json`、`*secret*`、`*token*`。
3. **二进制伪装防护**：仅读取前 `max_bytes` 字节；若在非 UTF-16 BOM 文件中检测到空字节 `\x00` 或异常高比例不可打印控制字符，立即拒绝返回 `400 BINARY_FILE_NOT_SUPPORTED`。
4. **BOM 优先、截断安全与 CJK 歧义处理解码**：
   - 优先检测文件头 BOM（`UTF-8 BOM`、`UTF-16 LE BOM`、`UTF-16 BE BOM`），再进入启发式探测（`utf-8` -> `cp932` / `gb18030`）；
   - 当读取到达 `max_bytes` 触发截断（`truncated == True`）时，使用增量解码器（`codecs.getincrementaldecoder`）或裁剪尾部不完整多字节序列（最多 1~3 字节），避免因恰好截断在多字节字符中间导致合法编码解码失败；
   - 当 `cp932`（Shift-JIS）与 `gb18030` 均可无错解码时，基于轻量字符集合理性评分（日文平/片假名分布 vs 简体高频汉字分布及控制字符/异常半角片假名惩罚）择优，若置信度接近则标记 `encoding_uncertain: true`，允许调用方通过显式 `encoding` 参数按需重试。
5. **统一输出脱敏与异常隔离边界**：
   - 返回给 MCP 前，正文必须经过统一脱敏管道：
     - 替换匹配宿主机已配置 `LibraryRoot` / `Vault` / 数据目录真实路径以及可识别的 Windows 盘符路径（`[A-Za-z]:\\...`）、UNC 路径（`\\\\...`）与 POSIX 系统绝对路径前缀为 `[REDACTED_HOST_PATH]`；
     - 对常见凭据赋值与令牌模式（如 `password=`、`passwd=`、`token=`、`api_key=`、`secret=`、`private_key=`、`Authorization: Bearer ...`）的值段替换为 `[REDACTED_SECRET]`（当整篇文本主要为高置信度凭据载荷时直接拒绝返回），并置 `redacted: true`；
   - 所有文件系统与 IO 异常统一经领域错误映射返回安全错误码与通用提示，**严禁向 MCP 泄漏原始 `OSError`、宿主机物理路径或堆栈信息**；
   - *说明*：文件名黑名单与正则脱敏属于纵深防御措施，不宣称能够 100% 识别任意自定义格式的机密文本。

---

### 4.4 受控 MCP 工具：`import_remote_image`（及可选 `upload_managed_image`）

| 工具名 | 注解 / 所需 Scope | 功能描述 |
| :--- | :--- | :--- |
| **`import_remote_image`** | `write_safe` / 默认 `write:proposals`，直写需 `write:direct` | 安全抓取远程 `http`/`https` 图片并持久化至本地 `Vault`（SHA-256 自动去重 + 生成缩略图），支持一步指定 `node_id`、`role`、`auto_bind_visual` 与 `overwrite_visual` 完成挂接与视觉槽位绑定 |
| **`upload_managed_image`**（可选） | `write_safe` / 默认 `write:proposals`，直写需 `write:direct` | 接收调用方提供的 Base64 小图字节，复用完全相同的体积、Pillow 真实格式校验、Vault 去重、一步式自动绑定与提案审批边界 |

#### 4.4.1 纵深安全防线（SSRF 与恶意文件防御）

独立封装 `RemoteMediaFetchService` 执行全部出站拉取与图像校验：
1. **协议与 URL 限制**：仅放行 `http://` 与 `https://`（拒绝 `file:`、`ftp:`、`gopher:`、`data:` 等）；禁止 URL 内嵌明文凭据；默认仅放行标准 `80` / `443` 端口（支持配置显式扩展）；
2. **全路径 SSRF 防护（含 DNS 重绑定与重定向绕过防御）**：
   - 发起请求前解析目标主机的**全部** IPv4 与 IPv6 记录，逐条用 `ipaddress` 校验（IPv4-mapped IPv6 如 `::ffff:127.0.0.1` 须拆包校验）：严格拒绝回环、RFC1918 私网、链路本地（`169.254.0.0/16` / `fe80::/10`）、CGNAT（`100.64.0.0/10`）、多播、保留段与未指定地址，**存在任一非法记录即整条拒绝**；
   - 关闭 HTTP 客户端自动跳转，采用**手动逐跳重定向循环**（上限 `MAX_REDIRECTS = 3`），每一跳均重新执行 URL、协议与 DNS+IP 校验；
   - TCP/TLS 连接阶段固定使用已校验 IP 并保留原始 `Host` 头与 TLS SNI 校验，消除 DNS Rebinding（TOCTOU）绕过窗口；
3. **超时与最大体积硬上限**：连接超时 `5s`、读超时 `10s`、整次请求总超时 `20s`；硬上限 `10 MB`（先验 `Content-Length`，流式分块读取实时累加超限即断连并清理临时文件）；
4. **Pillow 真实图像校验与解压炸弹防护**：
   - 显式设置 `Image.MAX_IMAGE_PIXELS`（如 `25_000_000`）防止高压缩比解压炸弹耗尽内存；
   - 通过 Pillow 魔数与 `verify()` 验证真实格式，仅放行光栅白名单（`PNG`、`JPEG`、`WEBP`、`GIF`、`ICO`、`BMP`），**严格拒绝 `SVG`（防 XSS）及 HTML/脚本/可执行伪装文件**；
   - 以服务端识别的真实格式重写扩展名与 `mime_type` 后写入 `Vault` 并基于 `sha256` 去重。

#### 4.4.2 权限、单提案原子审批与审计边界

- **`inbox` 草稿节点**：`write:proposals` 即可直接存入 Vault、挂载并按 `auto_bind_visual` 绑定视觉槽位，写入 `AuditLog`（记录 `source_url`、`sha256`）；
- **`active` / `archived` 正式节点**：默认安全模式将校验通过的图片存入 Vault 资源记录并生成**单条原子 `Proposal`**（附来源 URL、目标视觉槽位、是否覆盖标记与 Vault 缩略图预览），用户在 Web 收件箱一次审批即可完成挂接与绑定；仅当 `direct_write=True` 且 Token 持有 `write:direct` 时才允许直写并记录完整 `before/after` `AuditLog` 支持一键回滚；
- **物理删除红线不变**：任何情况下均严禁 AI 删除已有磁盘文件或物理清空 Vault。

---

### 4.5 本地可执行文件静态图标提取增强（可选增强能力 / Optional Enhancement）

> [!NOTE]
> 本节能力明确界定为 Phase 3.2 的**可选增强能力**，未启用或顺延实现时**不阻断 Phase 3.2 验收签收**。

面向无公开联网资料的冷门工具、汉化单机整合包或自制绿色软件，可在 `local_media_kit`（`media_adapter` 分类）或 `StorageService` 中按需启用离线保底图标提取：
- **纯静态只读解析红线（绝不执行目标程序）**：`.ico` 直接经 Pillow 提取最高清 RGBA 帧；Windows `.exe` 仅采用纯静态 PE 资源节二进制读取（解析 `RT_GROUP_ICON` / `RT_ICON`）并经 Pillow 转为标准 PNG 落盘至 `Vault`（SHA-256 去重），**严禁调用任何会加载或执行目标 `.exe` 的系统 API**；
- 跨平台容错：在非 Windows 系统同样支持纯静态读取，解析失败或无图标资源时优雅返回 `icon_extracted: false`；
- 触发路径：Web 详情页对已挂载 `linked` `.exe` / `.ico` 提供「提取图标并自动设为节点图标」按钮（复用一步式视觉绑定）；并可选提供受控 MCP 工具 `extract_local_executable_icon`（严格限定白名单 `linked` 资源与 `inbox`/`Proposal`/`write:direct` 策略）。

---

### 4.6 端到端标准 AI Agent 推荐工作流

```mermaid
flowchart TD
    S1["1. 本地侦察 (Local Recon)\nlist_library_roots -> browse_library_root\nread_local_text_preview (脱敏 + 多编码读取线索)"]
    S2["2. 节点定位与创建\nsearch_nodes -> create_node / update_node\n按需挂载本体或第三方启动器"]
    S3{"3. 本地视觉资产检查\n(Local-First)"}
    S4A["本地复用分支 (零外网请求)\nlink_local_file (auto_bind_visual=true)\n或可选静态提取 .exe / .ico 图标至 Vault"]
    S4B["联网寻源与 Vault 入库分支\n按语种检索权威源 (DLsite / VNDB / Bangumi / itch.io / 官网)\nimport_remote_image (防 SSRF + 格式校验 + 去重 + auto_bind_visual=true)"]
    S5{"4. 统一挂载、自动绑定与审批落地"}
    S6A["默认安全模式 (write:proposals)\ninbox 草稿直接落盘 / active 节点生成单条原子 Proposal\n(含预览图、来源信息与槽位 Diff)"]
    S6B["受信任直写 (write:direct)\n单事务生效 + 完整 AuditLog\n支持一键回滚"]

    S1 --> S2
    S2 --> S3
    S3 -- "本地已有可用封面/图标" --> S4A
    S3 -- "本地缺失封面或图标" --> S4B
    S4A --> S5
    S4B --> S5
    S5 -- "默认策略" --> S6A
    S5 -- "显式授权直写" --> S6B
```

---

## 5. Phase 3.3 — 完整插件包生态工具链、外观扩展与 MCP 受控插件能力

Phase 3.3 在 3.0 奠定的分类体系与宿主 SDK 之上，补齐标准打包格式、不可变暂存导入、Windows 安全的串行升级、声明式外观主题渲染及严格防 RCE 的 MCP 插件协作链路，使 DeerPort v2 的插件系统在 Phase 3 基本成型。

### 5.1 标准插件包格式规范（`.dpplugin` / `.zip` Archive Standard）

定义官方插件分发与交换归档格式 **`.dpplugin`**（实质为标准 UTF-8 编码 ZIP 压缩包，同时兼容上传标准 `.zip` 扩展名）：

```text
my-plugin-1.0.0.dpplugin (UTF-8 ZIP)
├── manifest.json          # [必需] 插件元数据、分类、运行时、权限、能力与扩展规格声明
├── checksums.json         # [必需] 包内除自身外全部常规文件的 POSIX 规范化相对路径与 SHA-256 校验清单
├── plugin.py              # [按运行时可选] runtime == "python_inproc" 时的包内入口模块（或包内子目录）
├── theme.json             # [可选] runtime == "declarative" / appearance 分类时的声明式主题 Token 定义
├── assets/                # [可选] 静态图标、预览缩略图等只读静态资源（禁止脚本文件）
└── README.md              # [可选] 插件说明、配置指南与变更日志
```

> [!NOTE]
> **`checksums.json` 的安全边界说明**：内置 `checksums.json` 为标准插件包的**必需文件**，用于保障归档内容完整性与防意外损坏/局部篡改一致性校验，**不构成密码学来源身份认证或数字签名**。

#### 5.1.1 增强型 `manifest.json` 关键字段契约

```json
{
  "schema_version": "1",
  "plugin_id": "deerport.community.midnight-theme",
  "name": "Midnight Slate Theme",
  "version": "1.0.0",
  "min_deerport_version": "2.3.0",
  "categories": ["appearance"],
  "runtime": "declarative",
  "entry": null,
  "permissions": [],
  "capabilities": [],
  "config_schema": {},
  "appearance_spec": {
    "theme_file": "theme.json",
    "mode": "dark",
    "preview_swatches": ["#0f172a", "#1e293b", "#38bdf8"]
  },
  "platform_spec": [],
  "launch_spec": {}
}
```

- `runtime` 支持两类 Phase 3 正式运行时：
  - **`declarative`（纯声明式，零可执行代码）**：适用于外观主题、纯平台协议模板与静态配置预设，不加载任何 Python 代码；
  - **`python_inproc`（用户显式信任的宿主机原生 Python 扩展）**：需声明包内 `entry`（如 `plugin:register`），须经人类 Web 端高危警示审签后方可安装或启用；
  - 原 `subprocess_rpc` / `mcp_bridge` 继续在 Schema 中作为保留枚举位（排期 Phase 4）。

#### 5.1.2 统一包内路径受限解析、导入安全与完整性校验规则

服务端在预检、安装、导出与运行期访问任何插件文件时，必须通过统一的 **`PluginPackageService` 与共享路径受限解析器（`resolve_safe_path_under_plugin_root`）** 执行以下硬性校验：

1. **归档防攻击校验**：
   - 严防 **Zip Slip**：拒绝任意含绝对路径、Windows 盘符前缀、`..` 上级目录段、空路径或规范化后发生碰撞的压缩条目；
   - **拒绝压缩包内符号链接**（校验 ZIP `external_attr` 的 POSIX `S_IFLNK` 标志位）；
   - **防 Zip Bomb**：限制单包最大压缩体积（如 `10 MB`）、解压后累计总大小硬上限 **`20 MB`**、单包最大文件数量硬上限 **`200`** 个，按流式累计解压字节数，超限立即中止并清理临时目录。
2. **强制 `checksums.json` 一致性校验**：
   - 归档内必须存在 `checksums.json`；其键集合必须与归档中**除 `checksums.json` 自身外的全部常规文件（POSIX 规范化相对路径）集合严格完全相等**；
   - 缺少 `checksums.json`、漏登文件、存在未登记额外文件、规范化路径冲突/重复键或任一文件实际 SHA-256 不匹配，一律拒绝导入；
   - 导出打包时自动忽略源目录中已有的旧 `checksums.json`，并基于实际打入归档的文件重新计算生成最新清单。
3. **清单与标识冲突校验**：
   - 严格使用 Pydantic 校验 `manifest.json`（含 `schema_version`、`min_deerport_version`、`categories` 白名单、`plugin_id` 正则 `^[a-z0-9][a-z0-9._-]{2,120}$`）；
   - **防内置插件劫持**：严禁外部包使用与 `builtin_plugins/` 相同或 `deerport.builtin.*` 前缀的 `plugin_id`；
   - 静态扫描文件清单：若 `runtime == "declarative"` 却夹带 `.py` / `.js` / `.mjs` / `.html` / 可执行文件，直接拒绝；若 `runtime == "python_inproc"`，标记 `contains_executable_code = true` 并列出全部 `.py` 文件与 SHA-256 供审核；**预检、预览与提案阶段严禁 `import` 或执行任何插件 Python 代码**。
4. **全路径受限解析（Manifest 引用、静态资产、入口模块与源码导出）**：
   - 清单内全部文件引用（`appearance_spec.theme_file`、`entry` 对应文件路径、静态资产 `rel_path`）均须经共享解析器校验严格位于插件根目录内；
   - `declarative` 静态资源端点（`/api/v1/plugins/{plugin_id}/assets/{rel_path}`）仅允许打开经校验位于包根目录内的常规文件；
   - `python_inproc` 的 `entry` 必须严格解析至已批准插件根目录内的真实 Python 文件/子包（通过 `importlib.util.spec_from_file_location` 绑定包内文件），**严禁回退至全局 `sys.path` 解析任意已安装模块**；
   - 递归源码目录打包导出时，对遍历到的**每一项文件与子目录**均校验 `realpath` 位于源根目录内，且**显式拒绝符号链接（symlink）与 Windows 目录联接/重解析点（junction / reparse point）**。
5. **来源与目录严格隔离**：
   - 内置插件目录 `backend/builtin_plugins/` 运行期只读（数据库记录 `source_type = "builtin"`）；
   - 用户安装插件统一落盘至 `data/plugins/<plugin_id>/`（数据库记录 `source_type = "user_installed"`、`installed_version`、`package_sha256`、`installed_content_sha256`、`installed_at_utc`）。

---

### 5.2 完整插件生命周期管理（不可变暂存、串行升级回滚、启停、移除与导出）

| 生命周期操作 | 接口与入口 | 核心行为与安全机制 |
| :--- | :--- | :--- |
| **1. 动态开关（Enable / Disable）** | Web 设置页开关<br>`PATCH /api/v1/plugins/{plugin_id}` | 仅限人类所有者 Web 会话对可执行插件执行启用；即时切换启停状态并同步刷新 `PluginKernel`（Capability Registry、`EventBus` 订阅、已注册启动协议与声明式外观主题）；禁用内置或用户插件后，关联能力与平台协议即时下线，关联的显式启动项按 3.2.1 保留配置并标记 `available: false` |
| **2. 不可变暂存预检与手动安装（Inspect & Install）** | Web 设置页「导入插件包」<br>`POST /api/v1/plugins/packages/inspect`<br>`POST /api/v1/plugins/packages/install` | 1. **预检与不可变暂存**：上传 `.dpplugin`/`.zip` 完成全部静态安全与 `checksums.json` 校验后，将包副本持久化为宿主管理的**不可变只读暂存对象**（`data/staging/plugins/<staging_id>.dpplugin`），返回 `staging_id`、`package_sha256`、分类、是否含 Python 代码、声明权限清单与文件列表（全过程绝不 `import` 任何代码）；<br>2. **显式警示确认**：若为 `python_inproc`，UI 醒目警示该插件将在宿主机 Python 进程权限下运行；<br>3. **绑定校验安装**：安装接口仅消费指定 `staging_id` 并重新校验 `package_sha256` 与 `checksums.json`，原子安装至 `data/plugins/<plugin_id>/` 并记 `AuditLog` |
| **3. Windows 安全的串行覆盖升级与失败回滚（Overwrite Upgrade）** | 覆盖已安装同 `plugin_id` 用户插件时自动触发 | 严格执行 6 步串行受保护切换：<br>① 在**同文件系统**暂存目录 `data/plugins/.staging/<op_id>/` 完成解包与全套静态/哈希校验；<br>② 获取按 `plugin_id` 粒度的进程内串行操作锁，并快照记录旧版本、`PluginConfig` 数据库记录与原 `enabled` 状态；<br>③ 卸载旧版运行态能力、`EventBus` 订阅与外观注册；<br>④ 将现有 `data/plugins/<plugin_id>` 移动至同文件系统可恢复备份路径 `data/plugins/.backup/<plugin_id>-<op_id>`（处理 Windows 文件锁检测；若移动失败则直接中止并恢复旧运行态）；<br>⑤ 将已校验的新目录移入 `data/plugins/<plugin_id>`，在事务内更新 `plugin_configs` 元数据，并按原开关状态或用户选择加载注册新插件；成功后清理 `.backup` 与 `.staging`；<br>⑥ **全链路回滚**：第 ④~⑤ 步任意环节失败（含 Windows 文件占用锁失败、新插件注册异常、或 DB 提交失败），立即撤销部分注册、清理残余新目录、从 `.backup` 恢复旧目录、还原数据库记录并在原为启用态时恢复旧插件运行态，严禁留下半覆盖目录 |
| **4. 安全移除（Uninstall / Remove）** | Web 设置页移除按钮<br>`DELETE /api/v1/plugins/{plugin_id}` | 1. 仅允许移除 `source_type == "user_installed"` 插件；`builtin` 内置插件仅可禁用不可删（`403 BUILTIN_PLUGIN_PROTECTED`）；<br>2. 获取单插件操作锁，先停用并完整卸载运行期能力、事件订阅与激活外观主题；<br>3. 二次确认后将插件目录移入安全回收站 `data/trash/plugins/<plugin_id>_<timestamp>/`，可选保留或清理历史 `config_json` |
| **5. 一键打包导出与按分类生成骨架（Export & Scaffold）** | Web 按钮 / REST API / CLI<br>`POST /api/v1/plugins/{plugin_id}/export`<br>`POST /api/v1/plugins/packages/scaffold`<br>`deerport plugin export / scaffold` | 1. **导出**：遍历目标插件目录（全路径校验且拒绝 symlink/junction），自动过滤 `__pycache__`、`.pyc`、`.pyo`、`.DS_Store`、`Thumbs.db` 及旧 `checksums.json`，校验 `manifest.json` 后全新生成 `checksums.json` 并输出标准 `.dpplugin`；<br>2. **按分类生成骨架**：按所选分类（`appearance` / `external_library` / `launch_provider` / `media_adapter` / `metadata_scraper` / `automation_hook`）一键生成带完备 `manifest.json`、最小示例文件、`README.md` 与 `checksums.json` 的可直接导入 `.dpplugin` 骨架包 |

---

### 5.3 声明式外观主题系统（`appearance` 分类落地）

- **纯声明式安全注入**：前端定义受控 CSS Custom Properties 白名单映射表（覆盖背景/表面色、主强调色、次级文字色、边框色、圆角半径、字体栈、画廊卡片阴影与密度预设等 `--dp-*` 变量）；
- **安全值校验**：后端经共享路径受限解析器读取包内 `theme_file` 后，校验并下发已激活 `appearance` 插件的 Token 映射表（严格正则校验合法色值、长度值、受限字体名与安全枚举，拒绝任何外联 `url(...)`、`expression()` 或脚本片段；静态图标资源经 `/api/v1/plugins/{plugin_id}/assets/{rel_path}` 仅输出包内经校验的光栅图片）；
- **前端动态生效与热切换**：应用根层读取当前激活的外观插件列表并在 `:root` 动态注入 CSS 变量；禁用或移除插件时即时回退默认主题，零页面刷新、零脚本执行风险；
- **Web 设置页分类视图**：设置页插件中心支持按 `全部 | 外观 | 外部库 | 启动器 | 媒体处理 | 刮削器 | 自动化` 分类筛选分组，清晰标识来源（`内置` / `已安装`）、运行时类型（`纯声明式` / `宿主机 Python 扩展`）与权限徽章。

---

### 5.4 MCP 插件管理与导入/生成能力（统一防 RCE 与不可变审批绑定）

为支持“由 AI 协助查询、生成骨架、打包草案或发起插件提案，同时将全部可执行代码授权严格收敛于人类 Web 会话”的安全工作流，在 `ToolRegistry` 中暴露以下受控 MCP 工具：

| 工具名 | 注解 / 所需 Scope | 功能描述 | 强制安全边界与不可变绑定 |
| :--- | :--- | :--- | :--- |
| **`list_plugins`** | `read_only` / `read:nodes` 或 `read:plugins` | 列出全部已安装插件的 `plugin_id`、名称、版本、来源、`categories`、启停状态、运行时类型与能力清单 | 仅返回结构化元数据，严禁返回宿主机绝对磁盘路径 |
| **`scaffold_plugin_package`** | `write_safe` / `write:proposals` | 按指定分类模板生成标准 `.dpplugin`（含强制 `checksums.json`）草案包存入宿主不可变暂存区 | 仅写入只读暂存对象并返回 `staging_id`、`package_sha256`、文件清单与校验摘要，**绝不安装或导入执行** |
| **`export_plugin_package`** | `write_safe` / `write:proposals` | 将已安装插件或白名单 `LibraryRoot` 内源码目录打包为标准 `.dpplugin` 存入宿主不可变暂存区 | 强制校验 `LibraryRoot` 白名单、每项 `realpath` 归属且拒绝 symlink/junction，仅输出至暂存区，不触发加载执行 |
| **`propose_install_plugin`** | `write_safe`（高危提案） / `write:proposals` | 指向白名单 `LibraryRoot` 中的 `.dpplugin` 或暂存区 `staging_id`，预检并提交安装/覆盖升级提案（`action_type = "install_plugin"`） | 1. **不可变暂存绑定**：若来源为 `LibraryRoot`，预检时立即复制并锁定为宿主只读暂存对象 `staging_id`，提案持久化绑定 `staging_id`、`package_sha256`、`plugin_id`、`version`、`runtime`、权限摘要与操作类型（`install`/`upgrade`）；审批执行时**仅消费该不可变暂存对象并复验哈希，绝不回读原 `LibraryRoot` 路径**；<br>2. **统一防 RCE 红线**：对 `python_inproc` 插件，**任何 MCP Token（含 `write:direct`、`admin:plugins` 或任意组合 Scope）均绝不允许直接安装或绕过审批**，必须由独立的人类 Web 所有者会话在收件箱查看权限与宿主机权限警示后确认批准；同一提案仅可原子消费一次，拒绝重放 |
| **`propose_toggle_plugin`** | `write_safe`（高危提案） / `write:proposals` | 提交启用或禁用指定插件的提案（`action_type = "toggle_plugin"`） | 1. **内容摘要绑定**：`enable` 提案强制绑定目标插件当前的精确 `version` 与已安装代码内容摘要 `installed_content_sha256`；审批执行时若版本或目录内容摘要已变化，立即拒绝并要求重新提交审批；<br>2. **统一防 RCE 红线**：启用 `python_inproc` 插件同样严禁任何 MCP Token 直写或替代审批，必须由人类 Web 所有者会话显式确认；提案审批端点严格拒绝 MCP Token |

> [!IMPORTANT]
> **`admin:plugins` Scope 定位澄清**：`admin:plugins` 若作为管理型 API Token Scope 保留，仅限用于显式允许的**非代码执行类管理操作**（如查询插件诊断、修改非可执行配置项等），**绝不具备绕过 `python_inproc` 安装、升级或启用人类 Web 审批门禁的权限**。

---

## 6. 数据库迁移、提案事务与向后兼容策略

Phase 3 紧接 Phase 2 既有迁移链（`0001_initial_schema` -> `0002_node_tag_rating` -> `0003_node_visual_assets` -> `0004_llm_and_copilot`），规划两次严格遵循 SQLite 原生增量 DDL 的非破坏迁移：

| 迁移版本 | 所属阶段 | 变更内容 | 向后兼容保障 |
| :--- | :--- | :--- | :--- |
| **`0005_node_launch_targets`** | Phase 3.1 | 1. 纯增量新建 `node_launch_targets` 表（含 `provider_plugin_id` 与 `platform_key`）及索引（`ix_node_launch_targets_node_id`、`ix_node_launch_targets_resource_id`）；<br>2. 原生增量 DDL：`ALTER TABLE nodes ADD COLUMN default_launch_target_id VARCHAR(32) REFERENCES node_launch_targets(id) ON DELETE SET NULL` 并单独建索引，**严禁使用 `batch_alter_table` 重建 `nodes` 表**；<br>3. 末尾执行 `PRAGMA foreign_key_check` | 不触碰 `nodes`、`node_links`、`node_resources`、`proposals`、`audit_logs` 既有数据与 FTS5 触发器；既有含 `external_ref` 的 Steam 节点自动经由 `launch_provider` 契约回退保持一键启动可用 |
| **`0006_plugin_registry_metadata`** | Phase 3.3 | 对既有 `plugin_configs` 表执行原生增量 `ALTER TABLE ADD COLUMN`：补充 `source_type`（`VARCHAR(32)` 默认 `'builtin'`）、`installed_version`（`VARCHAR(32)` NULL）、`package_sha256`（`VARCHAR(64)` NULL）、`installed_content_sha256`（`VARCHAR(64)` NULL）、`installed_at_utc`（`DATETIME` NULL） | 既有已保存的 `enabled` 与 `config_json` 完整保留；升级后内核启动自动同步回填内置与用户插件的 `source_type`、版本号与内容摘要 |

**复用既有 `proposals` 表（零结构修改）**：
- `proposals.target_node_id` 原生支持 `NULL`，`action_type` 为 `VARCHAR(32)`，因此 Phase 3.2 的合并原子提案（资源挂载 + 一步式视觉槽位绑定）与 Phase 3.3 的高危插件提案（`install_plugin` / `toggle_plugin`，持久化不可变 `staging_id`、`package_sha256`、`version`、`installed_content_sha256`）均直接复用 `proposals` 表，无需修改或重建提案表结构。

**迁移验证与备份规范**：
- `0005` 与 `0006` 均须通过**空库冷启动**与**Phase 2（`0004`）存量库无损升级**两类自动化测试，`PRAGMA foreign_key_check` 为空，并实际执行节点增删改校验 `nodes_fts` 全文索引同步正常；
- 升级前备份继续遵循 SQLite WAL 一致性指引：优先采用 `sqlite3.Connection.backup()` 导出一致快照，或停止全部 Web 服务与 stdio MCP 连接后再复制文件。

---

## 7. Phase 3 与 Phase 4 边界划分

为确保 Phase 3 聚焦核心体验闭环与实用插件体系建成，同时避免范围无序扩张，下表明确界定 Phase 3 主干与顺延至 Phase 4 的内容边界（原 [docs/architecture.md](architecture.md) 第 5 节中的生态深化与桌面壳事项顺延为 Phase 4，待本方案批准后同步修订路线图索引）：

| 维度 | 纳入 Phase 3 主干（本阶段交付） | 顺延至 Phase 4（生态拓展与可选桌面壳） |
| :--- | :--- | :--- |
| **视图与核心减法** | 彻底移除 Graph 图谱视图；保留双链底座；聚焦画廊与表格双视图（3.0） | 自定义富交互视图插件（依托 `ui_slot` 沙箱 iframe） |
| **插件系统与生态** | 完整建成实用插件体系：六大分类体系、`.dpplugin` 规范与强制 `checksums.json`、不可变暂存与 Windows 安全串行升级、动态热启停、安全移除至回收站、一键导出与按分类生成骨架、声明式 `appearance` 外观主题、版本化 `PluginContext` 宿主 SDK、统一防 RCE 的 MCP 插件工作流、Steam 平权重构（3.0 & 3.3） | 基于 Phase 3 插件契约按需开发更多具体第三方平台适配、导入与自动化刮削插件生态（GOG Galaxy、Epic Games、itch.io、DLsite、Bangumi、VNDB、本地模拟器/绿色软件目录导入器等）；前端 `ui_slot` 沙箱 `iframe` 与 `postMessage` 安全桥接；`subprocess_rpc` / `mcp_bridge` 外部强隔离运行时 |
| **启动总控能力** | 平台无关的 `LaunchTarget` 模型与节点级默认启动项，全面支持本地 `.exe`、第三方 Mod 启动器、受控外部协议一键拉起与提供方可用性实时联动（3.1） | 可选启动参数/工作目录高级自定义模板与跨设备使用统计（按需评估） |
| **AI + MCP 与资产入库** | 全链路**一步式封面/图标自动绑定**（含单提案原子审批）、`read_local_text_preview` 安全脱敏线索侦察、`import_remote_image` 防 SSRF 远程取图托管至 Vault（及可选 `upload_managed_image`）；*可选增强*：本地 `.exe`/`.ico` 纯静态图标提取（3.2） | 语义/向量混合检索（Hybrid Search：FTS5 + Embedding） |
| **互操作与多端形态** | 本地优先 FastAPI + 响应式 Web/PWA（局域网跨端） | 双向 Markdown 导出/同步插件；v1 HamsterBox `library.db` 历史数据迁移插件；可选轻量 Tauri 桌面壳封装与移动端 PWA 深度离线缓存 |

---

## 8. 建议实施分期、验证标准（DoD）与审阅准入规则

### 8.1 建议实施顺序与里程碑依赖

推荐按 **`Phase 3.0 -> Phase 3.1 -> Phase 3.2 -> Phase 3.3`** 四段有序推进，每个子阶段均可独立编译、迁移、执行自动化回归测试与双模型交叉审阅：

```mermaid
flowchart TD
    B0["前置基线: Phase 2 完成态 (含 0004 迁移)"]
    P30A["Phase 3.0a: 彻底移除图谱视图\n(删 NodesGraphView / GET /api/v1/graph / localStorage 回退)"]
    P30B["Phase 3.0b: 插件核心契约底座与 Steam 解耦\n(6 大分类 / 宿主 SDK / 动态导入 UI / Steam 插件平权)"]
    P31["Phase 3.1: 通用启动目标与自定义默认启动项\n(0005 迁移 / 第三方 Mod 启动器 / 提供方实时可用性 / 节点级解绑清理)"]
    P32A["Phase 3.2a: 一步式封面自动绑定 + 安全脱敏本地侦察\n(auto_bind_visual 原子提案 / read_local_text_preview 多编码与脱敏)"]
    P32B["Phase 3.2b: 防 SSRF 远程入库 (+ 可选静态提图标)\n(import_remote_image Vault 去重 / Proposal 预览 / 可选 .exe 提图标)"]
    P33A["Phase 3.3a: .dpplugin 强制校验规范与生命周期管理\n(0006 迁移 / 不可变暂存 / Windows 安全串行升级 / 卸载回收站 / 导出骨架)"]
    P33B["Phase 3.3b: 声明式外观主题与统一防 RCE 的 MCP 插件工具\n(appearance CSS 变量注入 / list & scaffold & propose_install 人类审签门禁)"]
    P4["后续演进: Phase 4\n(多平台插件生态 / ui_slot iframe 沙箱 / subprocess_rpc / 混合检索 / Tauri 壳)"]

    B0 --> P30A
    P30A --> P30B
    P30B --> P31
    P30B --> P32A
    P31 --> P32B
    P32A --> P32B
    P30B --> P33A
    P32B --> P33A
    P33A --> P33B
    P33B -. "Phase 3 验收签收后" .-> P4
```

### 8.2 分阶段验收标准（Definition of Done）

| 阶段 | 核心可验证验收项 |
| :--- | :--- |
| **Phase 3.0** | 1. 前后端图谱组件（`NodesGraphView.tsx`）、路由（`GET /api/v1/graph`）、服务逻辑与 `test_phase2_4_graph.py` 彻底清除；`localStorage` 残留 `graph` 时访问节点库平滑回退至 `gallery`；<br>2. 底层 `node_links` 表、`[[wiki-link]]` 解析同步与详情页双链关系列表回归全部通过；<br>3. `NodesPage.tsx`、`NodesTableView.tsx`、`NodeDetailPage.tsx`、`externalLinks.ts`、`SettingsPage.tsx` 零 `steam://` 与 Steam 专属按钮硬编码；<br>4. 插件内核支持六大分类声明与动态热启停；验证经由 `PluginContext` 发起的未声明权限 SDK 调用被 `PLUGIN_PERMISSION_DENIED` 拒绝、未审批代码绝不被 `import`、禁用插件后其注册的 Capability/EventBus 订阅与平台协议干净撤销（不声称进程内任意 Python 沙箱隔离）；设置页动态渲染已启用 `external_library` 导入器，`steam_local_importer` 平权运行。 |
| **Phase 3.1** | 1. `0005_node_launch_targets` 原生增量迁移在空库与 Phase 2 存量库无损升级通过，`PRAGMA foreign_key_check` 通过且 `nodes_fts` 同步正常；<br>2. 节点支持配置多个 `linked_executable`（含本体 `.exe`、`RimSort.exe`、`CoronaLauncher.exe`）与 `external_uri` 启动目标及切换/清除默认项；<br>3. **共享资源节点级解绑回归**：两节点共享挂载同一 `linked` 可执行文件并各自设为默认启动项，解除 Node A 挂载后仅清空 Node A 启动目标与默认指针，Node B 保持完好不受影响；<br>4. **提供方插件实时可用性回归**：为节点设置显式平台协议默认启动项后，依次验证禁用、重新启用、移除与升级提供方插件——禁用/移除/不匹配时保留用户配置与 `default_launch_target_id`，返回 `available: false` 与明确原因，前端禁用启动按钮且不静默回退或触发失效协议；重新启用后恢复可用；<br>5. 本机回环触发 `linked_executable` 经二次确认正常启动，非本机 LAN 访问严格返回 `403` 且前端禁用，`managed` 禁执；`external_uri` 拦截 `javascript:`/`data:`/`file:`/`vbscript:`；`AuditLog` 回滚覆盖启动项变更；MCP 不暴露执行能力。 |
| **Phase 3.2** | 1. **一步式封面与图标自动绑定**：通过 `link_local_file`、`import_remote_image`、Web 上传/本地挂载或（若启用）静态图标提取挂载图片且 `role` 为 `cover_landscape`/`cover_portrait`/`icon` 时，默认填充空槽位，`overwrite_visual=True` 时覆盖；`active` 节点走 `Proposal` 在单条提案批准的同一事务内原子完成挂载与绑定，且 `AuditLog` 一键回滚准确恢复；<br>2. **`read_local_text_preview` 边界、脱敏与解码回归**：<br>&nbsp;&nbsp;- 参数边界：覆盖 `max_bytes = -1`、`0`、`16385`（返回 `400 VALIDATION_ERROR`）与精确 `16384`；<br>&nbsp;&nbsp;- 路径与敏感防护：拦截 `..` 穿越、越界软链、非白名单扩展名、同白名单根目录内符号链接指向敏感文件（如 `.env`）与二进制伪装；<br>&nbsp;&nbsp;- 脱敏与异常隔离：覆盖普通文件名内含宿主机绝对路径被脱敏、普通 `settings.ini` 含 `api_key=`/`password=` 被脱敏或拒绝、读取异常映射不泄漏 `OSError`/物理路径/堆栈；<br>&nbsp;&nbsp;- 编码与截断：覆盖 BOM 优先（UTF-8/UTF-16）、Shift-JIS（`cp932`）、GBK/GB18030、中日文编码歧义处理及多字节字符中间截断回归测试；<br>3. **`import_remote_image` 安全矩阵**：覆盖拒绝非 `http`/`https`、回环、RFC1918 私网、链路本地、IPv4-mapped IPv6、HTTP 302 跳转内网绕过、超时与 10MB 截断、拒绝 SVG/HTML/伪装可执行体、Vault SHA-256 去重、`inbox` 直写 / `active` 带预览单提案 / `write:direct` 回滚 / 物理删除红线；<br>4. **可选增强能力说明**：静态 `.exe`/`.ico` 图标提取标记为可选增强，若启用须通过纯静态无进程执行夹具测试；未启用不阻断 Phase 3.2 验收；<br>5. **端到端集成断言**：完成端到端模拟 AI+MCP 闭环测试，并显式验证当本地目录已存在可用视觉资产时，`import_remote_image` 调用次数为 `0`。 |
| **Phase 3.3** | 1. `0006_plugin_registry_metadata` 原生增量迁移无损升级通过，准确记录 `source_type`、版本、`package_sha256` 与 `installed_content_sha256`；<br>2. **强制 `checksums.json` 与归档防攻击测试**：覆盖缺失 `checksums.json`、未登记额外文件、缺失已登记文件、SHA-256 不匹配、Zip Slip、包内符号链接、超 20MB / 200 文件炸弹、伪造 `deerport.builtin.*` 冲突、`declarative` 夹带脚本，以及 export -> re-import 闭环；<br>3. **统一包内路径受限测试**：覆盖清单引用越界（如 `theme_file` 指向 `..`）、静态资产端点越界请求、全局模块 `entry` 劫持尝试（拒绝回退全局 `sys.path`）、源码导出目录内含 symlink/Windows junction 逃逸拦截；<br>4. **Windows 安全串行升级与回滚测试**：覆盖覆盖升级成功、新版注册失败回滚、目录移动/文件占用锁模拟失败回滚、以及 DB 提交失败回滚，确认绝无半覆盖残留；覆盖移除至 `data/trash/plugins/` 与内置禁删 `403`；<br>5. **声明式外观主题（`appearance`）**：加载示例主题即时生效白名单 `--dp-*` 变量，拒绝非法 CSS 注入，禁用/移除即时还原；设置页按六大分类筛选分组；<br>6. **统一防 RCE 与不可变审批绑定测试**：<br>&nbsp;&nbsp;- 验证普通 Token、`write:direct`、`admin:plugins` 及任意组合 Scope 均无法通过 MCP 直接安装、升级、启用 `python_inproc` 插件，也无法调用提案审批端点代替独立 Web 人类会话；<br>&nbsp;&nbsp;- 验证预检后篡改 `LibraryRoot` 源文件不影响不可变暂存审批校验、审批前篡改已安装代码/版本导致 `enable` 提案被拒绝、重复/重放审批被拦截，以及预检与审批前零 Python 模块导入。 |
| **全局工程质量** | 1. 锁定依赖基线 **`Python 3.14`** 与 **`mcp==2.4.1`**，实施前通过 Streamable HTTP + stdio 双传输冒烟验证；<br>2. 后端全部新增业务、迁移、插件包安全、防 RCE、SSRF/协议/路径安全与 MCP 工具通过 `pytest` 自动化测试，`ruff` 静态检查零报错；<br>3. 前端单元测试（`vitest`）、TypeScript 类型检查（`tsc --noEmit`）与生产构建（`npm run build`）零报错。 |

### 8.3 审阅与验收准入规则（Review Gate Policy）

沿用 [docs/architecture.md](architecture.md) 第 6.1 节与 [docs/phase-2-plan.md](phase-2-plan.md) 第 5.2 节统一分级准入规则，并在本次方案评审及各子阶段（3.0 / 3.1 / 3.2 / 3.3）验收中严格执行：

- **阻断准入 / 阻断验收（P0 / P1）**：影响程序正常运行、引发数据损坏或覆盖、造成敏感路径/凭据泄露、存在 SSRF / Zip Slip / 静默 RCE / 协议注入 / 路径穿越 / 本地文件误删或未授权执行风险、或绕过既有权限与 `Local-First / LAN-only` 安全边界的缺陷，必须全部修复并通过对应自动化回归测试。
- **不阻断验收（P2）**：常规个人使用场景下不影响核心可用性与数据安全的改进建议（如代码结构微调、非关键路径的边缘场景优化、视觉细节打磨等），记录为后续迭代参考清单，不阻拦方案批准或里程碑签收。

---

## 9. 关键技术风险与缓解策略

| 风险项 | 潜在影响 | 缓解措施 |
| :--- | :--- | :--- |
| **AI/MCP 借插件导入实现静默 RCE 或审批调包（TOCTOU）** | 恶意提示注入诱导 Agent 生成/激活恶意 Python 插件，或在审批前后替换源文件/已安装代码 | 1. 统一防 RCE 红线：任何 MCP Scope（含 `write:direct` 与 `admin:plugins`）均禁止直接安装/升级/启用 `python_inproc` 或替代人类 Web 会话审批；<br>2. 预检立即固化不可变暂存对象 `staging_id` + `package_sha256`，审批仅消费暂存对象并复验哈希；`enable` 提案强绑定 `version` + `installed_content_sha256`；<br>3. 预检/预览阶段严禁 `import` 代码，并在 Web 确认 UI 明示 `python_inproc` 为宿主机同进程权限扩展。 |
| **恶意 `.dpplugin` 压缩包与包内路径越界（Zip Slip / 软链 / 全局模块劫持）** | 解压覆盖宿主机关键文件、读取包外机密文件、导出源码越权打包或劫持全局 Python 模块 | 强制 `checksums.json` 键集全等与 SHA-256 校验，限制 20MB / 200 文件；所有清单引用、静态资产、`entry` 绑定（`spec_from_file_location` 禁回退 `sys.path`）与递归导出共用同一路径受限解析器，拒绝 symlink 与 Windows junction。 |
| **Windows 覆盖升级遭遇文件占用锁导致插件损坏** | 目录替换中断产生半覆盖不可用目录或运行态/数据库不一致 | 同文件系统 `.staging` 预校验 + 单插件操作锁 + 先卸旧运行态再移入 `.backup` + 任意步骤失败自动从 `.backup` 与 DB 快照完整回滚。 |
| **`read_local_text_preview` 泄漏宿主机路径或配置文件凭据** | 文本线索文件或异常堆栈向外部 MCP 暴露磁盘结构与明文密钥 | 双路径（`rel_path` + `realpath`）校验防同根软链绕过；返回正文前统一脱敏宿主机绝对路径与常见凭据键值对；严格限制 `1 <= max_bytes <= 16384`；全部 IO 异常映射为无路径领域错误。 |
| **远程图片抓取遭遇 SSRF、DNS Rebinding 或恶意载荷（SVG / 炸弹）** | 探测局域网内其他服务、XSS 执行或耗尽服务端内存 | 每跳手动重定向校验全部解析 IPv4/IPv6 仅限公网地址且连接期固定 IP（保 SNI/Host）；超时 + 10MB 截断；拒绝 SVG 并配置 `Image.MAX_IMAGE_PIXELS` 上限与 Pillow 真实格式重命名落盘。 |
| **外观主题 CSS 注入 / 协议注入 / 停用插件遗留失效默认启动项** | 主题注入外联样式、危险协议拉起或静默误启动其他程序 | `appearance` 限定纯声明式 `--dp-*` 白名单与安全值正则；`external_uri` 双重白名单校验并持久化 `provider_plugin_id`，提供方停用/移除时保留用户配置但置 `available: false` 禁用触发。 |
| **图谱移除或共享资源解绑影响存量数据** | 历史 `localStorage` 停留在 `graph`，或解绑共享 `.exe` 误删其他节点启动项 | 前端自动将非法/废弃视图模式回退至 `gallery`；保留 `node_links` 表；资源解绑严格限定 `(node_id, resource_id)` 节点级作用域清理。 |
