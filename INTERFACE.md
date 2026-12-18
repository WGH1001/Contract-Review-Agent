# 接口约定（所有任务卡的基准）

> Gemini 只允许实现 `raise NotImplementedError` 的函数体；
> **签名、参数名、返回类型、core/interfaces.py 一律不得修改。**
> 模块内不得 print、不得引入任务卡允许清单之外的第三方库。

## 数据流

```
文件路径 ──parser──> ParsedDoc(text, source_type, pages)
              ──splitter──> [Clause(no, title, start, end)]
              ──rule_engine──> [Finding]                    # 确定性，零token
              ──orchestrator(use_llm=True)──> [Finding]+LLM # W2
              ──> ReviewResult(findings, clauses, stats, trace)
```

## 公共数据类（core/interfaces.py，已定稿）

| 类 | 字段 |
|---|---|
| ParsedDoc | text, source_type('docx'/'pdf'/'txt'), pages |
| Clause | no('第五条'/'段落1'/'首部'), title(≤24字), start, end |
| Finding | rule_id, rule_name, severity('high'/'medium'/'low'), category, legal_basis, clause_no, quote, message, suggestion, pos=-1, verified=True |
| LLMResponse | content, model, prompt_tokens, completion_tokens, cost_estimate |
| ReviewResult | findings, clauses, stats(dict), trace(list[dict]) |

## 模块接口

| 模块 | 函数 | 阶段 |
|---|---|---|
| parser | `parse_document(file_path) -> ParsedDoc` | W1-T1 |
| splitter | `split_clauses(text) -> list[Clause]` | W1-T2 |
| rule_engine | `load_rules(path=None) -> dict` / `run_rules(text, clauses, config) -> list[Finding]` | W1-T3 |
| orchestrator | `run_review(file_path, config_dir=None, use_llm=False) -> ReviewResult` | W1-T4 |
> **T48 增量（2026-10-22）**：新增可选末位参数
> custom_rules: list[dict] = None（部门自定义规则，默认 None 行为不变，向后兼容）。
| llm_gateway | `get_llm_client(env=None) -> LLMClient`; `LLMClient.chat(messages, model_tier, max_tokens=None, reasoning_effort=None) -> LLMResponse`; `total_usage() -> dict` | W1-T5 |
| quote_verifier | `normalize_zh(text) -> str`; `verify_quote(quote, source, threshold=0.90) -> bool` | W1-T6 |

## 全局编码规范

1. 每个文件顶部 `# -*- coding: utf-8 -*-`
2. 异常：库模块只抛不打印；CLI/入口层统一捕获
3. 禁用依赖：langchain / llama-index / transformers 等；白名单 = requirements.txt
4. Python 3.12，类型注解可省略（保持与 stub 一致即可）

---

# V2.0 新增与扩展接口（W5~W8 · 企业级全栈升级）

> 以下签名全部取自 `docs/archive/HANDOVER_V2_ARCHIVE.md` 第四节（当前主文档见 `HANDOVER.md`），**写死不许改**；原 V1.0 签名与 `core/interfaces.py` 保持原样、严禁修改。
> Gemini 只允许实现 `raise NotImplementedError` 的函数体，stub 的 docstring 即规格。
> V2.0 新增依赖白名单（在 requirements.txt 之内）：fastapi, uvicorn, sqlalchemy, pydantic, python-multipart, httpx。

## V2.0 数据流（增量，V1.0 主干不变）

```
文件路径 ──preprocessor(可选, T18 起以 preprocess=True 接线)──> (cleaned_text, meta_info)
        ──parser──> ParsedDoc ──> …（PARSE→SPLIT→LLM_EXTRACT→RULE_CHECK→LLM_SEMANTIC→REPORT 不变）
```

## 模块接口（V2.0 新增）

