# T78 · Web 风险批注清单一键分享给销售/售前卡（修订版）

> 状态：**已编码并过自动化验收（迭代一 · 第 1 周快赢项，待内网浏览器实机抽验后定版）** ｜ 优先级：**P1** ｜ 前置基线：`v2.0.38`（含 `T79` / `T77` `150f6e2`，397 pytest 核心回归基线；离线缺 `PRIVATE_API_KEY` 时 392 passed + 5 项既有环境检查）
> 需求来源：产品演示会录音 `output/合同意见.m4a`（09:05~13:55）& 纪要二-2

---

## 1. 背景与业务痛点

1. **业务分工错位痛点（客户领导在录音中重点阐述）**：
   - 把合同提交给系统审查的通常是**商务或法务**（1 个商务对接几十个销售），但真正拿着风险去和甲方/客户谈判、推动对方改条款的是**销售或售前**；
   - 带批注的完整 Word 文件篇幅长，销售/售前不习惯打开庞大 Word 后逐条点开气泡再回原文找原句复制发客户；
   - 相比之下，Web 详情页「检出风险清单」（`RiskCard.vue`）已汇总好**风险等级、条款位置、原文摘录、风险描述、修改建议、法律依据**，直观得多。
2. **客户明确诉求**：
   - 希望像分享聊天消息一样，把这份风险清单（全量、筛选后或勾选的条目）一键发给对应销售或售前，让对方**不需要打开完整 Word 文档**就能直接看风险、拿原文和建议去跟客户沟通。

---

## 2. 核心目标与显式不做边界

### 核心目标
1. **通道 A · 聊天消息级一键复制分享（0 门槛直接贴微信/企微）**：
   - 在 `ReviewDetailView.vue` / `RiskCard.vue` 增加「勾选条目」与「分享风险清单」入口：
     - 支持按「全部有效风险」「当前筛选结果（高/中/低/四大业务维度/关键词）」「仅高+中危」「手动勾选子集」组装结构化沟通话术；
     - 兼容**纯 HTTP 内网 IP 部署环境**（`navigator.clipboard` 不可用时自动降级 `readonly <textarea> + document.execCommand('copy')`），点击即复制并弹出提示，可直接粘贴发企业微信/微信。
2. **通道 B · 免登录受控只读分享短链（面向未开账号的销售/售前）**：
   - 支持生成带高熵随机 Token、可设有效期（24h / 7 天 / 30 天）和可选 4~6 位提取码的**只读风险清单短链**（`/share/{share_token}`）；
   - 销售/售前在公司内网打开链接后，无需登录即可查看**纯只读风险汇总页**（合同标题、我方立场、高/中/低统计、逐条风险的等级/条款/原文摘录/风险点/建议/依据），且**每条均带“一键复制本条”按钮**；
   - 发起人/管理员可在详情页查看当前任务的分享记录并随时**一键撤销**，所有创建/撤销操作写入审计日志。

### 明确不做（边界守卫）
- **免登录分享页绝不暴露完整原合同与内部系统入口**：只展示被选中/有效的风险清单摘要，不开放整份原合同下载、Redline 下载、AI 问答、误报写库或侧边栏导航。
- **不依赖公网域名**：分享链接基于 `window.location.origin` 动态拼接，纯内网 IP/端口下开箱即用。

---

## 3. 技术设计与改动明细

### §3.1 数据模型与后端路由（`backend/models.py` + `backend/database.py` + `backend/routers/shares.py`）
1. **新增 ORM 表 `report_shares`**（`backend/models.py`，并在 `backend/database.py` 顶部 import 与 `__all__` 中补充导出 `ReportShare`）：
   - `id`: Integer PK
   - `token`: String(64), unique, index（`secrets.token_urlsafe(24)`）
   - `task_id`: Integer, FK -> `review_tasks.id`（`ondelete='CASCADE'`）
   - `tenant_id`: Integer, FK -> `tenants.id`
   - `creator_id`: Integer, FK -> `users.id`（可空，由服务端 Bearer token 查库解析 `uid` 或按 `sub` 查库——查无此虚拟测试用户时置 `None` 防外键异常，不信任前端传参）
   - `title`: String(256)（默认取任务标题）
   - `selected_finding_ids`: JSON（`None` 表示全部非 `suppressed` 有效风险；非空数组时仅展示指定子集）
   - `domain_filter`: String(128)（可空，记录创建时筛选/范围说明）
   - `access_code_hash`: String(128)（可空；提取码去空白后空串按 `None` 无密码处理，非空限长 4~32 字符，存 `auth_mod.hash_password` 哈希，不存明文）
   - `expires_at`: DateTime（由 `expires_hours: int = Field(default=168, ge=1, le=2160)` 计算，支持 `24` / `168` / `720`，上限 90 天 = 2160 小时）
   - `revoked`: Boolean, default `False`
   - `view_count`: Integer, default `0`
   - `created_at`: DateTime, default `datetime.now`
