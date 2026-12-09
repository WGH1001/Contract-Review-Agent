# HANDOVER_V2 · T62~T76 任务卡详稿与事故复盘归档

> 本文件保存从主交接文档迁出的 `T62~T76` 完整背景、改动清单、排障事故记录与逐卡验收结论；当前状态、架构约定与待办请看根目录 [HANDOVER.md](../../HANDOVER.md)。

---

### T62 · Nginx 入口层（赛后增强卡，2026-10-29 立卡）

**背景**：竞赛交付封版 v2.0.29 为三容器单端口 8000 直连；公司智能体应用平台支持交付物后更新，遂将部署架构升级为标准入口层（对外 80 → 反代 app:8000），补齐 HTTPS 承接位、静态缓存与访问日志能力，并与样例部署包结构（deploy/nginx/）对齐。**时点：2026-10-30 上午已落地（用户拍板提前实施；部署包与源码包均已含本卡内容）。验收：363 pytest 零回归；四容器冒烟全过（/api/health/ready 走 80、静态 index+assets、直连 8000 宿主机已拒、登录、SSE 问答流分块到达无缓冲 全过）；冒烟中修正 install.sh 探针误用 /api/version（实际路由为 /api/health(/ready)）。**

**改动清单**：

1. `docker-compose.yml`：新增 nginx 服务（image: nginx:alpine，挂载 deploy/nginx/nginx.conf 与 frontend/dist，对外 80:80）；app 容器去除对外端口映射（容器网络内 8000 保留）；
2. `deploy/nginx/nginx.conf`：适配容器化路径——现 `root /var/www/...` 为假想路径需改为挂载点实际路径；upstream 指 `app:8000`；SSE 三件套（proxy_buffering off / proxy_cache off / 300s 超时）已配好，验收时专项实测流式问答与任务进度流；
3. `install.sh`：导入第 4 个镜像 nginx-alpine；探针与访问 URL 端口随对外端口调整；
4. **端口与架构口径同步（改动面大头，逐处清单）**：3_应用文档三 docx（"三容器单端口 8000"→"四容器 nginx 入口 80"）、5_赋能资料 概要设计 / 开发计划 / 产品原型 html、会议材料流程图 html、部署包 README 与 docs/DEPLOY.md、docs/OPERATIONS.md、源码包 BUILD_INFO、打包对照文档；
5. 部署包重打：4 镜像（新增 contract-review-nginx-alpine.tar.gz）+ 更新 compose / scripts / docs；源码包同步新增 deploy/nginx/；
6. HANDOVER_V2 发版记录 / 冷启动口令口径更新。

**验收线**：363 项 pytest 零回归（纯部署层，预期零 Python 改动）+ 部署冒烟（探针走 80）+ SSE 流式问答专项实测 + `grep -rn "8000 直连"` 口径复查清零（容器内部端口除外）。

**明确不做**：不改 backend/ core/ 与前端源码；不申请 HTTPS 证书（仅预留承接位）；不做 SaaS。

**补充记录（2026-10-30 上午 Nginx 入口层落地）**：Nginx 入口层落地——四容器编排（`nginx:alpine` 对外 80 反代 `app:8000`，app 移除宿主机 8000 映射实现隔离）；`nginx.conf` 迁至 `deploy/nginx/`（`root=/usr/share/nginx/html`，SSE 三件套保留并实测）；对外端口 `APP_PORT` 变量化（默认 80，本机 80 被 Windows HTTP.sys 占用时 `.env` 设 8080 改道）；`install.sh` 升级 4 镜像导入与 80 口径；部署包/源码包重打（新增 `contract-review-nginx-alpine.tar.gz`、清理 `data/knowledge/backup/` 7 个历史备份）；代码与版本号零改动（纯部署层，v2.0.29 封版号不变）。

**v2.0.29 收尾补记（2026-10-29 下午，竞赛交付封版口径）**：T61 之后另有 4 笔收尾 commit 随交付镜像一并入库（均未立新卡、未 bump 版本号）：① 五家预设平台模型名与端点更新（`glm-5.3-flash/glm-5.3`、`deepseek-flash/v4-pro`、`kimi-k3.1-pro(-highspeed)`、`qwen3.8-flash/max`、`DeepSeek-V4-Flash/Pro`，`moonshot-v1` 系列官方已下线）；② `/test` 两段式轻量探活（`GET /models` 验鉴权 + 核模型名，404/405 回退 chat）；③ API Key 输入框 `text + -webkit-text-security` 防浏览器保存密码旁路；④ 知识库条文号列宽修复假省略号、法条正文悬浮层可复制。**批量导出标记定位验证：通过，不作为缺陷**——批注锚定 `Finding.quote`（风险核心摘录），位置准确；高亮范围不覆盖整句属设计结果，对外口径"定位准确、高亮以核心风险摘录为准"，整句扩展列为后续低优先级体验项。

