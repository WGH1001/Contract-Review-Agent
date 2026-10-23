# 合同风险审查 Agent · V2.0 企业级全栈升级规划与接口规范（HANDOVER_V2 终极定稿版）

> 本文档面向本项目的主程 AI（Gemini）与审查/集成 AI（Claude Code）及开发者魏光辉。
> 读完本文档 + `HANDOVER.md`（V1.0 基线），即可直接按任务卡推进 V2.0 开发，无需任何历史对话上下文。
> 规划周期：4 周（W5~W8，每日 8 工时：09:00-12:00 [3h] + 13:00-18:00 [5h]，共 20 个工作日 / 160 工时）。
> 核心基调：**绝不破坏 V1.0 已锁定的 `core/interfaces.py` 与 88 项全绿单测；采用“内核增量升级（受控 ReAct + 双路 RAG + Word/PDF 原生批注回写 Redline）+ 外围全栈重构（FastAPI + 关系型数据库 + 异步任务队列 + Vue3 九模块前端）”演进至生产级系统。**

---

> ══ **当前状态横幅（2026-10-22 更新）：V2.0.14 已发版** ══
>
> - 后端 **288 项 pytest 全绿**（V1.0 的 88 项零回归）+ 前端 vue-tsc / build 零错误；
> - **三容器编排**：app + PostgreSQL 16（生产库，已迁移对账）+ redis:7-alpine
>   （队列与缓存；REDIS_URL 清空即回退进程内，离线单测零依赖）；
> - **生产安全**：bcrypt 账号密码体系（存量演示账号兼容）+ AUTH_SECRET
>   启动守卫 + 运维改密工具 scripts/reset_password.py；
> - **任务队列与缓存（T41）**：worker 队列后端抽象（Redis/进程内双模）+
>   大盘 stats 按租户 60s TTL 缓存 + 五处主动失效钩子；15 语料压测 15/15；
> - 问答**推理深度三档切换** + **历史会话持久化** + **答后 AI 追问推荐** +
>   **扫描件 OCR 审查**（真实-01 = 1 高 2 中）；
> - MaaS：个人网关已实测（思考参数不透传，暂维持智谱直连）；公司开发网关
>   10.0.3.27 已知，T43 正式 token 已发放；当前阻塞是网关不透传
>   `reasoning_effort`，待支持后仅切 `models.yaml` 的 `default_env`；
> - **文档导读**：一~五章为规划期存档；其后为收官记录与 v2.0.1~v2.0.14 发版
>   档案（各版本基线为当时快照，当前以本横幅为准）；文末任务卡区：
>   **T40~T47 已落地，T48/T49/T50 待派发，T43 就绪待切换**（规格全内嵌）。


> **📋 全文目录导航**：
> 「一~五」规划期存档（含 W8 的 T29/T31/T32 实施记录）→
> 「══ V2.0 全线收官记录 ══」（内含收官一~五，注意与规划期编号区分）→
> 「v2.0.1~v2.0.14 追加发版记录」→「当前任务卡 T48~T50」→「历史任务卡 T40~T47」。
> **找现状看横幅与本导航，
> 找历史看各记录节，找待办看文末任务卡区。**
---

## 一、为什么要从 V1.0 升级到 V2.0（痛点与立项依据）

V1.0 MVP 已完成确定性红线（15条）+ LLM 语义审查 + quote 逐字溯源闭环（88 项测试全绿，盲测人工复核有效率 94.8%）。但在正式上线与商业化交付前，V1.0 存在以下 **6 个必须攻克的工程与算法瓶颈**：

1. **并发状态串扰（Monkey-Patch 隐患）**：`app.py` 的 `progress_observer` 通过在运行期动态 `setattr` 替换 `core.parser` 等全局模块函数来捕获进度。单份真实合同耗时约 90s~288s，多人同时发起审查时会导致全局函数指针互相覆盖崩溃。
2. **缺乏受控 ReAct 与外部知识工具链**：V1.0 为保交付砍掉了 ReAct 与法规 RAG（`prompts/` 目录为空），模型仅靠内参记忆输出“经验判断”，无法自主检索《民法典》原文、无法比对公司标准合同模板差异（Diff）、无法精确计算复利违约敞口，也未实现多轮法务问答。
3. **无持久化台账与多租户隔离**：审查结果仅驻留浏览器 `session_state`（刷新即丢）；`rules.yaml` 与 `feedback.db` 全局共享，销售部（乙方视角）标记的误报或修改的阈值会直接污染采购部（甲方视角）的审查基线，且无操作审计留痕。
4. **真实业务脏文档适应性不足**：盲测中 #11/#58 误报源于上市公司 PDF 混入董事会公告头尾说明文字；第 1 份政府采购合同因扫描件被直接拦截退出，缺乏公告噪音自动剥离与轻量 OCR 兜底。
5. **法务交付“最后一公里”割裂**：`report.py` 仅输出独立报告文档，法务仍需人工对照原合同逐条修改，未实现在原版 `.docx` 合同上直接插入 **Word 原生修订批注气泡**，也未提供 **PDF 原文高亮批注副本（Redline）**。
6. **前端产品形态差距**：`合同风险审查Agent-演示Demo-v2.html` 设计了完整的 9 大商业模块（角色登录门/工作台大盘/任务队列/审查分屏/报告中心/法务问答/规则独立开关/能力路线/审计日志），而现有 `app.py` 仅为 Streamlit 单页脚本。

---

## 二、V2.0 核心技术架构与选型（五层生产级架构）

> **本地零门槛与生产高可用兼顾原则**：
> 为保证在 Windows 11 + PyCharm（Python 3.12）本地开发环境下**无需繁琐安装外部中间件即可一键跑通全栈与 pytest**，同时支持生产环境容器化高并发，V2.0 数据库与队列层采用**“双驱动自适应配置”**：
> - **数据库**：基于 `SQLAlchemy 2.0` ORM，本地开发默认挂载 `sqlite:///data/enterprise.db`（开启 WAL 并发模式），生产环境通过环境变量 `DATABASE_URL` 一键切换 `PostgreSQL 16`。
> - **异步队列**：本地开发默认使用内置线程安全的 `AsyncTaskQueue (ThreadPool + Queue)`，生产环境通过配置切换 `Redis + Celery/ARQ`。

~~~text
┌────────────────────────────────────────────────────────────────────────────────────────┐
│ ⑤ 前端工程层 (frontend/ —— Vue 3 + TypeScript + Vite + Pinia + Element Plus + ECharts) │
│    1:1 真实还原演示原型 9 大模块：JWT角色登录 · 数据大盘 · 异步任务队列 · 左右分屏联动 │
│    (点击风险卡片自动滚动高亮原文 quote) · 报告中心 · ReAct法务问答 · 规则开关 · 审计表 │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │ RESTful API (JSON) + SSE (Server-Sent Events)
┌───────────────────────────────────────────▼────────────────────────────────────────────┐
│ ④ 服务网关与异步调度层 (backend/ —— FastAPI + Pydantic v2 + SSE + TaskWorker)          │
│    - 认证与审计中间件：JWT 角色鉴权（法务专员 / 管理员）+ 敏感操作自动写 audit_logs    │
│    - 异步任务与批量队列：上传秒回 task_id，支持单份后台审查与多文件批量并发排队        │
│    - 线程安全进度流：基于 on_step 回调事件总线推送 SSE 实时状态，彻底废弃 Monkey-Patch │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
┌───────────────────────────────────────────▼────────────────────────────────────────────┐
│ ③ 混合智能体编排层 (core/ —— 确定性 Workflow 主干 + Bounded ReAct 局部推理循环)        │
│    - 主干状态机：PREPROCESS(噪音剥离/OCR) → PARSE → SPLIT → LLM_EXTRACT → RULE_CHECK   │
│                  → LLM_SEMANTIC(含疑难条款 ReAct 深审) → REDLINE & REPORT              │
│    - 受控 ReAct 引擎 (core/react_agent.py, max_steps=3)：驱动疑难复核与【法务问答】    │
│      🛠️ Tool 1 [search_statutes]: 《民法典》与司法解释 BM25+关键词混合检索 RAG         │
│      🛠️ Tool 2 [diff_template]:   我方标准合同模板（采购/销售/NDA）条款级 Diff 比对    │
│      🛠️ Tool 3 [calc_exposure]:   违约金/逾期日利率/账期资金占用成本确定性沙盒计算器   │
│      🛠️ Tool 4 [query_memory]:    按 tenant_id 隔离的部门误报记忆与历史审查判例检索    │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
┌───────────────────────────────────────────▼────────────────────────────────────────────┐
│ ② 深度文档工程层 (core/preprocessor.py & core/redline.py)                              │
│    - 非标语料清洗：自动识别并剥离公告头尾非合同文本（消除 #11/#58 误报）+ 可选 OCR     │
│    - 双格式批注回写 (Redline)：Word 输出原生 OOXML 修订批注气泡；PDF 输出高亮批注副本  │
└───────────────────────────────────────────┬────────────────────────────────────────────┘
                                            │
┌───────────────────────────────────────────▼────────────────────────────────────────────┐
│ ① 企业级持久化数据层 (backend/models.py + data/knowledge/)                             │
│    - 关系型数据库 6 张表：tenants, users, review_tasks, review_findings,               │
│                           rule_configs(含15条独立开关), audit_logs                     │
│    - 法务知识资产库：data/knowledge/statutes.json (民法典库) + templates/ (标准模板库) │
└────────────────────────────────────────────────────────────────────────────────────────┘
~~~

---

## 三、V2.0 完整目录结构树（v2.0.9 实况更新 2026-10-20；规划期原版见 git 历史）

~~~text
Contract-Review-Agent/                        ← v2.0.9 实况结构（2026-10-20 更新）
├── AGENTS.md / CLAUDE.md        ← AI Agent 接入指引（所有 AI 读的第一份文件）
├── HANDOVER.md                  ← V1.0 交接基线（历史存档）
├── HANDOVER_V2.md               ← ★ 本文档：横幅速览 + 规划存档 + 收官记录 + 发版档案 + 任务卡
├── INTERFACE.md                 ← 接口签名契约（写死签名，严禁漂移）
├── FRONTEND.md / README.md      ← 前端工程约定 / 项目门面
├── requirements.txt             ← 依赖清单（纯 ASCII 注释——GBK 控制台教训）
├── .env / .env.example          ← 密钥与环境变量（.env 不入库；含 ZHIPU/PRIVATE 双 Key）
├── docker-compose.yml           ← 容器编排（app + data/config 卷挂载 + healthcheck；PG/Redis 注释占位）
├── Dockerfile                   ← 多阶段构建（node22 builder → py312 slim）
├── app.py / run_review.py       ← V1.0 Streamlit 与命令行入口（存档）
├── config/
│   ├── rules.yaml               ← 15 条红线规则库（初始化种子）
│   └── models.yaml              ← 模型网关配置（demo=智谱直连 / prod=内网 MaaS 10.0.2.81:3000）
├── core/                        ← ★ 审查内核
│   ├── interfaces.py            ← 【禁改】V1.0 数据类契约
│   ├── parser.py                ← 文档解析（含扫描件 OCR 分支，缓存复用）
│   ├── splitter.py / rule_engine.py / report.py / quote_verifier.py / llm_review.py
│   ├── llm_gateway.py           ← 模型网关（demo/prod 双环境 + 400 自动去参重试）
│   ├── preprocessor.py          ← 公告噪音剥离 + OCR 兜底
│   ├── rag.py                   ← 法条 BM25 检索 + 模板 Diff（数据在 data/knowledge/）
│   ├── tools.py                 ← ★ ReAct 四大工具（TOOL_SPECS 说明书 + run_tool 总调度）
│   ├── react_agent.py           ← ★ 受控 ReAct 引擎（三档推理深度/工具轮次联动/追问推荐）
│   ├── redline.py               ← Word 批注气泡 + PDF 高亮双引擎
│   ├── orchestrator.py          ← 审查编排状态机（on_step/tenant 穿透）
│   └── feedback.py              ← 误报/确认记忆库（多租户）
├── data/                        ← 【卷挂载】升级代码不丢数据
│   ├── enterprise.db (+wal/shm) ← 主库（SQLite WAL；7 张表）
│   ├── uploads/                 ← 运行时上传合同（v2.0.2 pathing 按文件名兜底）
│   └── knowledge/               ← statutes.json 法条库 + templates/ 标准模板
├── backend/                     ← ★ FastAPI 服务层
│   ├── main.py                  ← 应用入口（静态托管 dist + 审计中间件 + 8 组路由挂载）
│   ├── database.py              ← Engine/Session/种子 + 轻量迁移 _run_lightweight_migrations
│   ├── models.py                ← 7 张 ORM 表（含 T44 QaSession 历史会话）
│   ├── schemas.py               ← Pydantic 契约（三档 reasoning_effort / 会话 / suggestions）
│   ├── auth.py / worker.py / pathing.py   ← 鉴权审计 / 任务队列+SSE / 路径兜底(v2.0.2)
│   └── routers/                 ← 8 组路由：tasks/dashboard/reports/qa/qa_sessions/rules/auth/audit
├── frontend/                    ← ★ Vue3 + TS + Vite（dist 由 FastAPI 托管）
│   └── src/
│       ├── api/                 ← http 封装 + qaStream(SSE 解析) + qaSessions(历史会话)
│       ├── components/          ← QaMessageList(含答后追问) / QaDrawer / ReActSteps
│       └── views/               ← 九大模块视图（QaChatView 含历史侧栏/三档选择器/智能chips）
├── tests/                       ← ★ 29 个测试文件 / 288 项用例（第一验收线）
├── docs/                        ← 演示脚本 / 答问手册 / 冷启动口令 / 压测报告 / 发布说明
├── scripts/                     ← 部署与压测脚本
└── output/                      ← 导出产物（报告/CSV，运行时生成）
~~~