| 模块 | 函数 / 数据类 | 阶段 |
|---|---|---|
| preprocessor | `strip_announcement_noise(text, enable_ocr=False, ocr_image_path=None) -> tuple[str, dict]` | W5-T14 |
| rag | `search_statutes(query, top_k=3) -> list[dict]` / `diff_with_template(contract_type, clause_text) -> dict` | W5-T15 |
| react_agent | `ReActStep` / `QAResponse`（数据类，定义于本模块）/ `run_legal_qa(question, review_result, contract_text, client=None, max_steps=None, tenant_id='default', reasoning_effort='low', history=None, attachments=None) -> QAResponse`（v2.0.6：reasoning_effort 'low'/'high'/'max' 联动输出预算 4000/6000/12000、工具轮次 2/3/3 与提示词字数口径；max_steps=None 时按档位取值；T82：末尾追加可选 `history=None` 供多轮上下文记忆；T85：末尾追加可选 `attachments=None` 供补充附件沙盒参考，`run_legal_qa_stream(...)` 同参） | W5-T16 / T82 / T85 |
| redline | `inject_word_comments(src_docx_path, findings, out_docx_path=None, author='AI法务初审员') -> bytes` / `inject_pdf_highlights(src_pdf_path, findings, out_pdf_path=None, author='AI法务初审员') -> bytes` | W5-T17 |

## 模块接口（V2.0 兼容扩展——新增默认参数，不传参时行为与 V1.0 完全一致）

| 模块 | 扩展签名 | 阶段 |
|---|---|---|
| orchestrator | `run_review(file_path, config_dir=None, use_llm=False, on_step=None, preprocess=False, tenant_id='default', disabled_rule_ids=None) -> ReviewResult`；回调签名 `on_step(step_name, status, detail, elapsed)`，status 枚举 `'running'|'done'|'skipped'|'failed'` | W5-T18 |
> **T74/T75 增量（2026-11-23 / 2026-12-02）**：`run_review` 末尾新增两个可选参数——
> `client=None`（T74 个人模型 Key 注入，None 回退全局网关）与 `should_cancel=None`
> （T75 协作式中断回调，命中时节点边界抛 `ReviewCancelled`）；不传时行为与旧版完全一致。
> T75 新增端点 `POST /api/tasks/{task_id}/cancel`（仅 pending/running，终态 409）。
> T76 新增端点 `POST /api/tasks/{task_id}/recheck`（仅 done/failed，新建任务行并保留原结果）。
| rule_engine | `run_rules(text, clauses, config=None, contract_type=None, disabled_rule_ids=None) -> list[Finding]`（规则 id 在 disabled_rule_ids 中则跳过） | W5-T18 |
| feedback | `add_feedback(rule_id, clause_text, action, db_path=None, tenant_id='default') -> int`；`apply_feedback(findings, db_path=None, tenant_id='default') -> tuple[list[Finding], list[Finding]]`（全模块函数均扩展 tenant_id 默认参数） | W5-T18 |

## 签名细则（引自 docs/archive/HANDOVER_V2_ARCHIVE.md 第四节，规格全文以该档案及当前 HANDOVER.md 为准）

~~~python
# ── T14 core/preprocessor.py ──────────────────────────────────────────
def strip_announcement_noise(text: str, enable_ocr: bool = False,
                             ocr_image_path: str = None) -> tuple[str, dict]:
    """剥离上市公司公告类 PDF 头尾的非合同正文噪音，可选 OCR 兜底。
    返回 (cleaned_text, meta_info)，meta_info 含 stripped_head_chars /
    stripped_tail_chars / is_announcement / ocr_used 四键。
    约束：标准合同必须零误伤原样返回。
    """

# ── T15 core/rag.py ───────────────────────────────────────────────────
def search_statutes(query: str, top_k: int = 3) -> list[dict]:
    """检索《民法典》及司法解释条文。
    返回: [{'law','article','title','content','score'}]
    """

def diff_with_template(contract_type: str, clause_text: str) -> dict:
    """待审条款 vs 我方标准模板条款比对。
    返回: {'matched_template_clause','similarity','deviations','risk_hint'}
    """

def reload_statutes_cache() -> None:
    """T49 热刷新法规库缓存：清空 (path, mtime) 键控缓存，下次检索强制重读
    statutes.json。知识库写操作保存后同步调用（65 条量级毫秒级，零停机）。"""

# ── T16 core/react_agent.py ───────────────────────────────────────────
@dataclass
class ReActStep:
    step_no: int
    thought: str
    action: str          # 'search_statutes'|'diff_template'|'calc_exposure'|'query_memory'|'finish'
    action_input: dict
    observation: str

@dataclass
class QAResponse:
    answer: str
    citations: list[str]
    steps: list[ReActStep]
    prompt_tokens: int
    completion_tokens: int
    cost_estimate: float

def run_legal_qa(question: str, review_result: ReviewResult, contract_text: str,
                 client=None, max_steps: int = 3, tenant_id: str = 'default') -> QAResponse:
    """受控 ReAct 循环回答法务追问，最多 max_steps 步必定收敛。"""