2. **后端 API 端点（`backend/routers/shares.py`，并在 `backend/main.py` 挂载）**：
   - **`POST /api/tasks/{task_id}/shares`**：
     - 请求体 `ShareCreateRequest`：`{ finding_ids?: list[int] | null, domain_filter?: str | null, title?: str | null, expires_hours?: int = 168, access_code?: str | null }`；
     - 注入 `get_optional_user`；校验任务存在且 `status == 'done'`（非 `done` 返 `422`）；携带 Token 时校验非 `admin` 仅可分享本部门任务（跨部门 `403`）；
     - `finding_ids` 语义严格区分：`None` 表示全量有效风险；若显式传入空列表 `[]` 返回 `422`（“请至少选择 1 条风险项”，防误发整单）；若传入非空列表则校验全部归属该 `task_id` 并排除 `suppressed` 项（过滤后为空同样返回 `422`）；
     - 写审计 `action='create_share'`、`target=f'share:{share.id}'`（**严禁写入原始 `token` 或 `access_code` 明文**）；
     - 返回 `{ id, token, share_path, expires_at, has_access_code, finding_count, view_count, created_at }`。
   - **`GET /api/tasks/{task_id}/shares`**：列出当前任务未撤销的分享记录（含是否过期、访问次数、是否设提取码，绝不返回提取码明文或哈希），同样校验租户归属。
   - **`POST /api/shares/{share_id}/revoke`**（或 `DELETE /api/shares/{share_id}`）：将 `revoked = True`（校验租户归属或 `admin`，写审计 `action='revoke_share'`、`target=f'share:{share.id}'`）。
   - **`GET /api/shares/{token}`（严格公开只读端点，不挂载 `get_optional_user`）**：
     - 确保即使 `REQUIRE_AUTH=1` 或浏览器残留过期 Token 也可免登录访问；
     - **严格校验顺序**：① `token` 不存在 → `404`；② `revoked == True` 或 `expires_at <= datetime.now()` → `410`（已撤销或已过期人话提示）；③ 若设置了 `access_code_hash`：先校验按 `(token, client_ip)` 提取码失败限流（连续错 5 次锁定 5 分钟返回 `429`，参考 `backend/throttle.py` 机制），再从请求头 **`X-Share-Code`** 读取提取码（禁止走 URL Query 防写入访问日志）：
       - 未传请求头时直接用 **`JSONResponse(status_code=403, content={"detail": "请输入访问提取码", "need_access_code": True, "code_error": False})`**（禁止用 `HTTPException` 嵌套导致前端取不到顶层 `need_access_code`）；
       - 传错提取码时记录失败次数并返回 **`JSONResponse(status_code=403, content={"detail": "提取码错误，请重新输入", "need_access_code": True, "code_error": True})`**；
     - 校验通过后清除该 `(token, client_ip)` 失败计数、`view_count += 1`，过滤掉 `status == 'suppressed'` 且按 `selected_finding_ids` 筛选后的 `findings` 列表，**基于最终返回的 `findings` 子集实时计算 `high_count / medium_count / low_count`**（严禁直接抄 `ReviewTask` 整表缓存计数）；
     - 仅返回脱敏只读 DTO：`{ title, our_side, created_at, expires_at, domain_filter, high_count, medium_count, low_count, findings }`，每条 finding 仅含 `id / severity / category / domain / status / clause_no / rule_name / quote / message / suggestion / legal_basis`（仅放行 `status != 'suppressed'`）。
3. **任务删除外键联动与迁移对齐**：
   - 在 `backend/routers/tasks.py` 的 `delete_task` 中，在 `session.delete(task)` 前同步执行 `session.query(ReportShare).filter_by(task_id=task_id).delete()`（与清理 `QaSession` 同事务），防止 PostgreSQL 外键约束报错 500。
   - 在 `scripts/migrate_sqlite_to_pg.py` 的 `TABLE_ORDER` 中将 `('report_shares', ReportShare)` 紧跟加在 `review_tasks` 之后（不擅动无关既有表），同步更新 `tests/test_migrate_sqlite_to_pg.py`。

### §3.2 前端公开路由底座改造（关键防坑）
1. **`frontend/src/router/index.ts`**：
   - 注册公开路由 `{ path: '/share/:token', name: 'share-view', component: ShareView, meta: { public: true, title: '合同风险分享清单' } }`；
   - **必须修改 `router.beforeEach`**：在“1. 已登录访问 `/login`”之后、“2. 未登录重定向 `/login`”之前，显式放行 `if (to.meta.public) return true`（当前路由守卫只特判了 `/login`，不改会导致 `/share/:token` 被强制踢到登录页）。