---

## 四、V2.0 新增与扩展核心接口规范（写死签名，严禁漂移）

### 4.1 `core/preprocessor.py`（T14：非标语料清洗、公告头尾剥离与可选 OCR 兜底）

~~~python
def strip_announcement_noise(text: str, enable_ocr: bool = False,
                             ocr_image_path: str = None) -> tuple[str, dict]:
    """剥离上市公司公告类 PDF 头尾的非合同正文噪音（如董事会决议说明、证券代码头、保荐核查意见尾），
    并在文本为空/扫描件且 enable_ocr=True 时调用轻量级 OCR 兜底提取文本。
    返回: (cleaned_text, meta_info)
    meta_info 含 {
        'stripped_head_chars': int,
        'stripped_tail_chars': int,
        'is_announcement': bool,
        'ocr_used': bool,
    }
    约束: 若输入为标准合同（无公告特征且无需 OCR），必须原样返回
          (text, {'stripped_head_chars': 0, 'stripped_tail_chars': 0, 'is_announcement': False, 'ocr_used': False})，零误伤！
    """
~~~

### 4.2 `core/rag.py`（T15：法规库混合检索与标准模板 Diff 引擎）

~~~python
def search_statutes(query: str, top_k: int = 3) -> list[dict]:
    """从 data/knowledge/statutes.json 检索最相关的《民法典》及司法解释条文。
    返回: [{'law': '《民法典》', 'article': '第五百八十五条', 'title': '违约金调减', 'content': '...', 'score': float}]
    """


def diff_with_template(contract_type: str, clause_text: str) -> dict:
    """将待审合同条款与 data/knowledge/templates/ 下对应类型的我方标准模板条款进行比对。
    返回: {'matched_template_clause': str, 'similarity': float, 'deviations': list[str], 'risk_hint': str}
    """
~~~

### 4.3 `core/react_agent.py`（T16：受控 ReAct 循环与多轮法务问答引擎）

~~~python
@dataclass
class ReActStep:
    step_no: int
    thought: str
    action: str          # 'search_statutes' | 'diff_template' | 'calc_exposure' | 'query_memory' | 'finish'
    action_input: dict
    observation: str


@dataclass
class QAResponse:
    answer: str
    citations: list[str]         # 引用的合同条款号与法条名
    steps: list[ReActStep]       # 完整的 ReAct 思考与工具调用轨迹（供前端展示思维链）
    prompt_tokens: int
    completion_tokens: int
    cost_estimate: float


def run_legal_qa(question: str, review_result: ReviewResult, contract_text: str,
                 client=None, max_steps: int = 3, tenant_id: str = 'default') -> QAResponse:
    """基于当前合同审查结果与原文上下文，执行受控 ReAct 循环回答用户法务追问。
    每步工具调用结果作为 Observation 注入上下文，最多循环 max_steps 步必定收敛输出答案。
    """
~~~

### 4.4 `core/redline.py`（T17：Word 原生批注气泡 + PDF 高亮批注副本双格式引擎）

> **双格式覆盖策略**：Word 格式（`.docx`）直接操作 OOXML 注入原生右侧修订批注气泡；PDF 格式（`.pdf`）利用 `PyMuPDF (fitz)` 坐标定位并输出带彩色高亮与悬浮批注弹窗（Highlight Annotation）的 PDF 副本，两种格式并行覆盖企业全部主流场景。

~~~python
def inject_word_comments(src_docx_path: str, findings: list[Finding],
                         out_docx_path: str = None, author: str = 'AI法务初审员') -> bytes:
    """在原版 .docx 合同中按 Finding.quote 精确定位文本，直接写入 Word 原生修订批注气泡（Comments）。
    - 支持单个 Run 内定位与跨多个 Run 节点的文本对齐与 Run 切分；
    - 批注内容格式：'【{severity}风险 · {rule_name}】{message}\n修改建议：{suggestion}\n依据：{legal_basis}'；
    - 若某条 Finding 为'全篇'缺失类风险或 quote 未匹配到段落，自动挂载于文档首段标题处作为全局批注，绝不丢失；
    - 返回生成的 .docx 字节流（若指定 out_docx_path 则同时落盘）。
    """


def inject_pdf_highlights(src_pdf_path: str, findings: list[Finding],
                          out_pdf_path: str = None, author: str = 'AI法务初审员') -> bytes:
    """在原版 .pdf 合同中按 Finding.quote 检索文本坐标，注入高危红/中危橙/低危黄高亮标注与弹窗批注内容。
    - 若为全文缺失类风险，在 PDF 首页顶部插入汇总批注图标（Text Annotation）；
    - 返回生成的带批注 .pdf 字节流（若指定 out_pdf_path 则同时落盘）。
    """
~~~

### 4.5 核心编排与多租户扩展签名（T18：100% 向后兼容 V1.0）

~~~python
# core/orchestrator.py —— 新增默认参数，不传参时行为与 V1.0 完全一致
def run_review(file_path: str, config_dir: str = None, use_llm: bool = False,
               on_step: callable = None, preprocess: bool = False,
               tenant_id: str = 'default', disabled_rule_ids: list[str] = None) -> ReviewResult:
    """on_step 回调签名: on_step(step_name: str, status: str, detail: str, elapsed: float)
    status 枚举: 'running' | 'done' | 'skipped' | 'failed'
    """

# core/rule_engine.py —— 新增 disabled_rule_ids 可选过滤
def run_rules(text: str, clauses: list[Clause], config: dict = None,
              contract_type: str = None, disabled_rule_ids: list[str] = None) -> list[Finding]:
    """若规则 id 在 disabled_rule_ids 中则跳过，实现 15 条规则独立启停。"""

# core/feedback.py —— 所有函数扩展 tenant_id: str = 'default'
def add_feedback(rule_id: str, clause_text: str, action: str,
                 db_path: str = None, tenant_id: str = 'default') -> int: ...
def apply_feedback(findings: list[Finding], db_path: str = None,
                   tenant_id: str = 'default') -> tuple[list[Finding], list[Finding]]: ...
~~~

### 4.6 SSE 实时进度流消息协议（T20：`GET /api/tasks/{task_id}/stream`）

后端通过 `text/event-stream` 推送给 Vue3 前端的每条标准 JSON 数据帧结构写死如下，前端 `FlowStepper.vue` 据此实时渲染节点动画：

~~~json
{
  "task_id": 101,
  "status": "running",
  "current_step": "LLM_SEMANTIC",
  "step_status": "running",
  "progress": 75,
  "detail": "正在执行大模型语义审查与 quote 逐字溯源（4路并发）…",
  "elapsed_sec": 18.4,
  "error": null
}
~~~
- `status`（任务总状态）：`'pending' | 'running' | 'confirming' | 'done' | 'failed'`
- `current_step`（当前节点）：`'PREPROCESS' | 'PARSE' | 'SPLIT' | 'LLM_EXTRACT' | 'RULE_CHECK' | 'LLM_SEMANTIC' | 'REPORT'`
- `step_status`（节点状态）：`'waiting' | 'running' | 'done' | 'skipped' | 'failed'`
- `progress`（总进度百分比）：`0 ~ 100`

### 4.7 `backend/models.py`（T19：企业级关系型数据库 6 张核心表）

1. `Tenant`（租户/部门表）：`id, code('dept_procurement'/'dept_sales'/'dept_legal'), name, created_at`
2. `User`（用户表）：`id, username, display_name, role('specialist'|'admin'), tenant_id`
3. `ReviewTask`（审查任务台账表）：`id, title, file_name, file_path, contract_type, mode('rules'|'llm'), status('pending'|'running'|'confirming'|'done'|'failed'), current_step, pages, chars, high_count, medium_count, low_count, cost, elapsed_sec, error_msg, tenant_id, creator_id, created_at`
4. `ReviewFinding`（风险发现明细表）：`id, task_id, rule_id, rule_name, severity, category, legal_basis, clause_no, quote, message, suggestion, pos, status('active'|'suppressed'|'confirmed')`
5. `RuleConfig`（部门级红线配置表）：`id, tenant_id, penalty_max_pct, deposit_max_pct, payment_max_days, overdue_max_wanfen, our_side, our_city, disabled_rule_ids(JSON列表，支持15条规则独立开关), updated_at`
6. `AuditLog`（安全审计日志表）：`id, user_name, role, tenant_id, action, target, detail, created_at`

---

## 五、四周开发排期与任务卡拆解（W5~W8，共 20 工作日 / 160 工时）

> ✅ **规划期存档**：T14~T33 共 20 张任务卡已全部执行完毕（见文末「V2.0 全线
> 收官记录」总战报）。与规划的两处有意差异：W8 Day 17 的 PostgreSQL + Redis
> 编排按立项简化决策未启用（任务卡 T40/T41 已就绪待派发）；Day 19 独立运维
> 手册未成文（由 /docs 内置承担）。以下原文保留作历史对照。

### 第一周（W5）：Agent 大脑进化与深度文档工程（内核层，40 工时）
- **Day 1（8h）· 任务卡 T14**：实现 `core/preprocessor.py`（上市公司公告头尾剥离器 + 可选 OCR 兜底接口），在盲测集 #11/#58 样本上验证误报消除，编写 `tests/test_preprocessor.py`（≥8 个用例）。
- **Day 2（8h）· 任务卡 T15**：构建 `data/knowledge/statutes.json`（《民法典》合同编 60 条核心法条）与 3 份标准合同模板；实现 `core/rag.py`（法规检索 + 模板条款级 Diff），编写 `tests/test_rag_and_diff.py`（≥10 个用例）。
- **Day 3（8h）· 任务卡 T16**：实现 `core/tools.py`（4 大工具含财务敞口计算器）与 `core/react_agent.py`（受控 ReAct 循环引擎 + 法务多轮问答），编写 `tests/test_react_agent.py`（FakeLLM 零 token 测试 ReAct 多步调用、上限截断、异常降级，≥10 个用例）。
- **Day 4（8h）· 任务卡 T17**：攻坚 `core/redline.py`（Word 原生 OOXML `comments.xml` 批注气泡回写 + PDF 原文高亮批注副本双引擎），编写 `tests/test_redline.py`（验证单 Run、跨 Run、缺失条款挂载、PDF 批注生成及 XML 结构合法性，≥8 个用例）。
- **Day 5（8h）· 任务卡 T18**：升级 `core/orchestrator.py`、`core/rule_engine.py` 与 `core/feedback.py`（穿透 `on_step` 线程安全回调、`preprocess`、`tenant_id` 多租户隔离、`disabled_rule_ids` 规则独立启停），确保 V1.0 原有 88 项单测 + W5 新增 36+ 项单测（阶段累计 **124+ 项单测**）100% 全绿。