# ── T17 core/redline.py ───────────────────────────────────────────────
def inject_word_comments(src_docx_path: str, findings: list[Finding],
                         out_docx_path: str = None, author: str = 'AI法务初审员') -> bytes:
    """Word 原生 OOXML 修订批注气泡回写；未命中/全篇缺失类挂载首段全局批注，绝不丢失。"""

def inject_pdf_highlights(src_pdf_path: str, findings: list[Finding],
                          out_pdf_path: str = None, author: str = 'AI法务初审员') -> bytes:
    """PDF 高危红/中危橙/低危黄高亮 + 弹窗批注副本；全文缺失类在首页顶部插入汇总批注。"""

# ── T16 core/tools.py（ReAct 工具层，签名由 T16 任务卡定桩）──────────
TOOL_SPECS: dict   # 工具说明书注册表：name -> {'description', 'params'}，供 react_agent 渲染进系统提示词

def run_tool(tool_name: str, tool_input: dict, tenant_id: str = 'default') -> str:
    """统一分发入口。成功返回 Observation 文本；工具内部失败返回
    '工具调用失败：{原因}'（不中断 ReAct）；tool_name 未知抛 ValueError，
    tool_input 非 dict 抛 TypeError。"""

def tool_search_statutes(query: str, top_k: int = 3) -> str:
    """Tool 1 法规检索（包装 core.rag.search_statutes）。"""

def tool_diff_template(contract_type: str, clause_text: str) -> str:
    """Tool 2 模板比对（包装 core.rag.diff_with_template）。"""

def tool_calc_exposure(contract_amount: float, penalty_pct: float = None,
                       overdue_rate_wanfen: float = None, overdue_days: int = None,
                       payment_days: int = None,
                       annual_capital_cost_pct: float = 8.0) -> str:
    """Tool 3 违约敞口确定性沙盒计算器（纯算术）。
    口径写死：违约金敞口=金额×比例；逾期利息=金额×万分之几/10000×天数；
    账期资金占用=金额×年化/100×天数/365；年化逾期成本率=万分之几/10000×365。"""

def tool_query_memory(rule_id: str = None, keyword: str = None,
                      tenant_id: str = 'default', db_path: str = None) -> str:
    """Tool 4 误报记忆检索（包装 core.feedback；tenant_id 先行占位，
    T18 透传、T19 后扩展历史判例）。"""

# ── T16 core/react_agent.py ───────────────────────────────────────────
# ReActStep / QAResponse 数据类与 run_legal_qa 签名见上方"模块接口（V2.0 新增）"
# 表；规格全文以 docs/archive/HANDOVER_V2_ARCHIVE.md §4.3 与 core/react_agent.py stub docstring 为准。

# ── T19 backend/models.py + backend/database.py（表结构 = §4.7 契约）──
# models.py：6 张 ORM 表字段在 stub 中完整写死（tenants/users/review_tasks/
#            review_findings/rule_configs/audit_logs），Gemini 只实现两个辅助：
def get_default_database_url() -> str:
    """DATABASE_URL 环境变量优先，否则 sqlite:///data/enterprise.db（项目根推导）。"""

def apply_sqlite_pragmas(engine) -> None:
    """仅 sqlite 方言注册 WAL + 外键 PRAGMA（连接池每个新连接生效）。"""

# database.py（函数体由 Gemini 实现，签名定桩）：
def get_engine(database_url: str = None):
    """双驱动 Engine：sqlite 加 check_same_thread=False + PRAGMA；其余原样。"""

def get_session_factory(engine=None):
    """sessionmaker（expire_on_commit=False），engine=None 用默认引擎。"""

def seed_demo_data(session) -> dict:
    """幂等种子：3 租户 + 2 用户（SEED_TENANTS/SEED_USERS 常量）+ 每租户
    RuleConfig（阈值读 rules.yaml meta，disabled_rule_ids=[]）+ ≥6 条演示
    台账（多状态多 mode，findings 从 ground_truth 组装）。返回新建行数统计。"""

def init_db(database_url: str = None, seed: bool = True):
    """create_all 全部 6 表 +（seed=True）写种子，整体幂等，返回 Engine。"""