---

### T63 · 法条库智能导入与真伪校验（2026-11-01 立卡）

**背景**：周五（10-30）18:00 交付会反馈两条：① 自定义法条靠人工逐条填写"太慢、对人的要求太多"；② "怎么检验输入的法条是不是真实存在的"。本卡回应两条：AI 辅助导入把人的工作量从"逐条填表"降到"粘贴→扫一眼→确认"；导入时三道校验防假法条入库。**设计立场：AI 干活、人确认——不做无人确认的静默直写**（LLM 有幻觉，假法条混入审查依据比录入慢危害大一个量级；该立场即对领导"全自动"诉求的正式答复口径）。

**改动清单**：

1. `backend/routers/knowledge.py` 新增 `POST /api/knowledge/statutes/parse`（AI 解析、不入库）：入参 `raw_text`（粘贴的法条原文，可整章整部）+ 可选 `law_hint`；复用 `core/llm_gateway` 既有链路（`client=None` 参数化，支持 T60 用户配置），未配 Key 时 422 明确提示；返回结构化候选列表 `[{law, article, title, content, keywords, status}]`，`status` 由服务端查重得出（`new` / `conflict`——law+article 与库内精确匹配即 conflict）；
2. 新增校验模块 `core/statute_verifier.py`（纯函数，供 parse 端点与手动单条添加共用）——**真伪校验核心 = 与官方底表逐字内容比对，不是仅查格式**（用户 11-01 明确要求：改条文号、错别字、篡改正文必须能识别）：
   - **官方底表**：`data/knowledge/official/*.json`，schema `{"law": "《中华人民共和国民法典》", "articles": [{"article": "第五百八十六条", "content": "…原文…"}]}`；
   - **四类判定**（normalize 后比对，底表命中即字面级真伪）：① `(法规名, 条文号)` 精确匹配且正文与底表一致 → `verified`；② 条文号相同但正文相似度 0.85~<1.0 → `tampered`（与官方原文存在差异，difflib 定位并列出差异片段——拦错别字/篡改）；③ 正文与底表**其他**条文一致但条文号不同 → `mismatched_article`（提示"正文与底表第Y条一致，条文号疑似有误"——拦改条文号）；④ 底表中无此条文号 → `not_found`（对已收录法规即疑似虚构）；法规不在底表 → `unverifiable`（降级提示，允许入库但界面标注"未核验"）；
   - 辅助校验：查重（law+article 精确比对 `statutes.json` → conflict）与格式校验（条文号正则 `^第[一二三四五六七八九十百千零两]+条$`、content 非空 ≥10 字、无截断省略号）；
3. `frontend/src/views/KnowledgeView.vue` 新增"智能导入"弹窗：粘贴区 + 解析按钮 + 候选表格（勾选、conflict 行高亮并禁选）→ 确认后走既有 `POST /statutes/batch` 入库；手动单条添加表单保存前触发同款校验函数（conflict 阻断、格式错误提示）；
4. 测试：`tests/test_t63_statute_import.py`。

**时点与验收（`cda7790`）**：新增 `test_t63` 全绿 + 367 pytest 零回归 + build 零错误；官方底表 `data/knowledge/official/min-fa-dian.json`（民法典全文 1260 条，序号连续零缺失，生成脚本 `scripts/build_official_baseline_mfd.py`）已生成，真底表五场景冒烟全过；交叉验证发现库内精选 12 处笔误。

---

### T64 · 法条库一键同步（白名单权威库，2026-11-01 立卡）

**背景**：同 T63 会议反馈的"一个按钮自动更新最新法条"。设计基线：**法源相关性判断用人工白名单（极稳定、零幻觉），切条用确定性正则（零 Token、零幻觉），AI 全程不参与生成法条内容**。与产品离线卖点的冲突用双通道解决：联网实例一键同步、离线实例走法条包导入。

**改动清单**：