### 第二周（W6）：FastAPI 企业级异步后端与多租户数据库（服务层，40 工时）
- **Day 6（8h）· 任务卡 T19**：搭建 `backend/database.py` 与 `backend/models.py`（SQLAlchemy 6 张表 + 默认种子数据：自动将 V1.0 样本合同与盲测结果导入台账，开箱即有丰富大盘数据）。
- **Day 7（8h）· 任务卡 T20**：实现 `backend/worker.py`（后台异步任务队列 + 批量审查并发调度器 + 遵循 4.6 协议的 SSE 状态机实时进度广播器），彻底替代 Streamlit Monkey-Patch。
- **Day 8（8h）· 任务卡 T21**：开发核心业务路由 `routers/tasks.py`（上传单份/批量合同、查询任务列表、获取审查详情、标记误报/确认联动多租户记忆库）与 `routers/dashboard.py`（大盘统计与提效计算）。
- **Day 9（8h）· 任务卡 T22**：开发 `routers/reports.py`（支持导出独立报告 `.docx`、**带原生批注原合同 Redline `.docx`/`.pdf`**、CSV 明细）、`routers/qa.py`（ReAct 法务问答接口）与 `routers/rules.py`（部门级阈值与 15 条规则独立开关）。
- **Day 10（8h）· 任务卡 T23**：实现 `backend/auth.py` 与 `routers/audit.py`（角色切换鉴权、全自动审计日志埋点），编写 `tests/test_backend_api.py`（FastAPI TestClient 端到端测试 ≥16 项，全项目累计单测突破 **140+ 项终态目标**）。

### 第三周（W7）：Vue3 + TypeScript 现代前端重构（应用层，40 工时）
- **Day 11（8h）· 任务卡 T24**：初始化 `frontend/`（Vue3 + TS + Vite + Pinia）工程骨架，实现【登录门（法务专员/管理员双角色选择 + 部门租户切换）】、顶栏环境标识与左侧 9 模块导航栏。
- **Day 12（8h）· 任务卡 T25**：开发【🏠 工作台大盘】（4 大核心指标卡、待处理高危合同表、人工 vs Agent 提效对比 SVG/图表）与【📋 审查任务中心】（搜索过滤、新建单份/批量审查弹窗、队列状态实时刷新）。
- **Day 13（8h）· 任务卡 T26**：开发核心视图【🔍 审查详情页】：顶部 5 节点流式进度条（SSE 驱动）+ 左条款原文（命中标红）+ 右风险卡片（展开建议/依据、点击卡片左侧原文平滑滚动并高亮 `quote`、误报/确认按钮）。
- **Day 14（8h）· 任务卡 T27**：开发【💬 法务问答页】（预设问题 Chip + 自由追问、展示 ReAct 思考步骤折叠面板与法条引用证据卡）与【🛠 红线规则配置页】（4 项滑块 + 主体/城市 + **15 条规则独立 Toggle 开关**）。
- **Day 15（8h）· 任务卡 T28**：开发【📑 报告中心】（一键下载标准报告 / **Redline 原生批注合同 Word & PDF** / CSV）、【🚀 能力路线图】、【🏛 技术架构】与管理员专属【🧾 审计日志页】。

### 第四周（W8）：容器化部署、全链路压测与终极交付（交付层，40 工时）
- **Day 16（8h）**：前后端全链路联调，实现 FastAPI 静态托管 Vue3 构建产物（`frontend/dist`），做到生产环境单端口一键启动。
- **Day 17（8h）**：编写 `Dockerfile`、`docker-compose.yml`（FastAPI + PostgreSQL + Redis + Nginx）与内网私有化一键部署脚本。
- **Day 18（8h）**：执行批量合同并发压测（15 份语料一键入队并发审查）与 Redline 批注回写专项评测，输出《V2.0 生产级压测与红线批注验收报告》。
- **Day 19（8h）**：更新全套交付文档（`HANDOVER.md` 终版、Swagger/OpenAPI 接口手册、运维手册）。
- **Day 20（8h）**：Git 版本封板（V2.0 Release），整理最终答辩演示材料。
---

## 【W8 Day 16 · 任务卡 T29 · 生产级体验补强】实施记录（2026-10-16，架构侧直接实施）

四项改造全部完成，全量回归通过（222 项测试全绿）：

1. **大模型调用提速调优**：config/models.yaml 双档统一 glm-5.3-flash +
   thinking_budget 1024→256（用户实测调整）；核查确认 llm_gateway 的
   chat_options 经 extra_body 正确透传（核心/llm_gateway.py L102-107），
   无阻塞点；前端 http.ts 请求超时 180s→300s 兜底。
2. **扫描件 PDF 离线 OCR 端到端**：requirements.txt 引入
   rapidocr-onnxruntime；core/parser.py PDF 分支文本层 <100 字时自动
   fitz 逐页渲染（dpi200，BGR 连续内存 ndarray）→ RapidOCR 识别；
   成功后写伴生缓存 <file>.ocr.txt，后续 parse_document（含
   /api/qa/ask 读源合同）检测到缓存直接秒读，绝不重复 OCR；
   OCR 后仍 <100 字抛 ValueError（parser 外层 except 对 ValueError
   放行不包壳）；orchestrator 的 <100 字扫描件防护保留为最终防线。
   ★ 实施教训：fitz insert_text 默认 helv 字体渲染不了汉字（测试样例
   位图全白致 OCR 空结果），测试必须用内置中文字体 fontname='china-s'；
   通道反转切片产生负步长数组，cv2 预处理要求连续内存，必须
   ascontiguousarray。新增 tests/test_parser_ocr.py 4 用例（图片型提取/
   缓存复用/空白页 ValueError/文本层跳过 OCR）。
3. **生产级账号密码登录**：backend/routers/auth.py 预置演示密码映射
   （specialist:123456 / admin:admin123）；请求体携带 password 字段时
   严格校验（错则 401 "用户名或密码错误"），未携带（或显式 null）保持
   免密通过——既有单测与演示模式零破坏。前端 LoginView 升级为
   用户名+密码(show-password)+部门下拉+登录按钮的生产级表单，保留
   两张「演示快捷填入」卡片（点击自动填入）；auth store 与 api 层
   login 签名加可选 password。新增 3 个密码路径测试（test_17~19）。
4. 依赖白名单新增：rapidocr-onnxruntime>=1.3.0（requirements.txt）。

回归：后端 pytest 222 passed（215 + OCR 4 + 密码 3）；前端
npm run build 零错误。T29 之后进入 W8 容器化编排（前端 Nginx +
后端 + PostgreSQL 三容器）。

### T29 实施修正补充（同日二次回归后定稿）
- OCR 触发判据从"总量<100 字"细化为：**总量<100 字 且 每一页文本层均
  <20 字**（max_page_chars<20）——首轮回归暴露 test_parse_pdf 的 22 字
  合法短文本 PDF 被一刀切误伤，细化后真扫描件（每页 0 文本层）仍命中，
  短小真实文本型 PDF 不误伤；
- tests/test_gateway.py::test_get_client_with_fake_key 断言受控演进：
  models.yaml 双档统一 glm-5.3-flash 后 flagship 断言同步更新；
- 最终基线：**222 passed 全绿**（215 既有零回归 + OCR 4 + 密码 3）。

---

## 【W8-T32 实施记录】任务卡 T32 · 法务问答流式输出（✅ 已落地）

> 状态更新（2026-10-19）：本卡已于 W8 收官前实现并交付（POST
> `/api/qa/ask/stream` SSE 协议 + 前端 fetch/ReadableStream 渲染）；
> 后续 v2.0.5 打字机渲染与 v2.0.6 三档推理深度切换均在本机制上迭代。
> 以下为规划期原文存档：

背景：实测 glm-5.3-flash 生成速度约 55 tok/s，QA 最终作答 2500+ 字需
60~110s 生成 + 2~3 次串行调用，总延迟 3~5 分钟。T31 已落地"作答限长
800 字 + max_steps=2"两项提速（详见 T31 实施记录），本卡为体验根治项：

- 后端：新增 GET（或 POST）`/api/qa/ask/stream`——SSE 帧流式返回：
  先推 `steps` 事件（每步 Thought/Action/Observation 供前端思维链
  实时渲染），最终作答阶段以 OpenAI SDK `stream=True` 逐 token 推
  `answer_delta` 帧，结束推 `done` 帧（含 citations/cost 计量）；
  react_agent 需拆分"工具循环"与"最终作答"两段，finish 调用改流式
  （client.chat 增加 stream 参数或新增 chat_stream 方法）；
- 前端：QaDrawer/QaChatView 改用 fetch+ReadableStream（EventSource
  不支持 POST），assistant 气泡增量渲染 + 思维链面板逐步点亮；
- 复用 `src/api/sse.ts` 的解析模式；断线降级为现有同步接口。

## 【W8-T31 实施记录】QA 提速（2026-10-16，架构侧直接实施）

1. core/react_agent.py 输出格式铁律中 answer 键追加作答长度约束：
   默认 800 字以内精炼（结论先行/分点/保留法条引用），仅用户明确要求
   "详尽/深度/全面"时放宽至 1500 字——实测根因：glm-5.3-flash 生成
   速度 ~55 tok/s 且无视字数要求（要求 300 字实测输出 6001 tok），
   2500+ 字作答单步即 60~110s；
2. 前端 QaDrawer/QaChatView max_steps 3→2（1 次工具 + 收敛，省一次
   串行调用），QaChatView 能力条文案同步；
3. 预期效果：QA 总延迟 3~5 分钟 → 1 分钟内；体验根治待 T32 流式。

---

# ═══════════════════════════════════════════════════════════════
# V2.0 全线收官记录（2026-10-17 封板）
# ═══════════════════════════════════════════════════════════════

## 一、总战报（T14 ~ T33 共 20 张任务卡，三周完成）

| 阶段 | 任务卡 | 内容 | 测试基线 |
|---|---|---|---|
| 启动 | — | app.py 上传缓存修复 + 本规划文档入库 | 88 绿 |
| W5 内核层 | T14~T18 | 非标语料清洗 / 法规RAG(65条) / 受控ReAct / Redline双引擎 / 三模块多租户扩展 | 88 → 155 |
| W6 服务层 | T19~T23 | SQLAlchemy 6表 / 异步队列+SSE / 七组路由 / HMAC鉴权+审计 | 155 → 215 |
| W7 前端 | T24~T28 | Vue3+TS+Vite+Pinia 九大模块全实装（Element Plus 按需引入 810→336kB） | 215（+前端 build 零错误） |
| W8 生产补强 | T29~T33 | RapidOCR 扫描件端到端+缓存 / 账号密码登录 / 失败重试+删除 / QA限长提速 / SSE流式问答 / 容器化单端口全栈 | 215 → **240** |

**最终基线：240 项测试全绿（V1.0 的 88 项零回归）+ 前端 vue-tsc/build 零错误。**

## 二、架构终态（五层）

1. **内核层** core/：preprocessor（公告头尾剥离+OCR钩子）→ parser（含扫描件
   自动OCR+.ocr.txt缓存）→ splitter → rule_engine（15规则+独立启停）→
   llm_review（语义审查）→ rag（BM25+模板Diff）→ react_agent（受控循环+
   流式）→ redline（OOXML批注+PDF高亮）→ report → orchestrator（on_step
   回调+preprocess+tenant穿透）→ feedback（多租户记忆）；
2. **服务层** backend/：models 7表 / worker 线程池队列+单调progress / 
   broadcaster / 八组路由（tasks上传列表详情SSE反馈 / dashboard 24键 /
   reports三格式 / qa同步+流式 / rules / auth / audit）/ auth.py HMAC 
   token（AUTH_SECRET 环境变量，缺省 dev 值仅限本地）/ main.py 审计
   middleware + 单端口静态托管；
3. **前端层** frontend/：Vue3+TS+Vite+Pinia+Element Plus（按需引入）+
   ECharts，9 大模块全实装，SSE 流式问答（思维链逐步点亮+逐字打印）；
4. **数据层**：SQLite（enterprise.db 主库 WAL + feedback.db 记忆库），
   DATABASE_URL 一键切 PostgreSQL（表定义全通用类型）；
5. **部署层**：多阶段 Dockerfile（node22 builder → py312 slim）+
   docker-compose（data 卷持久化 + config 卷挂载【改模型配置即时生效】+
   healthcheck）+ nginx.conf 可选（SSE proxy_buffering off 三件套）。

## 三、部署与运行手册（速查）

```bash
# 方式A·本地开发/演示（双终端）
cd frontend && npm install && npm run build   # 前端构建一次
.venv/Scripts/python -m uvicorn backend.main:app --port 8000
# 浏览器访问 http://127.0.0.1:8000（登录：specialist/123456 或 admin/admin123）

# 方式B·容器化（单命令）
docker compose up --build -d     # .env 参考 .env.example
```