# ── T20 backend/schemas.py + backend/worker.py（SSE 协议 = §4.6）──────
# schemas.py：TaskProgressMessage 八字段按 §4.6 写死（task_id/status/
#   current_step/step_status/progress/detail/elapsed_sec/error），另有
#   TaskCreateRequest/FindingOut/TaskOut/TaskListResponse/TaskDetailResponse
#   与五组枚举常量，全部在 stub 中完整定桩，T21 路由直接复用。
# worker.py（函数体由 Gemini 实现）：
_step_to_progress(step_name: str, step_status: str) -> int
    """(current_step, step_status) → 0~100 线性映射（完成步+半步折算，REPORT done=100）。"""

class ProgressBroadcaster:
    """线程安全 SSE 事件总线：subscribe(task_id)->Queue / unsubscribe /
    publish(task_id, TaskProgressMessage)（无订阅者仅更新 latest）/ latest(task_id)。"""

class TaskWorker:
    """线程池队列 + 调度 + 持久化 + 广播：
    submit_task(task_id, file_path, mode='rules', tenant_db_id=None,
                tenant_code='default', disabled_rule_ids=None, preprocess=False)
    submit_batch(specs: list[dict]) -> list[int]
    _execute_task(...)  # 线程体：DB running→run_review(on_step→广播+落 current_step)
                        # →findings 经 apply_feedback 分级入库→done/failed
    wait_all(timeout=60) -> bool   # 测试辅助
    shutdown(wait=True)"""

def get_worker(session_factory=None, max_workers: int = 4) -> TaskWorker:
    """模块级单例（FastAPI 多路由共享）；reset_worker() 供测试 teardown。"""

# ── T21 backend/routers/tasks.py + dashboard.py + main.py ─────────────
# 装配模式（工厂 + 依赖注入，测试注入 tmp 隔离库）：
create_tasks_router(session_factory, worker: TaskWorker) -> APIRouter
    # POST   /api/tasks                 单份/批量上传建档入队→list[TaskOut]
    # GET    /api/tasks                 分页列表(tenant/status/keyword)→TaskListResponse
    # GET    /api/tasks/{id}            详情→TaskDetailResponse
    # GET    /api/tasks/{id}/stream     SSE(text/event-stream)：latest补发→
    #                                   q.get循环 yield "data: {...}\n\n"→
    #                                   done/failed 帧后终止；15s 心跳；40 次上限
    # POST   /api/tasks/{id}/findings/{fid}/feedback
    #                                   action='false_positive'/'confirmed'/'reset'；
    #                                   前两者写记忆+改status，reset 仅恢复 active；
    #                                   重算任务三级计数
create_dashboard_router(session_factory) -> APIRouter
    # GET /api/dashboard/stats  24 键大盘聚合（任务状态/成本/耗时/发现分布/
    #                           租户 breakdown/efficiency 人工8分钟每页基准）
create_app(session_factory=None, worker=None, auto_init_db=True) -> FastAPI
    # main.py 工厂：CORS(5173/3000)+lifespan(init_db)+挂 tasks/dashboard+health；
    # 模块级 app = create_app() 供 uvicorn；测试 create_app(tmp, auto_init_db=False)

# ── T22 routers/reports.py + qa.py + rules.py（schemas 追加 6 契约模型）──
# schemas.py T22 追加（已定桩写死）：RuleConfigOut/RuleConfigUpdateRequest/
#   RuleMetaItem/RulesResponse/QARequest/QAResponseOut/AuditLogOut
create_reports_router(session_factory) -> APIRouter
    # GET /api/reports/{id}/docx    report_bytes 重建 ReviewResult 流式导出
    #                               （只含 active/confirmed，V1.0 口径）
    # GET /api/reports/{id}/redline 按源扩展名分派 inject_word_comments/
    #                               inject_pdf_highlights；源不存在 404
    # GET /api/reports/{id}/csv     utf-8-sig 九列明细（含 suppressed 标状态）
create_qa_router(session_factory) -> APIRouter
    # POST /api/qa/ask  QARequest → 重建 ReviewResult + parse 源合同
    #                   → run_legal_qa(client=None) → QAResponseOut；
    #                   源不可读/扫描件 400；网关异常 503
create_rules_router(session_factory) -> APIRouter
    # GET /api/rules?tenant_id=    配置+15条规则清单；无配置行时按
    #                              rules.yaml meta 自愈建行
    # PUT /api/rules               upsert + disabled ids 验证 422 +
    #                              AuditLog('update_rules') 留痕