1. 白名单配置 `config/law_whitelist.yaml`：初始启用集《中华人民共和国民法典》（全文）+《合同编通则司法解释》；候选池招投标法 / 政府采购法 / 保障中小企业款项支付条例 / 反不正当竞争法 / 著作权法 / 劳动合同法；
2. 抓取与切条模块 `core/law_fetcher.py`：正则切条 `^第[一二三四五六七八九十百千零两]+条`（0 Token）；接口加密/改版/断网时明确报错不静默；
3. 同步端点：`POST /api/knowledge/sync`（admin 守卫）+ `GET /api/knowledge/sync/last`；
4. 离线双通道：`GET /api/knowledge/sync/export-package` + `POST /api/knowledge/sync/import-package`；
5. 前端 `KnowledgeView.vue` 顶栏重构：删除冗余"刷新"按钮，右侧操作区「一键同步」+「AI 智能导入」+「更多 ▾」。

**时点与验收（`8e752cb`）**：`test_t64` 全绿 + **371 pytest 零回归** + build 零错误；同步端点零 LLM 断言成立。

---

### T65 · flk 2026 版在线同步链路重写与白名单全量接入（2026-11-01 落地）

**逆向成果（三步链路，全程零 token 零验证码）**：
1. 搜索 `POST /law-search/highSearch/highSearch`，请求体补全 `link` 与 `orderByParam`；
2. 下载地址 `GET /law-search/download/pc?format=docx&bbbs=<id>&fileId=` → `data.url` 官方 docx OSS 直链；
3. `GET data.url` 下载官方 docx → python-docx 解析 → 确定性切条。

**改动与实测**：
- `core/law_fetcher.py` 重写在线链路，同名多版本只取 `sxx=3` 现行有效；
- `config/law_whitelist.yaml` 扩展至 **10 部法规**并接入 `flk_id`；
- `_DIVISION_LINE_RE` 补齐附则 / 题注 / 节标题过滤，修复 16 处节标题拼入尾部问题；
- 质量闸门：民法典 1260/1260、合同编通则解释 69/69、总则编解释 39/39、物权编解释（一）21/21；真实抓取 10/10 成功共 1788 条（9.1 秒）；首轮真同步新增 1723 / 修订 23；
- `KnowledgeView.vue` 追加纯前端章节/范围筛选（「合同审查常用」/ 五编独立视图 / 「专项单行法规」/ 全量 1788 条）；
- 验收：**373 pytest 全绿**。

---

### T66 · 问答页 KeepAlive 缓存与会话恢复 + 思考中切页防丢（v2.0.31，2026-11-02 落地）

**改动清单**：
1. `frontend/src/stores/qaChat.ts`（新建）：问答页状态提升至 Pinia + `localStorage` 仅存 `{taskId, sessionId}` 指针；
2. `frontend/src/views/QaChatView.vue`：`defineOptions({ name: 'QaChatView' })`，`onUnmounted` 不再中断生成，新增 `restoreLastSession()` 与 `onActivated`；
3. `frontend/src/App.vue`：`<router-view />` 包 `KeepAlive`（`include="QaChatView"`）；
4. `frontend/src/stores/auth.ts`：`logout()` 清空问答缓存与指针；
5. **T66b 护栏**：`restoreLastSession` 恢复前检查是否存在"思考中/生成中"未答轮次，有则不以旧快照覆盖。

**事故复盘（2026-11-02）**：验收后另一并行会话用旧内容覆写工作区导致 `qaChat.ts` 丢失，后续凭验收 diff 快照全量恢复。教训：同一工作区禁止多会话并行写文件。验收：**373 pytest 全绿**（同步 `test_statutes_json_schema_and_count` 至 1788 条全量库口径）。

---

### T67 · 规则库 v1.1 五条新红线（v2.0.32，2026-11-17 落地）

1. `config/rules.yaml`：meta version v1.0→v1.1，新增 `missing_sla`、`liability_cap_limitation`、`ai_model_check`、`missing_invoice`、`missing_data_compliance` 5 条规则（15→20）；
2. 测试与样例合同（findings 13→16）同步更新；373 pytest 全绿。

---

### T68 · 模板上传体验三连修：批量上传 / 免删重传 / 自定义改名（v2.0.33，2026-11-17 落地）

1. `backend/routers/knowledge.py`：新增 `PUT /api/knowledge/templates/{template_key}/rename`（内置 422 不可改、重名 409、写审计）；
2. `frontend/src/views/KnowledgeView.vue` & `api/index.ts`：上传 `el-upload` 改 `multiple`、自动从文件名推断类型、新增模板改名入口；
3. `tests/test_knowledge_t52.py` 新增 `test_06_rename_custom_template_success_and_guards`；验收 **374 pytest 全绿**。

---

