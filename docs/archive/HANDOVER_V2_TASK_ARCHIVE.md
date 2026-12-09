# HANDOVER_V2 · 任务卡归档（T52~T61）

> 本文件只存已落地任务卡的核心信息与验收结论，详细原始规格见 Git 历史。

## T52 · 标准合同模板自定义上传与动态类型扩展

- 版本：v2.0.19，2026-10-23
- 状态：已落地
- 目标：管理员上传 `.docx/.pdf/.md/.txt` 范本，自动解析、切分并生成标准模板 Markdown；动态发现自定义模板类型；自定义模板可编辑、预览、删除，内置采购、销售、NDA 可覆盖但不可删除。
- 关键改动：
  - `core/rag.py` 动态扫描 `data/knowledge/templates/*.md`
  - `backend/routers/knowledge.py` 新增模板上传与删除端点
  - `frontend/src/api/types.ts` 增加 `is_builtin`
  - `frontend/src/views/KnowledgeView.vue` 上传弹窗与删除按钮
  - `tests/test_knowledge_t52.py`
- 验收：315 项 pytest 全绿，前端 build 零错误

## T53 · 生产级安全加固、平台探针与运维基础

- 版本：v2.0.20，2026-10-23
- 状态：已落地
- 目标：补齐生产级安全、运维与平台接入基础。
- 关键改动：
  - `backend/version.py` 统一版本源
  - `/api/health/ready` 深度就绪探针
  - `X-Request-ID` 与安全响应头
  - `ENABLE_API_DOCS` 文档开关
  - PostgreSQL 回环绑定与账密变量化
  - 登录防爆破锁定
  - `scripts/maintenance.py`
- 验收：321 项 pytest 全绿，compose config 通过

## T54 · 上线交付清理与演示/生产双模开关

- 版本：v2.0.21，2026-10-26
- 状态：已落地
- 目标：上线前清理演示态泄漏，支持演示/生产双模切换。
- 关键改动：
  - `GET /api/config/ui` 运行期下发 UI 配置
  - 登录页演示账号卡片由后端下发，关闭时前端 bundle 无明文密码
  - `SHOW_DEMO_LOGIN` / `SHOW_ROADMAP` 环境变量
  - `ClauseViewer` 摘录截断观感修复
- 验收：327 项 pytest 全绿，前端 build 零错误

## T55 · 风险卡片 AI 一键重写示范条款

- 版本：v2.0.22，2026-10-26
- 状态：已落地
- 目标：在风险卡片上生成可复制替换的完整示范条款。
- 关键改动：
  - `POST /api/qa/rewrite-clause`
  - `RiskCard.vue` 新增生成按钮
  - `ReviewDetailView.vue` 红绿对照弹窗与一键复制
- 验收：331 项 pytest 全绿，前端 build 零错误

## T56 · 审计日志 CSV 导出 + 报告中心批量打包 ZIP

- 版本：v2.0.23，2026-10-26
- 状态：已落地
- 目标：审计日志可导出 CSV，报告中心支持批量 ZIP 打包。
- 关键改动：
  - `GET /api/audit/export.csv`
  - `POST /api/reports/export-zip`
  - `AuditLogView.vue` 导出按钮
  - `ReportsView.vue` 勾选与打包按钮
- 验收：335 项 pytest 全绿，前端 build 零错误

## v2.0.24 · 全格式上传与交付增强

- 版本：v2.0.24，2026-10-26
- 状态：已落地
- 目标：支持图片合同 OCR 上传，增强 ZIP 交付。
- 关键改动：
  - 图片格式 `.png/.jpg` 上传与 OCR
  - ZIP 三格式多选
  - 界面适配
- 验收：已随版本发布，详细记录见 Git 历史与 Release Notes

## T57 · 双版本合同比对审查与谈判轮次防暗改引擎

- 版本：v2.0.25，2026-10-26
- 状态：已落地
- 目标：比对双版本合同，识别条款级变更与暗改风险。
- 关键改动：
  - `core/contract_diff.py`
  - `POST /api/diff/compare`
  - `POST /api/diff/assess`
  - `ContractDiffView.vue`
- 验收：345 项 pytest 全绿，前端 build 零错误，真实语料冒烟通过

## T58 · 审查详情合同快速切换与深度工具预算

- 版本：v2.0.26，2026-10-27
- 状态：已落地
- 目标：审查详情页快速切换已完成合同；深度档支持四大工具全部接力。
- 关键改动：
  - `core/react_agent.py` 深度档步数 3→4
  - `QaChatView.vue` 页头文案同步
  - `ReviewDetailView.vue` 新增合同切换下拉
  - `tests/test_t58_tool_budget.py`
- 验收：348 项 pytest 全绿，前端 build 零错误

## T59 · 生产态 UI 收口与界面降噪