# ── T23 auth.py（完整定桩）+ routers/auth.py + audit.py + 审计中间件 ──
# backend/auth.py 已由架构侧完整实现（零依赖 HMAC token）：create_token /
#   verify_token / get_optional_user（宽松模式，REQUIRE_AUTH=1 强制）/
#   require_admin / record_audit（失败静默不阻断主流程）
create_auth_router(session_factory) -> APIRouter
    # POST /api/auth/sso   T50：body={username,role,tenant_id,exp,sig} →
    #   SSO_SECRET 未配置 503 / 校验 422 / exp 过期 401 / HMAC-SHA256
    #   恒时比较（compute_sso_signature）不符 403 → 幂等建号 → 签发本系统
    #   token，响应结构对齐 /api/auth/login，审计 action='sso_login'
    # POST /api/auth/login  body={'username'}：用户名即身份（users 无密码
    #   字段，演示模式）→ 404/422 → create_token + AuditLog('login') →
    #   {'token', 'user': {username, display_name, role, tenant_id}}
    # GET  /api/auth/me     Bearer 解析（本端点无/坏 token 一律 401）
create_audit_router(session_factory) -> APIRouter
    # GET /api/audit/logs   require_admin 守卫（401/403）；user_name/action/
    #   tenant_id 过滤 + 分页 → {'total', 'items': [AuditLogOut]}
create_knowledge_router(session_factory) -> APIRouter
    # T49 法条与标准模板知识库热管理（data/knowledge/ 直读写 + BM25 热刷新）：
    # GET    /api/knowledge/statutes          登录检索（keyword/law 筛选 +
    #                                         T51 排序：sort_by=created_at|
    #                                         updated_at|law|title 与 order=
    #                                         asc|desc，非法值 422；条目带
    #                                         created_at/updated_at 元数据）
    # POST   /api/knowledge/statutes          require_admin 新增（422 重键）
    # PUT    /api/knowledge/statutes          require_admin 更新（target_law/
    #                                         target_article 定位原键）
    # DELETE /api/knowledge/statutes          require_admin 删除（query 传 law+article）
    # POST   /api/knowledge/statutes/batch    require_admin 批量导入 append/replace
    # GET    /api/knowledge/templates         模板元信息列表
    # GET    /api/knowledge/templates/{key}   模板 Markdown 源码（key ∈ 采购/销售/NDA）
    # PUT    /api/knowledge/templates/{key}   require_admin 在线更新
    # 全部写操作：tmp+replace 原子写 + 写前备份 data/knowledge/backup/ +
    #   reload_statutes_cache() 同步热刷新 + AuditLog(action='knowledge_update')
# GET /api/agent/manifest  T50：能力名片与健康探针（静态 JSON，零敏感
    #   信息——应用名/版本/status/capabilities/integration_modes/公开端点）
# POST /api/diff/compare      T57：双版本合同条款级比对（登录，0 Token）——
    #   multipart 双源（base_task_id|base_file vs target_task_id|target_file），
    #   全格式解析走 parse_document；临时文件 TemporaryDirectory 即用即毁；
    #   10MB 上限 422；响应 {summary, items(diff_type/diff_ops/暗改雷达),
    #   risk_delta(按对齐映射三态)}；审计 action='contract_diff'
# POST /api/diff/assess       T57：变更条款 AI 利弊评估（登录，flash 档）——
    #   body={changed_items≤15 条总字符≤6000, contract_type?}；
    #   <clause_diff_sandbox> 定界防注入；响应逐条
    #   {verdict: favorable|neutral|trap, 解析, 回击建议}；审计 diff_assess
# GET /api/audit/export.csv    T56：审计日志流式 CSV 导出（管理员）——
    #   筛选复用 /logs 参数 + date_from/date_to（非法 422）；utf-8-sig BOM；
    #   公式注入防护（=+-@ 开头前置制表符）；文件名带时间戳
# POST /api/reports/export-zip T56：报告批量打包 ZIP（登录）——
    #   body={task_ids, formats?[docx|csv|redline]}，上限 50（422）；逐个校验
    #   租户/存在性，
    #   缺失跳过；zipfile 标准库零依赖；全部无效 404
# POST /api/qa/rewrite-clause  T55：风险卡片 AI 重写示范条款（登录）——
    #   body={clause_no,rule_name,suggestion,clause_text,our_side?,task_id?}
    #   clause_text<=8000/suggestion<=1000 超限 422；get_llm_client 与问答
    #   同链路（model_tier=flash，空答案重试一次）；响应={rewritten_clause,
    #   explanation}；LLM 失败 502；审计 action='rewrite_clause'