### T69 · 任务删除外键修复 + 演示种子开关启用（v2.0.34，2026-11-17 落地）

1. `backend/routers/tasks.py`：`delete_task` 删除任务行前先清理 `QaSession`（`task_id` 外键），修复 PostgreSQL ForeignKeyViolation 500；
2. `.env`：启用 `SEED_DEMO_DATA=0` 阻止容器重启后补种演示任务；
3. `tests/test_routers.py` 新增 `test_delete_task_cleans_qa_sessions_fk`；验收 **375 pytest 全绿**。

---

### T70 & T70-A · 四维业务筛选 + 立场/场景注入 + 口语立场回显 + 规则 v1.2（v2.0.35，2026-11-17 落地）

1. **四维业务归口与筛选过滤**：`core/domain_classifier.py` + `frontend/src/utils/domainClassifier.ts` 定义 `合规`/`财务账`/`技术条款`/`销售+客户反馈`；`reports.py` 导出支持 `?domain=...`；
2. **立场（`our_side`）与业务场景（`business_scene`）全链路注入**：扩展 `ReviewTask`、`tasks.py`、`worker.py`、`orchestrator.py`、`llm_review.py`；
3. **规则库 v1.2（20→23 条）与误报修复**：`ai_model_check` 分级、`hardware_clause_in_software`、`payment_direction_risk`、`price_arithmetic_mismatch`，以及修复 `unilateral_termination`/`jurisdiction_external`/`ip_ownership`；
4. **T70-A 双通道立场识别与租户企业名匹配**：`core/stance_resolver.py` + `POST /api/tasks/resolve-stance` + 居间方支持 + `RuleConfig.our_company`；`docker-compose.yml` 补全 `SEED_DEMO_DATA` 透传；审查详情默认 `/tasks/latest`；自定义规则取消条数上限；验收 **381+ pytest 全绿**。

---

### T71~T74 · 体验与模型通道收口（2026-11-17 ~ 2026-11-23 落地）

- **T71（`ad2c1cd`）**：`docker-compose.yml` 补 `SEED_DEMO_DATA` 透传；`/tasks/latest` 回退最近真实任务；规则模式 A/C 取消条数上限；立场称谓与业务身份解耦。
- **T72（`00e9714`）**：NL 语义红线取消 10 条限制（全模式无上限），`AGENTS.md` 新增铁律 11（原理+位置+领导汇报口径）与铁律 12（自定义规则禁设数量上限）；模板「标准服务合同」更名「标准1合同」。
- **T73（`3451f95`）**：`core/redline.py` `_format_comment_text` 改为图标 + 短标签 + 逐行短句三段式，LLM 批注增加字数约束。
- **T74（`c5d5d73`）**：`core/orchestrator.py` `run_review` 与 `diff.py` 接入个人模型配置 `resolve_user_llm_client_by_user_id`；新增 `tests/test_t74_review_diff_user_key.py`。

---

### T75 · 任务协作式中断 + 顶栏完成通知 + 本地端口避让（v2.0.36，2026-12-02 落地）

1. **协作式中断**：`core/orchestrator.py` 新增 `ReviewCancelled` 与 `_check_cancel`（7 节点边界检查）；`backend/worker.py` 新增 `_cancel_flags` 与 `_is_current_run`；`POST /api/tasks/{task_id}/cancel`；
2. **顶栏通知中心**：`frontend/src/stores/taskNotifications.ts` + `App.vue` 顶栏铃铛通知与未读徽标；
3. **本地端口避让**：本机 `.env` 采用 `APP_PORT=8079`、`POSTGRES_PORT=15431`（避开 BidGuard `8000/15432` 与 WebOperon `8080/15433`），服务器默认 `80/5432` 不变。验收 **393 项 pytest 全绿**。

---

### T76 · 任务中心布局收口 + 完成态重新审查 + 中断入口上移 + 全站表格溢出修复（v2.0.37，2026-12-02 落地）

1. `TasksView.vue` / `DashboardView.vue` / `KnowledgeView.vue` / `AuditLogView.vue` / `ReportsView.vue` 修复 1280/1366/1536 横向溢出；
2. `POST /api/tasks/{task_id}/recheck` 支持已完成任务基于最新规则配置新建审查副本，原结果保留；
3. `ReviewDetailView.vue` 中断按钮上移至右上操作区；
4. 验收：新增 `test_recheck_done_task_creates_new_copy`，全量 **394 项 pytest 全绿**，`vue-tsc --noEmit && vite build` 零错误。