生产上线清单：① .env 设独立 AUTH_SECRET（默认 dev-secret 仅限本机）；
② 修改演示默认密码；③ 需多实例/高并发时切 PostgreSQL（DATABASE_URL）；
④ 反向代理场景确认 SSE 不缓冲（T32 已响应头预埋 + nginx.conf 可选）。

## 四、已知问题与遗留（按优先级）

1. **AI 语义审查（LLM 模式）耗时较长**：根因是串行大模型调用 × 长上下文，
   非系统缺陷。v2.0.4 已定位根因（glm-5.3-flash 强制思考型、思考量不可控）
   并以 `reasoning_effort` 档位接管（问答 16s 级；审查走后台队列 + SSE，
   不阻塞界面）。三个思考档位的量化对比见 v2.0.6 发版记录；
2. ~~**fitz → pymupdf API 迁移**~~：✅ **已完成**（2026-10-18，commit
   4dd6aa2）——6 文件 42 处机械改名 + importorskip 特例，启动告警清零；
3. **app.py（V1.0 Streamlit 入口）**：保留于仓库根作为 V1.0 存档，
   非主入口，去留待产品决策；
4. **偶发 LLM 网关超时**：上游偶发抖动可致单次问答失败，重试即恢复
   （问答有 FakeLLM 降级链路兜底，审查有 failed 状态+人话 error+重试按钮）；
5. **★ 容器运行期间严禁宿主机直写 enterprise.db（2026-10-20 实测教训）**：
   SQLite WAL 的跨进程协调在 Docker Desktop Windows 挂载卷（gRPC-FUSE）上
   不完整——容器运行时从宿主机直接读写主库会得到过期/分叉视图（实测表现：
   API 删除后宿主机读到"复活"、宿主机更新与容器写入互相覆盖）。纪律：
   **容器运行期间一切数据操作走 API**；确需直操作数据库（批量修正/迁移）
   必须 `docker stop` → 宿主机单写者操作 → `docker start`（停机窗口内
   单写者安全）。只读查询同样建议停机窗口或走 API。

## 五、协作模式归档

本阶段采用"架构侧定桩验收（Claude）+ 实现（Gemini）+ 用户实测"三角色
协作，一卡一存档（一卡一个 git commit），累计 30+ 存档提交、0 生产事故、
V1.0 测试零回归。T14~T23 后端卡走 stub docstring 即规格模式；T24~T28 
前端卡走 FRONTEND.md 工程约定模式；T29+ 生产卡由用户实测驱动、架构侧
直接实施或出卡给 Gemini，均已在本文件与 .workbuddy 留痕。

---

## 【v2.0.1 追加发版记录】（2026-10-18，v2.0.0 发版当日修复补丁）

v2.0.0 发布后经用户实测连环暴露并修复 4 个问题（均一卡一存档）：

1. **requirements.txt 编码崩溃**（9cae3c6）：中文注释在 GBK 代码页控制台
   导致 pip UnicodeDecodeError——注释改纯 ASCII（教训：面向用户终端的
   清单类文件一律纯 ASCII）；
2. **演示脚本补系统代理红线**（d81b173）：系统代理开启时 httpx 跟随代理
   劫持本机请求致 502——演示前必须关代理；
3. **★ worker 去重集合 × SQLite rowid 复用边界 bug**（dbccfe6）：
   `_completed_ids` 永久记忆已完成 id + 表无 AUTOINCREMENT 删最大 id 行
   后 rowid 复用 → 重建同 id 任务被幂等静默跳过、永远 pending。修复：
   submit_task 命中时回查 DB 放行 + delete_task 路由挂钩同步清理集合 +
   2 个复现测试（test_13/14）；
4. **压测脚本代理自愈 + 部署脚本括号崩溃**（1cd2989 / 518ba74）：
   stress_test.py 预声明 NO_PROXY 本机直连；deploy_windows.bat if 块内
   echo 文本含未转义圆括号致 cmd 解析崩溃——去括号。

**基线：247 项测试全绿；15 份语料并发压测复跑 2 轮 15/15 通过
（端到端 1.167s / 吞吐 12.85 任务/秒）。**

---

## 【v2.0.1 后·容器化实测归档】（2026-10-19）

用户本机完成 Docker Desktop 安装与容器化全链路实测（遗留清单最后一项闭环）：

- **安装**：Docker Desktop（Per-user / WSL2 后端）；过程踩坑已归档——
  `wsl --install` 403（VPN 劫持微软下载端点，关 VPN 解决）；
  虚拟机平台未启用用 DISM 手动启用（`dism /online /enable-feature
  /featurename:VirtualMachinePlatform`）；
- **国内镜像加速**：Docker Desktop → Docker Engine JSON 加
  `"registry-mirrors": ["https://docker.m.daocloud.io"]`（Docker Hub 国内
  直连被墙，开 VPN 亦无效——Docker 拉取不走系统代理，镜像源是正解）；
- **实测结果**：`docker compose up --build -d` 多阶段构建成功
  （npm ci/build + pip install + 前端 dist 打包），单端口 8000 全栈运行；
- **bat 第二坑归档**：`if (...)` 块内 echo 文本含未转义圆括号会被 cmd
  提前闭合块（"此时不应有 ."）——echo 文本禁裸括号（518ba74）。

**排期对照备注（诚实清单）**：W8 Day 17 排期的 PostgreSQL + Redis 编排
**未启用**（compose 内有注释占位，SQLite 单容器按立项简化决策执行）；
Day 19 的独立运维手册未成文（OpenAPI 文档由 /docs 内置承担）。
均为有意简化，非缺陷；启用时机由业务需求决定。

---

## 【v2.0.2 ~ v2.0.6 追加发版记录】（2026-10-19，容器实测驱动 6 连修）

当日容器化实测驱动连环修复与一个特性（均一卡一存档，全部已固化进镜像）：

- **v2.0.2**（6ec7f45）：`backend/pathing.py` 跨运行时源文件路径可移植——
  绝对路径在本运行时不可达时按文件名到 `data/uploads/` 兜底（容器/宿主机
  共用同一 enterprise.db 与上传卷，仅存的路径串不同），修容器内宿主机任务
  的法务问答 / 报告导出 / 失败重试 400「源文件不可读」；
- **v2.0.3**（7585a83）：大盘图表页内切换部门后空白——模板 `v-if` 骨架屏
  切换销毁重建图表容器 DOM × ECharts `init` 只执行一次的判断 = 旧实例绑在
  已脱钩节点上画图；修复 = renderCharts 脱钩检测（isDisposed/getDom 比对）
  dispose 重建。【前端通则：v-if 骨架屏 × ECharts init-once 必踩脱钩坑】
- **v2.0.4**（648fa1d + 4eb3a04 + ffa5ae4）：法务问答偶发空答案。根因 =
  glm-5.3-flash 为**强制思考型模型**（`thinking:{type:disabled}` 直接 400
  「该模型始终思考」；budget/effort 参数均被上游静默忽略，思考量不可控），
  烧穿 max_tokens 时 content 为空（finish=length）→ JSON 解析失败 → 兜底
  返回空答案。真参数 = OpenAI 风格 `reasoning_effort`（low 档思考归零直出
  完整答案，QA 延迟 80~149s → 16s）。修复：4000 输出预算 + 空 content 视同
  失败自动重试 + 兜底分支协议原文防泄漏（_salvage_answer_from_json）+
  `_build_extra_body` 改 chat_options 通用透传 + 网关 400 自动去参重试；
- **v2.0.5**（c7c2573）：问答打字机渲染——reasoning_effort=low 后模型直接
  写全 answer 字段走「整段单帧下发」分支，逐字效果消失；QaChatView 改缓冲
  队列 + 25ms 定时器逐字上屏（done 帧后加速），错误/中断/降级全路径收尾；
- **v2.0.6**（0325ab6 + fdecb25 + 977cd8b）：问答**推理深度三档切换**
  ⚡极速 / ⚖️均衡 / 🧠深度——上游合法值实测仅 **low/high/max（无 medium）**，
  联动输出预算 4000/6000/12000、**工具轮次 2/3/3**（显式传参优先）+ high 档
  系统提示词解锁 1500 字详尽口径；`_parse_json_object` 兼容深思考档「多个
  连排 JSON 对象」（JSONDecoder raw_decode 取首个完整对象）；三档选择器
  置于输入框旁（QaMessageList 可选 effort prop），finish 步骤参数栏友好化。

**基线：256 项测试全绿（252 零回归 + 4 新测试）；三档 live 实测
low 12~18s / high 33~38s / max 117~205s 全过，全部有引用、零协议泄漏。**

---

## 【v2.0.7 追加发版记录】（2026-10-19 晚，T44 历史会话 + MaaS 对接准备 + 快捷问题合同感知）

- **T44 问答历史会话**：新增 `QaSession` 表（task/tenant/username/title/
  messages JSON/时间戳，init_db 自动建表不影响存量）；新增
  `/api/qa/sessions` 完整 CRUD（列表 updated_at 倒序轻量化不含 messages、
  详情含全量、标题自动取首问前 30 字、显式 title 优先）；租户/用户名强制
  取自 token，跨租户一律 404 不泄露存在性；
- **前端**：QaChatView 左侧 240px 历史会话侧栏（➕ 新建对话 / 当前合同与
  全部历史切换 / 标题 + 任务徽标 + 时间 + 悬停重命名✎与删除✕ / 点击回看
  跨合同自动切换）；QaDrawer 打开自动载入最近会话 + 头部「➕ 新对话」；
  流式 done / 打字机收尾 / 同步降级三路径完成即持久化（快照采用终帧全文，
  与打字机动画互不影响）；
- **T43 MaaS 对接准备就绪**（账号发放）：探测确认 10.0.2.81:3000/v1
  OpenAI 兼容 ✓、Key 有效 ✓、模型 ID=GLM-5.3-Flash ✓、reasoning_effort
  接受 ✓；models.yaml prod 环境写实 + PRIVATE_API_KEY 通道（compose/.env）；
  **compose 挂载 ./config:/app/config:ro——改 yaml 即时生效，切模型无需
  重建镜像无需重启**；计价口径：demo=CNY 元（智谱官网价）/ prod=网关积分 D；
  容器内 prod 端到端实测通过（602 token / 0.0017）；default_env 保持 demo；
  【2026-10-20 实测补充】网关不透传 reasoning_effort（三型号全部强制思考），
  切换后问答显著变慢 → **维持 demo 暂不切换**，阻塞点见 T43 卡；
- **快捷问题合同感知**：选中合同后按真实高危发现动态生成贴身 chips
  （如「第五条的违约金比例过高风险怎么处理？」），不足补模板比对/敞口
  兜底，详情失败回退通用；对话开始后 chips 自动收起（纯前端确定性逻辑）；
- **验收**：266 项测试全绿（257 零回归 + 9 项会话测试：自动标题/空会话
  缺省/过滤排序/轻量化/更新规则/删除/未知 404/未登录 401/租户隔离）；
  容器 CRUD 全链实弹验证通过。

**基线：266 项测试全绿。**

---

## 【v2.0.8 追加发版记录】（2026-10-20 晨，实测反馈三连修）

用户实测 T44 后反馈三处，当日修复：

1. **重命名被覆盖 bug**：✎ 改名后，下一条消息的持久化（只传 messages）
   触发「自动取首问」→ 自定义标题被覆盖。修复：QaSession 新增
   `title_custom` 标记列（database.py 新增轻量迁移机制
   `_run_lightweight_migrations`——ALTER 幂等补列，create_all 不改旧表）；
   显式传 title 置 title_custom=True，此后不再自动取名；
2. **历史侧栏「#编号」困惑**：徽标实为「所属合同编号」（同一合同的多个
   会话同号属正常），「当前合同」视图下信息冗余——改为仅「全部历史」
   视图显示；
3. **T45 任务卡内容充实**：明确现状（合同感知 chips 仅开场展示，答后无
   推荐）与 T45 的互补定位（答后 3 个 AI 追问 chips），供 Gemini 派发。

**基线：267 项测试全绿（266 零回归 + 2 项改名保护测试）。**

---

## 【v2.0.9 追加发版记录】（2026-10-20 晨，T45 AI 追问推荐，Gemini 实现 + 架构侧验收）

- **done 帧新增 suggestions**：finish 收敛时同次生成 3 条追问（每条 ≤20 字，
  清洗去空/去序号/去重/排除原问题），模型缺失时三级兜底（合同发现 →
  工具互补 → 通用高价值）；生成异常静默跳过不阻塞 done 帧；
