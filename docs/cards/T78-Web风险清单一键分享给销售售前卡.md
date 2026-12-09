# T78 · Web 风险批注清单一键分享给销售/售前卡

> 状态：**待开发（迭代一 · 第 1 周快赢项）** ｜ 优先级：**P1** ｜ 前置基线：`v2.0.37`（394 pytest 全绿）
> 需求来源：产品演示会录音 `output/合同意见.m4a`（09:05~13:55）& 纪要二-2

---

## 1. 背景与业务痛点

1. **业务分工错位痛点（客户领导近 5 分钟重点阐述）**：
   - 把合同提交给系统审查的通常是**商务或法务**（1 个商务对接几十个销售），但真正拿着风险去和甲方/客户谈判、推动对方修改条款的是**销售或售前**；
   - 带批注的完整 Word 文件往往很长，销售/售前（甚至商务自己）很不习惯打开庞大 Word 后逐条点开气泡、再回原文找原句复制去和客户沟通；
   - 相比之下，Web 详情页「检出风险清单」（`RiskCard.vue`）里已经汇总好**风险等级、条款位置、原文摘录、风险描述、修改建议、法律依据**，非常清楚。
2. **客户明确诉求**：
   - “能不能**类似分享聊天消息一样**，直接把这份风险清单（或筛选/选中的条目）一键分享给对应的销售或售前，让对方**不需要打开完整 Word 文档**就能直接看风险、拿原文和建议去跟客户沟通？”

---

## 2. 核心目标与显式不做边界

### 核心目标
1. **通道 A · 聊天消息级一键复制分享（0 门槛即刻发微信/企微）**：
   - 在 `ReviewDetailView.vue` / `RiskCard.vue` 增加「一键复制风险清单」与「批量勾选条目分享」：
     - 支持按「全部有效风险」「当前筛选条件（高/中/低/四大业务维度/搜索词）」「用户手动勾选的若干条」组装结构化沟通话术；
     - 兼容**纯 HTTP 内网 IP 部署环境**（`navigator.clipboard` 不可用时自动降级 `textarea + document.execCommand('copy')`），点击即弹出复制成功提示，可直接粘贴到企业微信/微信发给销售/售前。
2. **通道 B · 免登录受控只读分享链接（面向未开账号或不想切系统的销售/售前）**：
   - 支持点击「生成分享链接」生成带随机高熵 Token、可设有效期（如 24h / 7 天 / 30 天）和可选 4 位提取码的**只读风险清单短链**（如 `/share/{share_token}`）；
   - 销售/售前在公司内网打开链接后，无需登录系统即可看到**纯只读风险汇总页**（合同名称、我方立场、风险统计、每条风险的等级/条款/原文摘录/风险点/修改建议/依据，且**每条均带“一键复制本条”按钮**，方便直接粘贴给客户）；
   - 发起人/管理员可在详情页查看分享记录并随时**一键撤销失效**，写操作审计留痕。

### 明确不做（边界守卫）
- **不把整份合同原文或独立导出入口暴露到免登录分享页**：只读分享页默认仅展示“风险清单项（含对应条文的原文摘录 `quote` 与建议/依据）”，不开放整份完整合同下载、AI 追问交互、标记误报写库或查看其他合同的入口，防止非授权横向越权。
- **不依赖公网域名**：分享链接基于当前访问 `window.location.origin` 动态拼接，纯内网 IP/端口下开箱即用。

---

## 3. 技术设计与改动明细

### §3.1 数据模型与后端路由（`backend/models.py` + 新建 `backend/routers/shares.py`）
1. **新增 ORM 表 `report_shares`**（`backend/models.py`，`create_all` 自动建表）：
   - `id`: Integer PK
   - `token`: String(64), unique, index（`secrets.token_urlsafe(24)` 生成，URL 安全高熵短码）
   - `task_id`: Integer, FK -> `review_tasks.id`（`ondelete='CASCADE'`，删除任务时级联清理）
   - `tenant_id`: Integer, FK -> `tenants.id`
   - `creator_id`: Integer, FK -> `users.id`（可空，由 Token 解析）
   - `title`: String(256)（分享标题快照，默认取任务标题/文件名）
   - `selected_finding_ids`: JSON（可空/空数组表示全部非 `suppressed` 有效风险；非空时仅展示指定 `finding_id` 子集）
   - `domain_filter`: String(128)（可空，记录创建时的维度筛选说明）
   - `access_code_hash`: String(128)（可空，若设置 4~6 位提取码则存 bcrypt/HMAC 哈希，不存明文）
   - `expires_at`: DateTime（可空或默认 +7 天）
   - `revoked`: Boolean, default `False`
   - `view_count`: Integer, default `0`
   - `created_at`: DateTime