# GET /api/config/ui       T54：公开运行期 UI 双模开关（无需登录）——
    #   {show_demo_login, show_roadmap, demo_accounts}；SHOW_DEMO_LOGIN /
    #   SHOW_ROADMAP 环境变量缺省 true；关闭时 demo_accounts=[]（前端
    #   bundle 零明文密码）
# main.py 审计 middleware（已写死）：POST/PUT/DELETE /api/* 自动留痕
#   （token 解析身份，无则 anonymous；login 路径除外），失败静默。

# ── T18 兼容扩展（orchestrator / rule_engine / feedback）──────────────
# 完整签名见上表；on_step 回调规格与 SSE 消息协议（4.6）、数据库 6 张表（4.7）
# 以 docs/archive/HANDOVER_V2_ARCHIVE.md 第四节为准（最新表结构见 HANDOVER.md §5.2）。
~~~

## T60 · 用户级模型配置（v2.0.28 追加，既有签名零改动）

```python
# core/llm_gateway.py —— 新增（get_llm_client 既有签名不变）
def build_client_from_user_config(
    base_url: str,
    api_key: str,
    model_flash: str,
    model_flagship: Optional[str] = None,
    supports_reasoning_effort: bool = False,
    pricing: Optional[dict] = None,
) -> 'LLMClient'
    """按用户页面配置构造 LLMClient（T84 统一收口全站 3 处构造与推理参数屏蔽）；
    supports_reasoning_effort=False 时该 client 的 chat/chat_stream 自动屏蔽 reasoning_effort；
    pricing 单位为元 / 百万 Tokens，由 build_user_pricing_map 构造（默认 None 兼容旧调用方）；
    LLMClient 缺省按 /1_000_000 计费，仅 pricing.unit 为 per_1k 时兼容按 /1000 旧口径换算。"""

# backend/utils/crypto.py —— 新增
def encrypt_api_key(plain_key: str, secret: Optional[str] = None) -> str
    """明文 Key → 'v1:' 前缀密文串（AUTH_SECRET 派生主密钥 + 随机 nonce）。"""
def decrypt_api_key(cipher_text: str, secret: Optional[str] = None) -> str
    """密文串 → 明文 Key；格式非法/解密失败抛 ValueError（调用方按无配置回退）。"""
def mask_api_key_last4(plain_key: Optional[str]) -> str
    """脱敏回显：仅保留末 4 位，前置 ****。"""

# backend/routers/model_config.py —— 新增路由工厂
def create_model_config_router(session_factory) -> APIRouter
    """GET/PUT/DELETE /api/model-config/my + POST /api/model-config/test。
    全部端点要求登录（401）；user_id 从 Bearer token sub 反查 users 表；
    PUT 响应与 GET 响应的 api_key 仅回显尾 4 位。"""

# backend/models.py —— 新增 ORM 表
class UserModelConfig(Base)  # 表名 user_model_configs
    """user_id（FK users.id，唯一）/ provider_name / base_url /
    api_key_cipher / model_flash / model_flagship /
    supports_reasoning_effort / enabled / created_at / updated_at。"""
```

## T61 · 自定义红线数值阈值模式（v2.0.29 追加）

```python
# backend/schemas.py —— CustomRuleItem 契约扩展（任务卡授权，向后兼容）
mode: Literal['keyword', 'nl', 'numeric']   # 原 'keyword' | 'nl' 扩展
# numeric 专属字段：
extract_template: Literal['percent', 'amount', 'days', 'custom'] = 'percent'
extract_pattern: str = ''        # 自定义提取正则（≤200 字符，服务端 ReDoS 守卫）
operator: Literal['gt', 'lt', 'gte', 'lte'] = 'gt'
threshold: float = 0.0           # numeric 模式必须 > 0
unit: str = ''                   # 展示用（'%' / '元' / '天'）

# core/rule_engine.py —— run_rules 既有签名不变；新增内部辅助：
def _run_Single_numeric_rule(text, clauses, item, rid, rname, severity,
                             category, legal_basis, keywords, msg_tmpl, sugg_tmpl) -> list[Finding]
    """锚点词定位条款 → 提取数值 → 阈值确定性比较；命中返回 Finding（message 附实际值与阈值）。"""
```