- **前端**：答后紫色「💡 猜你想问」chips（streaming/error 不显示，点击即发，
  随消息持久化）；与开场合同感知 chips 互补；抽屉同步透传；
- **验收修正（Gemini 批量替换损坏 4 处手工修复）**：QaMessageList 泛型
  与 2 处 v-if 模板截断、QaChatView computed 泛型；架构侧补同步接口路径
  （QAResponse.suggestions 字段 / QAResponseOut / qa.py 路由透传）与抽屉
  onDone 透传；
- **验收**：271 项测试全绿（267 零回归 + 4 项建议帧测试）；容器实弹：
  流式与同步两路 done 均带上下文追问；
- **【2026-10-20 午后追加】容器内 OCR 引擎修复**（Dockerfile）：slim 镜像
  缺 libgl1/libglib2.0/libxcb1 导致 opencv 导入失败、解析器误判"未安装
  OCR 引擎"（本地 venv 正常、容器内失败的环境差异）；Dockerfile 已补
  系统库 + apt 源切阿里云；运行容器现场 apt 恢复（真实-01 重跑成功：
  OCR 识别→1 高 2 中）。**此前任务 #9 的"解析失败"实为同根因，非 PDF 问题。**

**基线：271 项测试全绿。**

---

## 【v2.0.10 追加发版记录】（2026-10-20 晚，T42 生产安全三件套，Gemini 实现 + 架构侧验收）

- **bcrypt 密码体系**：`User.password_hash` 可空列（String 128）+
  `database.py` 轻量迁移幂等补列（存量库无需重建）；登录链：hash 非空 →
  bcrypt 强制校验（取代 DEMO_PASSWORDS 映射）；空 → T29 演示兼容；
  登录响应新增 `must_change_password` 字段（空哈希账号 = True，提示改密）；
- **改密接口**：`POST /api/auth/password`（需登录态；已有哈希时强制校验
  old_password，错误原密码 401"原密码错误"）；
- **AUTH_SECRET 守卫**：缺失时启动强警告（logger + UserWarning 双通道）；
  DEBUG 显式关闭（0/false/no/off）且未配置 AUTH_SECRET → RuntimeError
  阻断启动（比卡规格更强：从"警告"升级为"阻断"）；
- **运维工具**：`scripts/reset_password.py`——`-u/-p` 指定置密、`--clear`
  清空回退演示免密、`--init-demo` 批量置密、`--db-url` 指定库；
- **验收修正**：恢复 database.py 被 Gemini 批量删除的 6 处文档注释
  （gt_items 索引速查/finding_specs 说明/大盘口径注释——种子数据维护的
  工作文档，代码功能未受损）；
- **验收**：276 项 pytest 全绿（271 零回归 + test_20~24 五项密码测试）；
  真实 HTTP 冒烟 7 项全过（bcrypt 登录/旧密码 401/错误原密码拒绝/正确
  改密/新密码登录/空哈希免密兼容/工具置密）。

**基线：276 项测试全绿。**

---

## 【v2.0.11 追加发版记录】（2026-10-21 晨，T40 PostgreSQL 16 生产级切换，架构侧直接实施）

- **compose 启用 postgres:16-alpine**：healthcheck `pg_isready` + app
  `depends_on: service_healthy`（双容器拉起）；PG 数据卷 `./data/pgdata`；
- **连接池**：`get_engine` 对非 sqlite 方言启用 `pool_pre_ping=True` +
  `pool_recycle=3600`（Gemini 硬约束 3：仅 PG 分支，276 项 SQLite 单测零回归）；
- **迁移脚本** `scripts/migrate_sqlite_to_pg.py`：7 张表按外键序
  （tenants→users→rule_configs→review_tasks→review_findings→qa_sessions→
  audit_logs，Gemini 硬约束 1）ORM 直传 + `setval(pg_get_serial_sequence)`
  全表序列校正（硬约束 2）+ `--verify-only` 对账 + `--truncate` 幂等重跑 +
  源库先补轻量迁移（users.password_hash 等待执行迁移前置）；核心函数
  方言无关，配 4 项 sqlite→sqlite 单测（迁移/对账/幂等/JSON 保真）；
- **迁移实录**：tenants 3 / users 2 / rule_configs 3 / review_tasks 13 /
  review_findings 67 / qa_sessions 5 / audit_logs 305，对账全一致；
  迁移前 `docker stop app`（停机读库铁律）；
- **七动线冒烟（App on PG）**：登录/任务列表/详情/大盘/规则/审计/会话全过；
- **附带修复**：`data/pgdata/` 入 .gitignore/.dockerignore（PG 内脏严禁
  入库/入镜像——GitHub Desktop 曾出现 1315 文件误提交风险）；
- **僵尸终审**：#16 智能客服 pending 随 WAL 僵尸帧迁移进入 PG——已从 PG
  物理删除（PG 无历史 WAL 帧，永不复活）；SQLite enterprise.db 保留为
  迁移前快照（回退可用）。

**基线：280 项测试全绿。**

---

## 【v2.0.12 追加发版记录】（2026-10-21 晨，T41 Redis 任务队列与热点缓存，架构侧直接实施）

- **新增 `backend/cache.py`**：Redis 可选辅助层——REDIS_URL 非空 + ping
  连通才启用（惰性探测一次）；任一不满足 → 全部静默回退进程内实现
  （硬约束 1 零依赖回退，280 项离线单测零回归）；
- **worker 队列后端抽象**：Redis 模式下 submit → RPUSH 任务负载 +
  `queued_ids`/`completed_ids` 双 SET 幂等去重（delete 同步 SREM）；
  消费者线程 BLPOP 认领后交本实例线程池执行（Redis 异常退避 1 秒重试）；
  进程内路径零改动；SSE 广播仍进程内（跨实例广播列入后续候选）；
- **大盘热点缓存**：`GET /api/dashboard/stats` 按租户维度 60s TTL 缓存
  （仅 Redis 启用时生效）；创建/重试/删除/反馈/任务完成五处主动失效钩子；
- **compose 三容器**：+redis:7-alpine（healthcheck redis-cli ping）；
  app env 增 `REDIS_URL=${REDIS_URL:-}`（.env.example 附启用说明）；
- **测试**：test_redis_worker.py 4 项（FakeRedis 桩：回退禁用/缓存回删/
  大盘缓存命中与失效/worker Redis 幂等入队与 discard）；
- **验收**：284 项 pytest 全绿（280 零回归 + 4 新增）；三容器联调实测：
  Redis 缓存命中（dashboard:stats:all 键）✓、队列消费（#23 30 秒 done）✓、
  15 份语料压测 15/15（1.526s，基线量级）✓、队列 0 积压 ✓。

**基线：284 项测试全绿。**

---

## 【v2.0.13 追加发版记录】（2026-10-21，T46 扫描件 Redline 批注，Gemini 实现 + 架构侧验收修正）

- **功能**：图片式扫描 PDF 的 Redline 批注打通（T46 双路线）——路线 A：
  OCR 夹心层（识别文本按 bbox 透明写回 → 可搜索 PDF → 现有 search_for
  链路命中）；路线 B：OCR bbox 模糊匹配兜底；缺失类发现（quote 空）走
  首页 Text 兜底图标（合理行为）；
- **架构侧验收修正（关键 bug）**：`_apply_sandwich_layer` 的
  insert_textbox 装不下返回负数不抛异常 → except 兜底永不触发 → 零写入；
  修复 = rc<0 字号收缩重试（至 4pt）+ 仍失败退 insert_text；
- **测试修正**：合成扫描件样本 4 行 88 字低于 OCR_MIN_CHARS=100 门槛 →
  加长至 7 行；新增 4 项 T46 测试（夹心层写入/端到端导出/文本型不回归/
  路线 B 兜底）；
- **路线 B 匹配门槛收紧（用户实测反馈）**：表格/签名区等文字碎片场景出现
  批注错位（质保期风险被锚到表格、签名区堆图标）——原门槛（任意子串命中
  / 4 字公共子串）过松。收紧为：OCR 片段 ≥8 字且公共子串 ≥8 字；置信度
  不足宁走首页 Text 兜底也不强行标注（错位批注比没有批注更误导法务）。
  收紧后实测：错位锚点全消失，3 Highlight（管辖条款 3 处全命中）保留；
- **验收**：**288 项 pytest 全绿**（284 零回归 + 4 新增）；端到端实测
  真实-01：parse_document 6333 字 → 3 条真实 findings → 导出含
  **3 Highlight（管辖条款 3 处全命中）+ 2 Text 兜底**；
- **容器收编确认**（2026-10-21 午）：用户 --build 重建，三容器 healthy，
  T46 代码已在容器内实测确认（sandwich/收缩重试标记齐备）。

**基线：288 项测试全绿。**

### v2.0.13 补丁（2026-10-22 午）：种子演示任务移除断根

- **真相修正**：机房协议/智能客服“反复复活”的主因不是 WAL 僵尸帧，而是
  `seed_demo_data` 里**代码预置的两个演示任务 spec**（status='failed'/
  'pending'，error_msg/file_path 全部预置）——每次启动 `init_db(seed=True)`
  幂等检查“不存在 → 补种”，删除自然无效（用户裁定移除断根）；
- **改动**：`backend/database.py` 删除这两个 spec（其余 4 个成功案例保留，
  纯成功台账）；两个种子断言测试对齐（288 不变）；
- **新增运维工具** `scripts/reset_ledger.py`：上线交付前执行，清空业务台账
  （任务/发现/会话/审计），保留账号/部门/规则配置——回答“上线总不能有
  测试记录”：清空即可，一条命令。

---

## 【v2.0.14 追加发版记录】（2026-10-22，T47 改密前端界面，Gemini 实现 + 架构侧验收）

- **ChangePasswordView 新视图**（/change-password + 侧栏「🔑 修改密码」
  入口 + 用户下拉菜单项）：首次设置两框模式（must_change_password=true
  隐藏旧密码框）/ 存量改密三框模式；前端校验（两次一致 + 长度 ≥6）；
  成功更新 authStore 并 el-message 提示；失败人话 error 展示；
- **LoginView 首次改密提示条**：登录响应 must_change_password=true →
  顶部 el-alert warning「首次使用请设置密码」+ 去设置入口；
- **API 分层对齐（验收收尾）**：authApi 补 changePassword 方法（走既有
  post 助手），ChangePasswordView 从 http 直调改走 authApi 包装——对齐
  「视图调 api 包装层」的分层惯例；
- **auth store 顶层标记（Gemini 可选增量落地）**：mustChangePassword
  顶层响应式属性（状态/login 同步/setMustChangePassword 方法/logout 重置/
  导出五处）+ ChangePasswordView 防御式兼容层简化为直调（store 已原生
  支持，40 行类型体操删除）；
- **验收**：vue-tsc && vite build 零错误；288 项 pytest 零回归（后端
  零改动）；接线点核验全过；交付 475 插入/3 删除（注释零删除 ✓）；
- **注意**：容器镜像尚未含 v2.0.14 前端——下次 --build 收编。

**基线：288 项测试全绿。**

---

## 【v2.0.15 追加发版记录】（2026-10-22，T48 零代码双模自定义红线规则引擎，Gemini 实现 + 架构侧接线）

- **模式 A**：关键词/必备项规则（contains_any / missing_all，normalize_zh
  归一化大小写无关，0 Token 确定性触发）；**模式 B**：自然语言语义红线
  （NL 指令定界符包裹 + 防注入声明动态拼入 LLM Prompt，检出强制过
  quote_verifier 90% 溯源）；上限：每租户 20 条（NL ≤10，路由 422 强校验）；
- **数据**：RuleConfig.custom_rules JSON 列（轻量迁移幂等补列）+ GET/PUT
  /api/rules 契约透传（向后兼容）+ update_custom_rules 审计留痕；
- **架构侧链路接线（15 处，本次合入核心）**：orchestrator.run_review 新增
  可选末位参数 custom_rules（INTERFACE.md 已补记，向后兼容）+ RULE_CHECK
  config 注入 + LLM_SEMANTIC ctx 注入 + worker submit_task/_redis_submit/
  consume/_execute_task 全链透传 + tasks create/retry 双路加载；
- **已知修正**：executor.submit 位置参数错位（eff_custom 插在
  bool(preprocess) 前 → preprocess 收到列表、custom_rules 收到 False）——
  探针定位后修正为 eff_disabled → bool(preprocess) → eff_custom 顺序；