- 版本：v2.0.27，2026-10-28
- 状态：已落地
- 目标：从“演示感”收口为“企业交付感”——清理全项目前端 AI 表情符号与内部英文括号注解、收拢侧栏审计日志/改密入口至右上角用户菜单、修复 1366px/1920px 表格操作列与长文本溢出、统一克制蓝色主视觉（保留高/中/低风险三色语义）、支持 `SEED_DEMO_DATA=0` 零演示任务生产初始化。
- 关键改动：
  - `frontend/src/App.vue` 侧栏换用 Element Plus 矢量图标、移除平铺审计日志与修改密码项、右上角下拉新增管理员审计日志入口、角色标签降噪
  - `frontend/src/views/*.vue` 与 `frontend/src/components/*.vue` 全量清零 emoji 符号、去除菜单/状态/表头后多余英文括号与内部代号、紫色按钮收拢为主色蓝、表格操作列单行横排与法条正文两行截断 + tooltip
  - `backend/database.py` 与 `.env.example` 新增 `SEED_DEMO_DATA` 开关支持生产环境跳过演示合同灌入
- 验收：348 项 pytest 全绿，前端 `vue-tsc --noEmit && vite build` 零错误，`frontend/src` emoji 扫描 0 残留

## T60 · 用户级模型页面配置（自定义大模型 + Key 加密落库）

* 版本：v2.0.28，2026-10-29
* 状态：已落地（Gemini 实现 + 架构侧验收）
* 目标：用户在页面上自行配置自己的大模型（OpenAI 兼容平台 + API Key），填完即用；未配置回退系统默认链路；Key 加密存储不落明文（会议红线）。
* 关键改动：
* `backend/models.py` 新表 `user_model_configs`（api_key_cipher 加密落库，user_id 唯一）
* `backend/utils/crypto.py` 标准库 HMAC-CTR 流加密（AUTH_SECRET 派生子密钥，混淆级，零新增依赖）+ 尾 4 位脱敏
* `backend/routers/model_config.py` GET/PUT/DELETE /api/model-config/my + POST /test（SSRF 校验：禁 localhost/127.x/169.254.*，内网放行；user_id 从 token sub 反查 users 表；审计不含 Key）
* `backend/routers/qa.py` /ask 与 /ask/stream 接入：用户 enabled 配置构造 client 传入；未配置/未启用/解密失败/构造异常四类静默回退默认；supports_reasoning_effort=false 时后端强制屏蔽 reasoning_effort
* `core/llm_gateway.py` 新增 `build_client_from_user_config`（既有签名零改动）；chat/chat_stream 按能力位过滤 reasoning_effort
* 前端：App.vue 个人"模型配置"弹窗（预设模板：智谱/DeepSeek/Kimi/通义/SiliconFlow，Key password 输入 + 测试连接 + 启用开关 + 数据外发提示）；QaChatView 按能力位隐藏三档按钮；KnowledgeView 条文号 nowrap + 关键词 +N tooltip
* `tests/test_t60_user_model_config.py` 8 项（401/422/无明文/尾 4 位/伪造 user_id 无效/回退/加解密往返）
* 验收：356 项 pytest 全绿，前端 build 零错误；架构侧验收修正 2 处 Markdown 自动链接污染（main.py CORS 白名单、测试 base_url 样例）

## T61 · 自定义红线数值阈值模式（模式 C）+ 演示部门精简

* 版本：v2.0.29，2026-10-29
* 状态：已落地（Gemini 实现 + 架构侧验收修正）
* 目标：自定义红线规则新增数值阈值模式（锚点定位条款 → 正则提取数值 → 阈值确定性比较），补齐"百分比类红线只能用 4 项写死指标"的缺口；演示种子部门 3 → 1。
* 关键改动：
* `backend/schemas.py` CustomRuleItem.mode 扩展 'numeric' + extract_template/extract_pattern/operator/threshold/unit 字段（架构侧授权的契约扩展）
* `core/rule_engine.py` _run_Single_numeric_rule：预设 percent/amount/days 提取正则 + 自定义正则 ReDoS 防护（限长 200、禁捕获组再量化，仅对自定义正则生效）
* `backend/routers/rules.py` 校验链放行 numeric
* `backend/database.py` SEED_TENANTS 精简为 dept_legal，演示任务全部改挂法务部
* `RuleConfigView.vue` 数值阈值表单（提取模板下拉/运算符/阈值/单位回显）
* 测试同步：种子三租户断言改单租户、跨租户用例显式补建测试租户、t48/api fixture 动态取 legal_id
* 验收：363 项 pytest 全绿（356+7），前端 build 零错误；架构侧修正：ReDoS 守卫误杀内置预设正则（(?:...) 非捕获组豁免）、前端 types.ts 两处 Python 类型残留（str/int）、四处硬编码租户 id 改动态取值