2. **`frontend/src/App.vue`**：
   - 将 `const isLoginPage = computed(() => route.path === '/login')` 升级为 `const isStandalonePage = computed(() => route.path === '/login' || Boolean(route.meta.public))`；
   - `<router-view v-if="isStandalonePage" />` 全屏渲染，彻底隐藏侧边栏、顶栏用户菜单、部门下拉与通知铃铛；
   - **显式停止公开页登录态副作用**：在 `onMounted` 及 `notificationStore` 的 `watch` 中增加 `!isStandalonePage.value` 判断（进入公开页时调用 `notificationStore.stopAndReset()`，且不发起 `refreshMe()` / `fetchTenants()`），防止同浏览器存在有效或过期 Token 时打开 `/share/:token` 触发后台轮询或 401 串扰。
3. **`frontend/src/api/http.ts`**：
   - 响应拦截器处理 `401` 时，若 `window.location.pathname.startsWith('/share/')`，**既不清除 `localStorage.cra_auth`（防同浏览器登录会话被误退出），也不强制跳转 `/login`**；
   - **禁止**在请求拦截器用模糊 `url.includes('/shares/')` 跳过挂载 Authorization（否则 `POST /api/shares/{share_id}/revoke` 会丢掉 Token 在 `REQUIRE_AUTH=1` 下报 401）；公开读取 `GET /api/shares/{token}` 应使用独立 `axios.get` 调用（或仅在 `method === 'get' && /^\/shares\/[^/]+$/.test(url)` 时跳过登录态），并携带 `X-Share-Code`。

### §3.3 前端剪贴板工具、弹窗与只读分享页
1. **HTTP/HTTPS 双兼容剪贴板工具（`frontend/src/utils/clipboard.ts`）**：
   - `window.isSecureContext && navigator.clipboard?.writeText` 优先；在内网纯 HTTP IP 访问时无缝降级 `readonly <textarea> + document.execCommand('copy')`，返回 `Promise<boolean>`。
2. **风险清单多选与「分享给销售/售前」弹窗（`RiskCard.vue` & `ReviewDetailView.vue`）**：
   - 将「多选」开关与「分享给销售/售前」入口放在 `RiskCard.vue` 顶部工具条（避免继续挤占 `ReviewDetailView.vue` 右上角 6~7 按钮区导致 1280px 折行），切 `taskId` 时自动清空勾选项，`suppressed` Tab 不开放分享勾选；点击分享时通过 `emit` 将当前有效筛选列表与勾选项传给 `ReviewDetailView.vue` 打开弹窗；
   - 弹窗顶部设置**统一的「分享范围」选择器（当前筛选有效项 / 仅高+中危 / 已勾选 N 项）**，**上半区「一键复制话术」与下半区「生成免登录短链」共用同一范围**：选择子集（或有四维/等级过滤）时，生成短链显式传出对应 `finding_ids` 与 `domain_filter` 描述；
   - 上半区提供文本实时预览与「一键复制发微信/企微」按钮；下半区提供有效期（24h / 7天 / 30天，传 `expires_hours: 24 | 168 | 720`）与可选提取码输入，生成后带「复制链接+提取码」按钮，下方列出当前任务有效链接并支持一键撤销。
3. **免登录只读页面（`frontend/src/views/ShareView.vue`）**：
   - 轻量单栏排版（兼顾 PC 与移动端企业微信内置浏览器打开）：顶部合同摘要与高/中/低计数胶囊、提取码解锁卡片（遇 403 `need_access_code` 自动展示，区分首次引导与 `code_error` 错误提示，429 展示锁定提示；404/410 展示链接失效提示）、等级/维度/搜索过滤、逐条风险卡片（展示业务维度徽标与「复制此条发客户」按钮，顶部带「复制全部清单」按钮）。

---

## 4. 工程红线与兼容约束

1. **Element Plus 深路径与嵌套组件登记**：严禁根 barrel 导入 `ElMessage`；自动生成声明文件实际位于项目前端目录 **`frontend/components.d.ts`**（不在 `src/` 下）；建议卡片内单条多选直接采用单个 `<el-checkbox>` 或原生 checkbox 绑定状态，减少嵌套子组件风险（若使用 `el-checkbox-group` / `el-checkbox-button`，必须在 `frontend/vite.config.ts` 的 `EL_PLUS_PARENT_FALLBACK` 登记并跑通 `npm --prefix frontend run build`）。
2. **SPA 深链刷新验证**：后端 `backend/main.py` 的 `serve_spa_fallback` 与 `deploy/nginx/nginx.conf` 的 `try_files $uri $uri/ /index.html` 已支持 History 路由，验收时需实测直接刷新 `/share/{token}` 不报 404。
3. **测试隔离**：测试必须走 `create_app(session_factory=..., worker=..., auto_init_db=False)` + `tmp` 库，严禁污染生产库。