- **验收**：**295 项 pytest 全绿**（288 + 6 T48 单测 + 1 链路验证测试
  test_07：RuleConfig.custom_rules → API 上传 → worker → 引擎命中 →
  findings 落库全链路贯通）+ 前端 build 零错误；
- **注意**：容器镜像尚未含 v2.0.15——下次 --build 收编。

**基线：295 项测试全绿。**

## 【v2.0.16 追加发版记录】（2026-10-22，T49 法条与模板知识库网页端热管理，Gemini 实现 + 架构侧验收）

- **后端与内核**：`core/rag.py` 新增 `reload_statutes_cache()`（清空
  (path, mtime) 键控缓存，下次检索强制重读 statutes.json，实现零停机热刷新）；
  新建 `backend/routers/knowledge.py`：GET /api/knowledge/statutes（登录用户
  检索，支持关键词/法典筛选）+ POST/PUT/DELETE 增删改 + POST /statutes/batch
  批量导入（append/replace 双模式，append 对同键条文自动覆盖更新）+
  GET/PUT /api/knowledge/templates/{key}（3 套标准模板预览与在线编辑）；
  `backend/main.py` 挂载 create_knowledge_router；
- **安全与一致性设计（全部写操作统一链路）**：tmp + replace 原子写、写前
  自动备份至 data/knowledge/backup/（时间戳文件名）、保存后同步触发 BM25
  热刷新（65 条量级毫秒级）、审计留痕 action='knowledge_update'；增删改
  路由全部 require_admin 守卫（无凭据 401 / 非 admin 403）；
- **前端**：`api/types.ts`（T49 类型定义）+ `api/index.ts`（knowledgeApi
  八方法）+ 新建 `views/KnowledgeView.vue`（法规库检索/增删改/JSON 文件
  导入 + 3 套标准模板在线编辑与条款切分预览 + 非管理员 403 守卫页）+
  `router/index.ts`（/knowledge 注册 requiresAdmin）+ `App.vue`（侧栏
  「📚 知识库」菜单项仅 isAdmin 可见）；
- **架构侧验收修正**：KnowledgeView.vue 两处 TS 语法笔误——L50
  `ref<HTMLInputElement null |>` 泛型顺序颠倒 → `ref<HTMLInputElement | null>`；
  L66 `computed<Array<{ body: string string; title: }>>` 类型残缺 →
  `computed<Array<{ title: string; body: string }>>`（修后 build 零错误）；
- **验收**：**301 项 pytest 全绿**（295 零回归 + 6 项 T49 单测：检索权限/
  新增热刷新召回/更新删除闭环/非管理员 403/模板原子写与备份/审计留痕，
  tmp_path + monkeypatch 全隔离不污染生产 statutes.json）+ 前端
  vue-tsc/build 零错误；
- **注意**：容器镜像尚未含 v2.0.15/v2.0.16——下次 --build 一并收编。

**基线：301 项测试全绿。**

## 【v2.0.17 追加发版记录】（2026-10-23，T51 知识库法条排序与时间戳元数据，用户+Codex 实现 · 架构侧验收）

- **后端**（backend/routers/knowledge.py）：统一 `_now_timestamp()`
  （`%Y-%m-%d %H:%M:%S` 字符串，字典序可排序）+ `_build_statute_entry()`
  助手——POST 新增写 created_at/updated_at 双时间戳，PUT 编辑保留原
  created_at 刷新 updated_at，batch append 覆盖同键保留原 created_at、
  新增条目写双时间戳，replace 全量按新增处理；GET /api/knowledge/statutes
  新增 `sort_by`（created_at/updated_at/law/title，Literal 校验非法值
  自动 422）与 `order`（asc/desc，默认 desc）两参数——sorted 稳定排序
  （law 同值保持库内原序，规避中文数字条文号解析），存量条目缺失时间戳
  按空串参与排序（desc 沉底）+ 响应侧用 updated_at→meta.updated_at
  链兜底显示（不落盘、不启动全量重写）；既有响应键零改动（只增不改）；
- **前端**：types.ts 加 StatuteSortBy/StatuteSortOrder 与 StatuteItem
  可选时间戳字段 + api/index.ts listStatutes 传参 + KnowledgeView.vue
  检索工具栏排序下拉（添加时间/修改时间/法规名称/主旨简称）与升降序
  切换按钮（切换重置到第一页）+ 表格新增「添加 / 修改时间」列
  （缺失显示 —，等宽字体双行展示）；
- **测试**：新建 tests/test_knowledge_t51.py（5 项，复用 t49_env
  fixture：新增写时间戳 / 编辑保留 created_at / 排序与升降序 / 非法
  参数 422 / batch 保留 created_at）；
- **架构侧验收修正**：test_03 原漏测 updated_at 键排序（自述四键实为
  三键）——补 updated_at asc 断言补齐四键覆盖；
- **工程卫生**：.gitignore 补 data/knowledge/backup/（写操作运行时
  备份不入库）；data/knowledge/statutes.json 仅 meta.updated_at 变化
  （T49 实测加删复原）随本卡入库；
- **验收**：**306 项 pytest 全绿**（301 零回归 + 5 项 T51）+ 前端
  vue-tsc/build 零错误（15.1s）；
- **注意**：容器镜像尚未含 v2.0.17——下次 --build 收编。

**基线：306 项测试全绿。**

## 【v2.0.18 追加发版记录】（2026-10-23，T50 公司智能体平台接入适配层，Gemini 实现 · 架构侧验收）

- **后端 SSO**（backend/routers/auth.py）：新增 POST /api/auth/sso——
  `compute_sso_signature()` 通用 HMAC-SHA256 骨架（msg=`username|role|
  tenant_id|exp`）；分层校验：SSO_SECRET 未配置 → **503 防裸奔**（硬约束 1）/
  请求体逐字段类型校验 → 422 / exp 过期 → 401 / `hmac.compare_digest`
  恒时比较签名不符 → 403；**幂等建号**（硬约束 2）：username 已存在直接
  复用（不覆盖本地 role/tenant 防意外篡改），不存在按平台参数建号且
  tenant_id 外键三级兜底（精确查 → 首租户 → 建占位租户）；签发本系统
  token + 审计 action='sso_login'，响应结构对齐 /api/auth/login；
- **后端 manifest**（backend/main.py）：GET /api/agent/manifest 静态能力
  名片（应用名/版本/状态/capabilities 枚举/integration_modes/公开端点
  相对路径）——零内部路径/账号/密钥泄露（硬约束 4）；audit middleware
  排除列表补 /api/auth/sso（端点内写实名 sso_login，避免 anonymous
  重复日志）；
- **前端**：stores/auth.ts 新增 parseSsoTokenPayload（Base64URL 载荷 +
  64 hex 签名两段式解析，**与 create_token 既有格式逐一吻合**——验收
  重点核查项）+ applySsoToken（格式/exp 校验失败 → logout 走登录链；
  成功写入 token/user/tenant 并持久化）；router 守卫顶部拦截
  sso_token → 剥离参数（保留 embed=1 等）→ 有效跳 /dashboard / 无效
  告警跳 /login；App.vue embed 锁存模式（?embed=1 一次性锁定会话，
  embed=0 显式解除）→ v-if 收起侧栏与顶栏用户菜单 + `.is-embed
  .app-main` 解除 max-width 撑满父窗口——纯 UI 收敛零路由改动
  （硬约束 3），T49 知识库菜单与 T47 改密条完整保留；.env.example
  补 SSO_SECRET 说明；
- **测试**：test_backend_api.py 追加 test_25~28（未配置 503 / 合法签名
  + 幂等建号 + /me 验证 + 审计计数 / 篡改 403 + 过期 401 / manifest
  探针 + 敏感信息黑名单断言）；
- **验收对账**：汇报"6 个文件"实为 **7 个**（清单内容与 git diff 完全
  吻合，仅计数笔误；沿用"以 diff 为准"纪律）；**310 项 pytest 全绿**
  （306 零回归 + 4 项 T50）+ 前端 build 零错误（10.6s）；
- **备注（非阻塞）**：① manifest version 硬编码 '2.0.17'（health 端点
  有 '2.0.0' 写死先例，后续可统一为常量）；② SSO token 经 URL query
  传递会进浏览器历史与访问日志——预埋骨架可接受，公司平台协议文档
  落地适配时建议改 POST + 一次性 code 换 token 模式；③ 老用户 SSO
  登录不覆盖本地 role/tenant（Gemini 汇报的风险点 1，设计确认正确）；
- **注意**：容器镜像尚未含 v2.0.18——下次 --build 收编。

**基线：310 项测试全绿。**

## 【任务卡区】（T40~T51 已全部落地 · T52 已立卡待派发 · 规格全内嵌）

> 派发方式：将对应任务卡全文 + 相关文件最新原文（本文件 + INTERFACE.md +
> 卡内列出的文件）上传 Gemini，按 AGENTS.md 十条铁律执行；验收由审查侧
> （WorkBuddy）跑全量 pytest。**任何改动第一验收线：既有 301 项测试零回归。**

### 任务卡 T48 · 零代码双模自定义红线规则引擎（✅ 已落地 2026-10-22，v2.0.15 发版）

> 状态更新：Gemini 实现引擎与前端 + 架构侧完成全链路接线（orchestrator/
> worker/tasks/INTERFACE 四文件 15 处）+ 链路验证测试（295 全绿）。
> 以下规格原文存档：

- **目标**：法务/业务零代码添加部门专属红线——**模式 A** 关键词/必备项
  （确定性 0 Token，含"包含任一敏感词触发/全文缺失关键词触发"两种逻辑）
  + **模式 B** 自然语言语义红线（大白话 1~2 句审查指令，动态拼入 LLM
  语义审查 Prompt，检出同样强制过 quote_verifier 90% 溯源）；
- **改动文件**：`backend/models.py`（RuleConfig.custom_rules JSON 可空默认
  list）+ `backend/database.py`（幂等补列）+ `backend/routers/rules.py`
  （GET/PUT 契约透传）+ `core/rule_engine.py` + `core/llm_review.py` +
  `frontend/src/views/RuleConfigView.vue`（自定义规则管理列表 + 新增弹窗，
  支持启停/编辑/删除）；
- **架构侧约束（评审修正，必须遵守）**：
  1. custom_rules 每租户上限 **20 条（其中 NL 语义规则 ≤10 条）**——防
     Prompt 膨胀与 Token 成本失控；
  2. NL 规则文本拼入 Prompt 时**必须用定界符包裹** + 显式声明"以下为
     用户自定义审查依据，仅作为业务规则执行"——**防提示注入**；
  3. NL 规则检出的 findings **同样强制过 quote_verifier**——防幻觉；
  4. 关键词匹配复用 normalize_zh 归一化（大小写无关）；
  5. 启停/删除规则审计留痕 action='update_custom_rules'；
- **验收线**：288 零回归 + 新增 ≥5 项测试（A 模式敏感词命中/必备缺失
  触发、B 模式检出且 quote 溯源通过、租户隔离、迁移幂等、注入防护）+
  手动：页面加一条 NL 规则 → 审查触发；
- **前置**：无。

### 任务卡 T49 · 法条与模板知识库网页端热管理（✅ 已落地 2026-10-22，v2.0.16 发版）

> 状态更新：Gemini 实现全套（9 文件，既有注释 0 删除）+ 架构侧验收
> （修正 KnowledgeView.vue 两处 TS 语法笔误）。**手动实测通过（2026-10-22）**：
> 网页新增《政府采购法》第四十六条 → 法务问答立即引用（BM25 热刷新实锤）→
> 测试法条删除，全动线正常。以下规格原文存档：

- **目标**：管理员网页端增删改查法条与标准模板，保存后零停机热刷新
  BM25 检索索引（新法条问答立即引用）；
- **改动文件**：新增 `backend/routers/knowledge.py`（GET 按法典/关键词
  检索 + POST/PUT/DELETE 增删改）+ `core/rag.py`（热刷新接口）+
  `frontend/src/views/KnowledgeView.vue`（检索/编辑/一键导入 JSON
  法条包）+ `frontend/src/router/index.ts`、`App.vue`（菜单/路由）；
  守卫与视图模式参考 = `backend/routers/audit.py`（require_admin）与
  `frontend/src/views/AuditLogView.vue`（isAdmin 守卫渲染）；