2. **后端 API 端点（`backend/routers/shares.py`，并在 `backend/main.py` 挂载）**：
   - `POST /api/tasks/{task_id}/shares`（需登录态或同常规任务路由；校验任务存在且 `status == 'done'`，校验当前用户租户归属（`admin` 例外）；校验 `finding_ids` 归属该任务；写审计 `action='create_share'`）：返回 `{ share_id, token, share_url, expires_at, has_access_code, finding_count }`。
   - `GET /api/tasks/{task_id}/shares`：列出当前任务尚未过期的分享链接（不含提取码明文），支持撤销。
   - `DELETE /api/shares/{share_id}`（或 `POST /api/shares/{share_id}/revoke`）：将 `revoked = True`（写审计 `action='revoke_share'`）。
   - `GET /api/shares/{token}`（**公开只读端点**，可选查询/Header 传 `access_code`）：
     - 校验 `revoked == False` 且未过 `expires_at`（失效统一返回 404/410 人话提示）；
     - 若设置了 `access_code_hash` 但未传或错误，返回 `403` + `{ need_access_code: true }`，前端弹出提取码输入框；
     - 校验通过后 `view_count += 1`，仅返回精简只读 DTO（`title`、`our_side`、`created_at`、`high/medium/low` 统计、`findings`: 过滤掉 `suppressed` 且按 `selected_finding_ids` 过滤后的条目列表，仅含 `severity/domain/clause_no/rule_name/quote/message/suggestion/legal_basis`）。
3. **任务删除外键联动**：
   - 在 `backend/routers/tasks.py` 的 `delete_task` 中同步先清理 `ReportShare`（参照 T69 修复 `QaSession` 外键的同款事务清理，防止 PostgreSQL 外键删除报 500）。

### §3.2 前端工具与页面改造
1. **HTTP/HTTPS 双兼容剪贴板工具（`frontend/src/utils/clipboard.ts`）**：
   - 借鉴 `BidGuard-Agent` E50 实测经验：优先 `navigator.clipboard?.writeText`（`window.isSecureContext` 下），**在内网纯 HTTP IP 访问场景无缝降级 `readonly <textarea> + document.execCommand('copy')`**，确保内网部署点击 100% 复制成功。
2. **风险清单多选与「分享给销售/售前」交互（`RiskCard.vue` & `ReviewDetailView.vue`）**：
   - `RiskCard.vue` 顶部增加「多选勾选模式」开关（或卡片左上角轻巧勾选框）与「分享清单」按钮：
     - 打开**「分享风险清单」弹窗**，展示即将分享的条目数（支持切换：当前筛选全部有效项 / 仅高+中危 / 仅已勾选项）；
     - 弹窗内直接预览格式化后的**沟通文本模板**（结构：`【合同风险沟通清单】《xxx》（我方立场：xx）\n1. [高危｜条款] 规则名\n   - 原文：“...”\n   - 风险：...\n   - 建议：...\n   - 依据：...`），提供「一键复制发送给销售/售前」按钮；
     - 同弹窗下半区提供「生成只读分享链接」配置（有效期 24h / 7天 / 30天、可选提取码、已生成链接管理与撤销按钮）。
3. **独立免登录只读页面（`frontend/src/views/ShareView.vue` + `frontend/src/router/index.ts`）**：
   - 注册公开路由 `{ path: '/share/:token', name: 'share-view', component: ShareView, meta: { public: true, title: '合同风险分享清单' } }`（路由守卫放行免登录，不渲染侧边主菜单栏）；
   - 页面采用轻量移动/PC 自适应单栏排版：顶部合同摘要与高/中/低统计胶囊、维度/关键词快速过滤、风险卡片（每条自带「复制此条沟通话术」按钮，右上带「复制全部清单」按钮）。

---

## 4. 工程红线与兼容约束

1. **Element Plus 深路径引入红线**：禁止从根 barrel 导入 `ElMessage`；若使用了 `el-checkbox` / `el-checkbox-group` 等嵌套组件，须检查并按需在 `frontend/vite.config.ts` 的 `EL_PLUS_PARENT_FALLBACK` 登记（如 `'checkbox-button': 'checkbox'` / `'checkbox-group': 'checkbox'`），构建后核对 `components.d.ts`。
2. **数据脱敏与隔离**：`GET /api/shares/{token}` 仅返回单个分享快照范围内的非抑制风险字段，严禁返回 `file_path`、`creator_id`、`tenant_id`、内部用户列表或原始文档下载链接。
3. **测试隔离**：测试必须使用 `create_app(session_factory=..., worker=..., auto_init_db=False)` + tmp 库，不污染 `data/enterprise.db`。

---

## 5. 文件白名单

- **新增文件**：
  - `backend/routers/shares.py`
  - `frontend/src/utils/clipboard.ts`
  - `frontend/src/views/ShareView.vue`
  - `tests/test_t78_report_shares.py`
- **修改文件**：
  - `backend/models.py`、`backend/schemas.py`、`backend/main.py`、`backend/routers/tasks.py`（删任务同步清分享）
  - `frontend/src/api/types.ts`、`frontend/src/api/index.ts`、`frontend/src/router/index.ts`
  - `frontend/src/components/RiskCard.vue`、`frontend/src/views/ReviewDetailView.vue`
  - `frontend/vite.config.ts`（如需登记嵌套组件）、`frontend/src/components.d.ts`

---

## 6. 验收标准

1. **后端测试**：
   - 新增 `tests/test_t78_report_shares.py` 覆盖：创建全部/勾选子集分享、跨租户创建被拒、带/不带提取码访问、过期时间拦截、撤销后访问 404/410、删除任务级联清理 `report_shares` 无外键报错、`suppressed` 误报条目绝不出现在分享内容中；
   - 全量 `pytest` 零回归通过。
2. **前端与内网 HTTP 剪贴板实测**：
   - `npm --prefix frontend run build`（`vue-tsc --noEmit && vite build`）零错误；
   - 模拟非 HTTPS 内网上下文验证一键复制成功；
   - 无登录态无痕浏览器直接访问 `/share/{token}` 正常渲染风险清单及单条复制，侧边导航与管理员菜单均不可见不可越权访问。