---

## 5. 文件白名单

- **新增文件**：
  - `backend/routers/shares.py`
  - `frontend/src/utils/clipboard.ts`
  - `frontend/src/views/ShareView.vue`
  - `tests/test_t78_report_shares.py`
- **修改文件**：
  - 后端：`backend/models.py`、`backend/database.py`、`backend/schemas.py`、`backend/main.py`、`backend/throttle.py`（若复用限流，否则在 `shares.py` 内置）、`backend/routers/tasks.py`、`scripts/migrate_sqlite_to_pg.py`、`tests/test_migrate_sqlite_to_pg.py`（仅在 `review_tasks` 之后补充 `report_shares` 并更新 `test_01` 字典与迁移用例）
  - 前端：`frontend/src/api/http.ts`、`frontend/src/api/types.ts`、`frontend/src/api/index.ts`、`frontend/src/router/index.ts`、`frontend/src/App.vue`、`frontend/src/components/RiskCard.vue`、`frontend/src/views/ReviewDetailView.vue`、`frontend/vite.config.ts`、`frontend/components.d.ts`（如需）
  - 文档同步：`HANDOVER.md`、`AGENTS.md`、`docs/cards/T78-Web风险清单一键分享给销售售前卡.md`

---

## 6. 验收标准

1. **后端自动化测试**：
   - 新增 `tests/test_t78_report_shares.py` 覆盖：创建全部/勾选子集分享、显式传空 `finding_ids=[]` 422 拦截、非 done 任务创建 422、跨租户创建/查看/撤销 403、虚拟测试 token（无库用户）`creator_id` 兼容、`REQUIRE_AUTH=1` 下带 Bearer Token 正常撤销而 `GET /api/shares/{token}` 无需登录仍返 200、404（不存在）与 410（已撤销/已过期）优先级高于提取码、不带/带错/带对 `X-Share-Code` 返回顶层 `JSONResponse`（含 `need_access_code` 与 `code_error`）、连错 5 次提取码触发 429 限流、子集分享返回 DTO 含 `domain` 且 `high/medium/low_count` 实时按子集统计、`suppressed` 误报绝不出现在分享结果、AuditLog 无明文 `token`/`access_code`、删除任务级联清理 `report_shares` 无外键报错；
   - 更新并跑通 `tests/test_migrate_sqlite_to_pg.py`（覆盖 `report_shares` 表全量迁移与对账）；
   - 全量 `.venv\Scripts\python -m pytest tests/ -q` 零回归通过。
2. **前端构建与内网实操验收**：
   - `npm --prefix frontend run build`（`vue-tsc --noEmit && vite build`）零错误；
   - 纯 HTTP 内网 IP 下点击「一键复制风险清单」与单条复制均成功粘贴到剪贴板；弹窗顶部切换分享范围后，复制话术与生成短链共用一致范围；
   - 无痕浏览器未登录及同浏览器已登录（或留有过期 Token）两种状态下直访 `/share/{token}` 并刷新 F5：页面正常渲染且无侧栏/顶栏、不发 `/me` 与通知轮询、无 401 跳登录或清会话、设提取码时正常解锁、撤销后刷新提示已失效。

---

## 7. 验收记录（2026-12-09 · 自动化测试与前端构建全绿，待内网浏览器实机抽验）

- **后端自动化**：`.venv\Scripts\python -m pytest tests/test_t78_report_shares.py tests/test_migrate_sqlite_to_pg.py -v` → **8 passed**（覆盖 T78 分享创建/权限/限流/级联删除与 PG 迁移对账全用例）。
- **前端构建**：`npm --prefix frontend run build`（`vue-tsc --noEmit && vite build`）→ **1870 模块零错误零警告**，自动更新 `frontend/components.d.ts`（`ElCheckbox`）。
- **全量后端回归**：`.venv\Scripts\python -m pytest tests/ -q` → **396 passed** + 5 项既有 `PRIVATE_API_KEY` 环境检查（共 401 项，较前置 397 项净增 4 项，零回归）。
- **待闭环项**：§6.2 纯 HTTP 内网 IP 剪贴板复制、无痕与残留过期 Token 状态下 `/share/{token}` 实机浏览器抽验（待实机确认后再 commit 与定版）。