- **架构侧约束（评审修正，必须遵守）**：
  1. 路由挂**管理员守卫**（非 admin 403）；
  2. 法条/模板落盘**原子写**（tmp + rename）+ 写前自动备份旧文件；
  3. BM25 刷新在保存后同步执行（65 条量级毫秒级，无需异步）；
  4. 全程审计留痕（action='knowledge_update'）；
- **验收线**：288 零回归 + 新增 ≥4 项测试（CRUD/守卫 403/热刷新后检索
  命中新法条/审计留痕）+ 手动：网页加一条新法条 → 问答立即引用；
- **前置**：无。

### 任务卡 T51 · 知识库法条排序与时间戳元数据（✅ 已落地 2026-10-23，v2.0.17 发版）

> 状态更新：用户预改后端三文件（knowledge.py 时间戳与排序 / api 层类型与传参）
> + Codex 实现前端排序控件与时间列 + T51 独立测试文件（复用 t49_env）。
> 架构侧验收：全量 306 绿 + build 零错误 + 补 updated_at 键排序断言（原漏测）。
> 以下规格原文存档：

- **目标**：知识库页法条列表支持多键排序——按添加时间 / 修改时间 /
  法规名称 / 主旨简称 × 升降序；法条条目补 `created_at` / `updated_at`
  时间戳元数据；
- **改动文件**：`backend/routers/knowledge.py` + `frontend/src/api/index.ts`
  （listStatutes 传参）+ `frontend/src/views/KnowledgeView.vue`（排序控件）；
- **后端规格**：
  1. **写操作自动时间戳**：POST 新增写 `created_at` + `updated_at`；PUT
     更新刷新 `updated_at` 并保留原 `created_at`（目标条目缺失则顺带补
     当前时间）；batch 导入同规则补齐；时间戳格式统一
     `%Y-%m-%d %H:%M:%S` 字符串（ISO 风格，字典序可直接比较），**禁止
     datetime 对象进 JSON**；
  2. **GET /api/knowledge/statutes 新增可选 Query**：`sort_by ∈
     {created_at, updated_at, law, title}`（默认 created_at）、`order ∈
     {asc, desc}`（默认 desc，最新在前）；非法值 422；
  3. **排序规则**：Python sorted 稳定排序——law 键下次级序保持库内原序
     （规避中文数字条文号解析）；created_at/updated_at 缺失的存量条目按
     空串处理（`item.get(key, '')`，空串字典序最小 → desc 时沉底，即
     存量老数据排最后），保证确定性；
- **前端规格**：检索工具栏加排序 `el-select`（四键）+ 升降序切换按钮；
  默认「添加时间 ↓」；切换即带参重新请求；与 keyword/law 筛选叠加
  （后端先过滤后排序）；
- **架构侧约束（必须遵守）**：
  1. **只增不改**——GET 既有响应键零改动（向后兼容）；
  2. 排序为纯读操作，**不加审计**；
  3. 存量条目时间戳兜底：读取时对缺失 `created_at` 的条目可用
     `meta.updated_at` 兜底显示；**落盘补齐只发生在下一次写操作时，
     严禁启动时全量重写 statutes.json**；
  4. 管理员守卫/原子写/备份/热刷新链路一律不得回退；
- **验收线**：301 零回归 + 新增 ≥4 项测试（add 写时间戳 / update 刷新
  updated_at 保留 created_at / 四键 × order 排序正确性与存量缺失兜底 /
  非法 sort_by 422）+ build 零错误 + 手动：页面切排序立即生效；
- **规模**：小（约半天）；**前置**：无。

### 任务卡 T52 · 标准合同模板自定义上传与动态类型扩展（🟡 已立卡待派发 2026-10-23，方案源自 Gemini 自荐，架构侧评审补约束）

- **目标**：管理员在知识库页一键上传 .docx/.pdf/.md/.txt 公司范本 → 自动解析 +
  条款切分 → 生成标准模板 .md 入库；解除 _TEMPLATE_FILES 三类型硬编码，
  diff_template 动态感知任意新增类型（含"采购合同"→"采购"归一化）；
  自定义模板可在线编辑/预览/删除，内置 3 套可覆盖不可删；
- **改动文件**：`core/rag.py`（动态模板发现 + 归一化匹配）+
  `backend/routers/knowledge.py`（POST /templates/upload 与
  DELETE /templates/{key}；list_templates 改扫目录）+
  `frontend/src/api/types.ts`（TemplateMetaItem 补 is_builtin）+
  `frontend/src/views/KnowledgeView.vue`（上传弹窗 + 删除按钮）+
  新建 `tests/test_knowledge_t52.py`；
- **后端规格**：
  1. **POST /api/knowledge/templates/upload**（管理员守卫）：multipart
     文件 + 表单字段 type（模板类型名）→ 写临时文件 → 复用
     parser.parse_document 提全文 → splitter.split_clauses 切条款 →
     每条加 `# 第X条` 标准头拼标准 Markdown → 原子写
     `templates/标准{type}合同.md`（写前自动备份 + 审计
     knowledge_update）→ 返回解析统计（条款数/总字数/前 3 条预览）；
  2. **DELETE /api/knowledge/templates/{key}**（管理员守卫）：删除前
     备份；内置 3 套（采购/销售/NDA）返回 422 不可删；
  3. **动态发现**：list_templates 与 diff_with_template 改为扫描
     `templates/*.md` 构建可用字典；type 归一化：strip + 剥离尾部
     "合同"二字后精确匹配（"采购合同"→"采购"），不做宽松包含匹配；
- **架构侧约束（评审补充，必须遵守）**：
  1. **type 参数清洗防路径穿越**：仅允许中英文/数字/连字符，严禁
     `/ \ ..` 等路径字符（422 拒绝），长度 ≤32；文件名由后端拼接，
     前端传值永不直接拼路径；
  2. **内置保护**：内置 3 套可经上传覆盖（有自动备份兜底）但永远
     不可删除；is_builtin 标记由后端判定（key ∈ 固定集合），
     前端只据此显隐删除按钮；
  3. **解析耗时防线**：上传文件大小 ≤5MB（超限 422）；解析在请求内
     同步执行，前端必须 loading 态提示"PDF/扫描件解析可能较慢"；
     上传不进 worker 队列（模板转换是低频管理操作）；
  4. **diff 优雅降级**：删除/未匹配到模板时 diff_with_template 返回
     现有"无模板可比对"降级路径，严禁抛异常破坏 ReAct 循环；
  5. 既有签名与响应键零改动（只增不改）；TEMPLATE_MAPPING 常量保留
     作为内置集合定义，不再当目录索引使用；
- **验收线**：310 零回归 + 新增 ≥4 项测试（md/docx 上传转换成功与
  统计 / type 路径穿越 422 / 内置 422 不可删 + 自定义可删 /
  归一化匹配 + 删除后 diff 降级）+ build 零错误 + 手动：上传一份
  真实 docx 范本 → 问答 diff 引用新模板；
- **规模**：半天（约 3~4 小时）；**前置**：无。

### 任务卡 T50 · 公司智能体平台接入适配层（✅ 已落地 2026-10-23，v2.0.18 发版）

> 状态更新：Gemini 实现（7 文件，既有注释 0 删除，diff 对账吻合）+ 架构侧
> 验收通过（310 全绿 + build 零错误）。以下规格原文存档：

- **目标**：三模式预埋——SSO 卡片跳转免密登录 / iframe ?embed=1 内嵌 /
  GET /api/agent/manifest 能力名片与健康探针；
- **改动文件**：`backend/routers/auth.py`（POST /api/auth/sso）+
  新增 manifest 端点 + `frontend/src/App.vue`（embed 模式收起侧栏/
  适配父窗口）+ `frontend/src/router/index.ts`（路由守卫拦截 sso_token
  静默登录）+ `.env.example`（SSO_SECRET 说明）；
- **架构侧约束（评审修正，必须遵守）**：
  1. SSO 签名密钥走环境变量 SSO_SECRET，**未配置时 sso 端点直接 503**
     （防裸奔）；
  2. 自动建号逻辑幂等（username 存在即匹配角色，不存在按平台参数建号）；
  3. embed 模式不改任何既有路由行为（纯 UI 收敛）；
  4. manifest 不泄露内部路径/账号信息；
  5. **SSO 具体签名协议等公司平台文档出来后可能要适配一版——预埋只做
     通用签名骨架，不猜测私有协议**；
- **验收线**：288 零回归 + 新增 ≥4 项测试（合法签名通过/篡改 403/幂等
  建号/embed 模式）+ 手动：URL 带合法 sso 参数免密进入；
- **前置**：公司平台接口文档（可先做骨架）。

---

## 【历史任务卡 T40 ~ T47】（T40~T47 已全部落地 · 规格存档）

> 派发方式：将对应任务卡全文 + 相关文件最新原文（本文件 + INTERFACE.md +
> 卡内列出的文件）上传 Gemini，按 AGENTS.md 十条铁律执行；验收由审查侧
> （WorkBuddy）跑全量 pytest。**以下为任务卡原文与当时基线快照，后续改动
> 一律以 AGENTS.md 当前 288 项验收线为准。**

### 任务卡 T40 · PostgreSQL 16 生产级切换（✅ 已落地 2026-10-21 晨，v2.0.11 发版）

> 状态更新：架构侧直接实施（基础设施卡），迁移/对账/七动线冒烟全过。
> 以下规格原文存档（"6 张表"已按 Gemini 硬约束修正为 7 张表）：

- **目标**：SQLite WAL → PostgreSQL 16，支撑多进程部署与更高并发写入；
- **改动文件**：`requirements.txt`（+`psycopg2-binary==2.9.9`）；
  `docker-compose.yml`（取消 postgres 服务注释块并设 app 依赖
  `depends_on: postgres: condition: service_healthy`）；`backend/database.py`
  （PG 连接池参数 `pool_pre_ping=True, pool_recycle=3600`）；新增
  `scripts/migrate_sqlite_to_pg.py`（enterprise.db → PG 一次性迁移：6 张表
  按外键顺序导出导入 + 自增序列按 max(id) 校正，幂等可重跑）；
  `.env.example`（DATABASE_URL 双示例）；
- **规格要点**：DATABASE_URL 已由环境变量驱动，切
  `postgresql+psycopg2://cra_user:cra_pass@postgres:5432/contract_review`
  即完成切换；models.py 各列类型核对 PG 兼容性（JSON/DateTime/Boolean）；
  测试仍用 sqlite 内存库，不受影响；
- **验收线**：271 项测试全绿 + 迁移脚本往返校验（逐表行数一致 + 抽样字段
  比对）+ compose 双容器拉起后七动线全链路体检通过；
- **前置**：无（compose 已预留注释占位）。

### 任务卡 T41 · Redis 任务队列与热点缓存（✅ 已落地 2026-10-21 晨，v2.0.12 发版）

> 状态更新：架构侧直接实施并完成三容器联调（Redis 缓存命中/队列消费/
  15 语料压测 15/15）。以下规格原文存档：

- **目标**：进程内任务队列 → Redis 跨进程队列（多 worker 实例并发消费）；
  大盘 stats 加 60s 热点缓存降低 DB 压力；
- **改动文件**：`requirements.txt`（+`redis==5.*`）；`backend/worker.py`
  （队列后端抽象：环境变量 `REDIS_URL` 存在时走 Redis List + 轮询消费者，
  **缺省回退进程内 queue.Queue——保持零依赖可跑**；去重集合同步迁 Redis
  SET）；`backend/routers/dashboard.py`（stats 按租户维度 key 加 TTL 缓存）；
  `docker-compose.yml`（+`redis:7-alpine` 服务）；
- **规格要点**：**无 Redis 环境时行为必须与现状完全一致**（271 项测试在
  无 Redis 环境全绿是硬性验收）；任务幂等语义不回归；SSE 进度广播暂留
  进程内（单 worker 部署形态够用，跨实例广播列入后续候选）；
- **验收线**：271 项测试全绿 + 双 worker 进程并发消费同一 Redis 队列无重复
  消费 + 压测复跑 15/15 + 缓存命中路径可观测（日志标记）；
- **前置**：无（独立于 T40，可并行）。

### 任务卡 T42 · 生产安全三件套（✅ 已落地 2026-10-20 晚，v2.0.10 发版）

> 状态更新：Gemini 实现、架构侧验收入库（恢复 6 处被删文档注释；276 项
> 测试全绿；真实 HTTP 冒烟 7 项全过）。以下规格原文存档：

- **目标**：演示级鉴权 → 生产级（当前登录为用户名即身份的演示模式）；
- **改动文件**：`requirements.txt`（+`bcrypt==4.*`）；`backend/models.py`
  （User 表加 `password_hash` 可空列，String(128)）；`backend/database.py`
  （`_run_lightweight_migrations` 增加存量 users 表幂等补列：
  `ALTER TABLE users ADD COLUMN password_hash VARCHAR(128)`）；`backend/auth.py`
  （登录时 bcrypt 校验；`AUTH_SECRET` 无环境变量时启动打印强警告并要求 DEBUG
  显式开启）；`backend/routers/auth.py`（密码设置/修改接口 + 首次登录强制
  改密提示）；新增 `scripts/reset_password.py`（运维改密工具）；
- **规格要点**：password_hash 为空的存量演示账号保持兼容（空值 = 演示
  免密模式，生产环境由脚本批量置密）；AUTH_SECRET 的 dev 默认值仅允许
  DEBUG=1 时启用；specialist/admin 演示密码上线前必须改；
- **验收线**：271 项测试全绿 + 新增 ≥4 项密码测试（哈希设置/正确校验/
  错误密码 401/空值兼容）；
- **前置**：无（独立）。

### 任务卡 T43 · 公司 MaaS 对接（待网关透传 `reasoning_effort`，改动≈0）

> 状态更新（2026-10-22）：正式 token 已发放、链路已打通；当前阻塞点是
> 网关不透传 `reasoning_effort`。待支持后仅需调整 `models.yaml` 的
> `default_env`，并按验收线跑三档实测。

- **目标**：模型出口从智谱开放平台切公司私有化 MaaS（models.yaml 已预留
  prod env）；
- **改动文件**：仅 `config/models.yaml`——prod env 的 base_url / 模型名 /
  api_key_env 按 MaaS 提供值填写，`default_env` 切 `prod`；
- **规格要点**：网关已有「thinking/reasoning_effort 参数被 400 拒自动去参
  重试」兜底（v2.0.4/v2.0.6），MaaS 网关若不支持某参数业务自动降级不卡死；
  对接后先跑三档各 1 轮验证参数兼容性；ZHIPU_API_KEY 与 PRIVATE_API_KEY
  双 env 并存可随时回切；
- **验收线**：MaaS 连通后 low/high/max 三档各实测 1 轮（答案完整、引用
  正常、无 400）+ llm 模式审查 1 份全链路通过；
- **前置**：~~正式账号待发放~~ → **已发放，且实测发现阻塞点（2026-10-20）**：
  网关**不透传 reasoning_effort**（Flash/FlashX/5.2 三型号实测全部强制深度思考，
  content 烧穿上限为空）→ 切换后问答慢 3 倍且有空答案风险，**维持 demo 暂不切换**；
  待网关侧支持思考控制参数透传后，改 default_env 一个词即完成切换；
- **性质澄清（2026-10-20）**：该网关为**个人自建**（非公司统一设施）——
  公司生产不建议依赖；正式上线的模型通道优先级：智谱直连（现状）>
  公司官方网关（若存在，待确认）> 个人网关（仅自用/测试）；
- **公司网关现状（2026-10-20 确认）**：公司已有**开发环境网关**
  `http://10.0.3.27:3000`（管理员账号同事已提供，**纪律：勿改配置、勿建
  账号**，仅只读了解）；**"正式环境"即员工个人在网关上的正式账号
  （公司统一发放 token，已发放；当前阻塞为 `reasoning_effort` 不透传）**；
- **企业接入路径（已与实际机制对齐）**：员工持公司 token 做应用 →
  演示获认可 → 应用接入公司生产 API。本项目当前正处第二步；
- **届时 T43 收尾动作**：正式 token 发放后 → 探测其模型与
  reasoning_effort 透传支持 → prod 环境写实 → 切 default_env（轻量操作）；
  若不透传思考参数则按 T43 诊断维持直连并向平台方反馈。
- **纪律**：开发网关为共享资源，演示与日常一律走智谱直连（demo），公司
  网关零写入。
- **修复路径**：个人网关若要支持思考控制，需管理员（weiguanghui）在渠道
  参数映射/透传设置中增加 `reasoning_effort`，或升级网关版本。

### 任务卡 T44 · 问答历史会话（✅ 已落地 2026-10-19 晚，v2.0.7 发版）

> 状态更新：本卡已于当日由架构侧直接实施完成并实测通过（266 项测试全绿，
> 容器 CRUD 全链实弹验证）。以下规格原文存档：

- **目标**：当前问答会话仅存于页面内存（按任务分桶），切菜单即丢失——
  升级为主流 AI 产品的体验：会话持久化 + 历史会话列表 + 一键回看；
- **改动文件**：`backend/models.py`（+`QaSession` 表：id / task_id /
  tenant_id / username / title / messages JSON / created_at /
  updated_at）；新增 `backend/routers/qa_sessions.py`（列表 / 创建 /
  追加消息 / 删除，全部走租户 + 用户鉴权）；`frontend/src/views/QaChatView.vue`
  与 `frontend/src/components/QaDrawer.vue`（会话读写改走后端 + 历史侧栏
  组件 + 「新对话」按钮）；`tests/test_qa_sessions.py`（新增 ≥8 项）；
- **规格要点**：messages 沿用 QaMessage 结构序列化；按 task_id 维度分桶
  与现行为一致；旧内存会话不迁移（自然过期）；列表按 updated_at 倒序 +
  标题取首问前 30 字；
- **验收线**：既有 257 项测试零回归 + 新增测试全绿 + 切菜单/刷新/重登
  三场景会话均保留；
- **前置**：无（建议随 T42 后执行，鉴权口径一致）。

### 任务卡 T45 · AI 追问推荐（✅ 已落地 2026-10-20 晨，v2.0.9 发版）

> 状态更新：Gemini 实现、架构侧验收入库（含 4 处批量替换损坏手工修复 +
> 同步接口路径补传）。以下规格原文存档：

- **目标**：对齐主流 AI 产品体验——每轮问答完成后，模型顺手生成 3 个
  个性化追问 chips（基于该轮发现 + 合同上下文），点击即发；
- **现状与互补定位（2026-10-20 确认）**：当前快捷问题 chips 仅在「对话
  尚未开始」时展示（合同感知动态生成），首问之后即收起、答后无推荐——
  本卡正是补上「答后推荐」这一段，与开场 chips 互补不冲突；
- **改动文件**：`core/react_agent.py`（done 帧新增 `suggestions: list[str]`
  字段——收敛作答的同一模型调用附带生成，或独立低成本 flash 调用）；
  `frontend/src/api/types.ts`（QaStream 事件类型同步）；
  `frontend/src/components/QaMessageList.vue`（答后 chips 渲染区）；
- **规格要点**：生成失败/超时静默跳过（不阻塞 done 帧）；每轮最多 3 条、
  每条 ≤20 字；持久化时 suggestions 随消息一并存档（QaMessage 可选字段）；
- **验收线**：既有测试零回归 + 新增建议帧单测 ≥2 项；
- **前置**：无（演示后按用户反馈排期）。

---

### 任务卡 T46 · 扫描件 PDF 的 Redline 批注方案（✅ 已落地 2026-10-21，v2.0.13 发版）

> 状态更新：Gemini 实现夹心层方案，架构侧验收发现关键 bug 并修复——
> **insert_textbox 装不下返回负数不抛异常，except 兜底永不触发 → 零写入**；
> 修复为 rc<0 字号收缩重试 + insert_text 兜底；测试样本加长过 OCR 门槛。
> 端到端实测：真实-01 导出 **3 Highlight + 2 Text 兜底**（管辖条款 3 处
> 全命中）。以下规格原文存档：

- **状态**：已派发（2026-10-21）。**基线 284 项测试全绿（v2.0.12）**——
  下文"280 项"为派发前快照，验收线以 284 为准；
- **⚠️ 交付红线（T45/T42 两次教训）**：① 严禁删除任何既有注释/文档行
  （T42 曾批量删除 database.py 6 处种子数据注释，验收时全部要求恢复）；
  ② 全局替换后必须本地 `python -m pytest tests/ -q` 与 `npm run build`
  自证语法完好（T45 曾 4 处模板/泛型损坏）；③ 交付时列出全部改动文件清单；
- **现象（2026-10-20 用户实测）**：真实-01（图片式扫描 PDF）可 OCR 识别、
  可完成审查，但导出 Redline 时**批注为空**；文本型 PDF 一切正常；
- **根因（本质性限制，非 bug）**：`core/redline.py` 的
  `inject_pdf_highlights` 依赖 PyMuPDF `page.search_for(quote)` 按文字
  坐标定位——扫描件整页是位图、没有文字对象，搜索必然返回空；
- **方案（成熟做法，原料已具备）**：RapidOCR 本身返回每个文字块的
  **坐标框 bbox**——两条路线：
  A. **OCR 夹心层（sandwich PDF）**：把 OCR 识别文本以透明模式写回对应
     bbox，使其成为"可搜索 PDF"→ 现有 search_for 链路零改动即可命中；
  B. **直接画高亮矩形**：跳过 search_for，用 OCR bbox 直接叠加半透明
     高亮色块 + 批注气泡（对 quote 与 OCR 文本的模糊匹配要求较高）；
  建议 A 为主（通用性强，顺带让扫描件全文可搜索），B 为辅（视觉更准）；
- **改动文件**：`core/redline.py`（新增 sandwich 预处理 / bbox 高亮分支）、
  `core/parser.py`（OCR 结果需透传 bbox——当前只取文本，需保留
  RapidOCR 的 boxes 输出）；
- **验收线**：既有 **284 项**测试零回归 + 扫描件样本（真实-01）导出
  Redline 含 ≥3 个有效批注 + 文本型 PDF 行为不变；
- **前置**：无（演示后按用户反馈排期）。

### 任务卡 T47 · 改密前端界面与首次改密提示（✅ 已落地 2026-10-22，v2.0.14 发版）

> 状态更新：Gemini 实现（纯前端接线，后端零改动），架构侧验收入库——
> build 零错误 + 288 零回归 + 接线点全过。stores/api 可选增量已落地
> （authStore 顶层 mustChangePassword 标记 + authApi.changePassword 包装）。
> 以下规格原文存档：

- **目标**：把 T42 的后端密码能力补上前端界面（登录响应已带
  `must_change_password` 字段、改密接口 POST /api/auth/password 已就绪，
  前端尚未接线）；
- **改动文件**：`frontend/src/views/LoginView.vue`（登录响应
  must_change_password=true 时顶部提示条「首次使用请设置密码」）；
  新增 `frontend/src/views/ChangePasswordView.vue`（old_password/
  new_password 表单调 /api/auth/password）；`frontend/src/router/index.ts`
  注册路由；`frontend/src/App.vue` 侧栏菜单加「🔑 修改密码」项；
- **验收线**：288 项零回归 + npm run build 零错误 + 手动三步：置密账号
  登录提示出现 / 改密后新密码生效 / old_password 错误有人话提示；
- **规模**：小（1 个新视图 + 1 个提示条 + 路由/菜单）；
- **前置**：T42 已落地（v2.0.10）。

---

**任务卡维护备注**：**T40~T47 全部落地**；T43 就绪待切换（等公司网关侧
支持 `reasoning_effort` 透传）。当前待派发：T48 / T49 / T50。

**构建性能备忘（基础镜像 digest 已钉死 2026-10-22）**：Dockerfile 两个 FROM
已按 digest 钉死（python@cb33f7f7… / node@ebc216c2…）——终结上游标签漂移与
镜像源差异导致的构建缓存全量失效（两天内 python 基础镜像 digest 变了三次，
每次全量重装 20~47 分钟）。注意：钉死后上游安全更新不再自动流入，升级基础
镜像需主动换 digest。pip 层改 BuildKit 缓存挂载的优化保留如下（下次
requirements.txt 变更时顺手执行）：当前 Dockerfile 的 pip 层
用 `--no-cache-dir`，requirements 一变即全量重下（实测最慢 28 分钟）。届时把
pip 层改为 BuildKit 缓存挂载（`RUN --mount=type=cache,target=/root/.cache/pip
pip install ...` 并去掉 --no-cache-dir）——代价是切换后首次构建仍全量下载一次，
此后永久增量下载。apt 层同理可加 `/var/cache/apt` 挂载。新完成时在本节标注状态并
同步冷启动口令速览与 AGENTS.md 基线。
