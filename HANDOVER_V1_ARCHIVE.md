# 项目交接文档（HANDOVER）

> 本文档面向接手本项目的 AI 助手或开发者。读完本文档 + 浏览代码，即可继续开发，无需任何历史对话上下文。
> 生成时间：2026-10-13（持续更新至 2026-10-14）。当前状态：**W1~W4 全部收官——盲测人工复核有效率 94.8%，验收报告与上架材料就绪（docs/），项目达到可演示、可交付、可上架状态**。

---

## 一、这个项目是干什么的

**合同风险审查 Agent**：用户上传一份合同（Word/PDF/TXT），系统输出"风险高亮 + 条款定位 + 修改建议 + 法律依据"的 Word 审查报告。

- **作者**：魏光辉（实习生），公司 3 人 Agent 小组之一（另两人做财务分析、设备维护，与本项目无代码关联）。
- **业务背景**：公司有一个应用商店要卖智能体产品，本项目的商业定位是"法务智能体"产品线的核心模块（对内报价 12 万/年）。目标客户：没有专职法务的中小企业。
- **核心卖点**：数据零依赖（输入 = 一份用户自带的文档，不接数据库、无实施驻场）+ 成本极低（单份 0.0107 元）+ 结果可验证（每条风险附原文溯源）。
- **第一个真实用户**：公司自身（采购/销售部门的日常合同）。

**背景约束**：1 人开发、4 周（2026.10.13 开始，约 150 工时）、禁止"一次 prompt 出结论"的套壳做法、要求完整 Agent harness（编排/规划/工具/记忆/反思/评测）。演示环境用智谱开放平台 API（新注册赠送 2000 万 token），商用形态为私有化部署（网关已做配置级隔离）。

## 二、当前状态（一句话）

**端到端已全链路跑通并实测**：`python run_review.py 某合同.docx --llm` 可对任意 Word/PDF/TXT 合同执行完整审查（解析→切分→合同类型识别→规则路由→15 条红线引擎→大模型语义审查→quote 溯源→合并→Word 报告落盘）。**88 项测试全绿**。核心实测：规则召回 27/27=100%、误报 0（15 份盲测集）；单份成本 0.0107 元（KPI 0.15 元）；**真实合同盲测人工复核有效率 94.8%**（58 条发现，AI 语义层误报率仅 2.3%，详见 docs/验收报告-三板斧.md）。产品形态：CLI + Streamlit 工作台（误报记忆越用越准、人工确认清单）+ Word 报告 + 批量评测脚本，验收与上架材料见 docs/。

## 三、文件结构详解

```
Contract-Review-Agent/
├── HANDOVER.md                  ← 本文档
├── README.md                    ← 项目简介（与本文档部分重叠，以本文档为准）
├── INTERFACE.md                 ← 接口约定（数据类+函数签名+编码规范，所有开发的基准）
├── requirements.txt             ← python-docx, PyMuPDF, PyYAML, streamlit, pandas, dashscope, openai, pytest
├── .gitignore                   ← __pycache__/output/.env/.idea/.pytest_cache
├── run_review.py                ← CLI 入口：python run_review.py <合同> [--llm] [--out 目录]
│                                   审查完成自动生成 Word 报告到 output/
├── config/
│   ├── rules.yaml               ★ 红线规则库 v1.0：meta（阈值/我方城市/我方主体）+ 15 条规则
│   │                              规则字段：id/name/type/severity/category/legal_basis/message/
│   │                              suggestion + 按 type 附加字段（context/patterns/keywords/threshold/
│   │                              applies_to）。type 枚举 9 种，见 rule_engine.py docstring
│   │                              applies_to（可选）：合同类型列表，contract_type 不在其中则跳过该规则
│   └── models.yaml              ★ 模型网关配置：default_env: demo
│                                  demo  = 智谱开放平台（base_url=https://open.bigmodel.cn/api/paas/v4,
│                                          api_key_env=ZHIPU_API_KEY, models: flagship=glm-5.3,
│                                          flash=glm-5.3-flash, pricing=成本核算口径,
│                                          chat_options: thinking_budget: 1024）
│                                  prod  = 私有化 GLM（占位，切换只需改 default_env）
│                                  ★ Key 永远不进本文件——只存环境变量名
├── core/                        ← 核心包（全部已实现，W2 完成态）
│   ├── __init__.py              模块依赖关系说明
│   ├── interfaces.py            ★ 共享数据类（全项目接口约定的代码化，禁止修改）：
│   │                              ParsedDoc(text, source_type, pages)
│   │                              Clause(no='第五条'/'段落1'/'首部', title≤24字, start, end)  # 偏移量与原文严格对齐
│   │                              Finding(rule_id, rule_name, severity='high'/'medium'/'low', category,
│   │                                      legal_basis, clause_no, quote, message, suggestion, pos=-1,
│   │                                      verified=True)   # 规则发现 rule_id=规则id；LLM发现前缀 'llm_'
│   │                              LLMResponse(content, model, prompt_tokens, completion_tokens, cost_estimate)
│   │                              ReviewResult(findings, clauses, stats, trace)
│   │                              # stats 键: document_name/pages/clause_count/chars/high/medium/low/
│   │                              #           prompt_tokens/completion_tokens/cost/elapsed_sec
│   ├── parser.py                T1 文档解析 [108行]：parse_document(file_path) -> ParsedDoc
│   │                              docx(段落+表格文字) / pdf(fitz逐页) / txt(utf-8→gbk→utf-16兜底)
│   │                              异常包装 RuntimeError；扫描件 OCR 未做（砍掉项）
│   ├── splitter.py              T2 条款切分 [108行]：split_clauses(text) -> list[Clause]
│   │                              主策略: 正则 ^第[零一二...0-9]{1,7}[条章节]（≥2命中），首部补 '首部' 块
│   │                              兜底: 无条款号→段落聚合≥400字；单段超400按句号再切（应对PDF无换行）
│   │                              ★ 偏移量完整性：切分区间无缝覆盖全文，text[start:end] 必须还原原文
│   ├── rule_engine.py           T3 规则引擎 [351行]：load_rules() / run_rules(text, clauses, config,
│   │                              contract_type=None) -> list[Finding]
│   │                              9 种检测器: numeric_ratio/numeric_days/rate_wanfen/keyword/
│   │                              jurisdiction/ip_check/blank/amount_mismatch/missing
│   │                              含 cn_to_num 中文数字转换（万/亿递归+繁体大写）；context ±28 字符窗口；
│   │                              单规则异常 continue 不中断；输出按 severity→pos 排序
│   │                              contract_type 路由：规则带 applies_to 且类型不匹配则跳过（Planner）
│   ├── llm_gateway.py           T5 模型网关 [~170行]：get_llm_client(env=None) -> LLMClient
│   │                              LLMClient.chat(messages, model_tier='flagship'|'flash') -> LLMResponse
│   │                              LLMClient.total_usage() -> dict（线程加锁累计）
│   │                              OpenAI 兼容协议（openai 库，ImportError 退化 requests）；
│   │                              thinking_budget -> extra_body={"thinking":{"type":"enabled","budget":N}}；
│   │                              失败重试 1 次；temperature=0.2；Key 从环境变量读，绝不硬编码
│   ├── llm_review.py            T7 LLM 审查引擎 [~240行]（W2 核心）：
│   │                              extract_global_context(text, client) -> dict   # flash 提取甲方/乙方/标的/合同类型
│   │                              review_clauses(text, clauses, global_ctx, client,
│   │                                             model_tier='flash') -> list[Finding]
│   │                              # 条款分批(≤3000字符/批)→4路并发调用→JSON容错解析→
│   │                              # 逐条 verify_quote 溯源（编造丢弃）→批次0产出重试1次→批间异常隔离
│   │                              _parse_json_array / _to_finding（私有）
│   │                              PROMPT_EXTRACT / PROMPT_SEMANTIC：定稿提示词资产，不得修改
│   ├── quote_verifier.py        T6 归一化溯源 [122行]：normalize_zh(text) -> str
│   │                              verify_quote(quote, source_text, threshold=0.90) -> bool
│   │                              归一化: 去空白+全角转半角+标点映射；两级匹配: 精确子串→
│   │                              最长连续公共块(find_longest_match)/quote长度 ≥ threshold
│   │                              ★ 判据语义：quote 至少 90% 是原文中一段连续逐字文本——
│   │                              该判据可拦截"中间篡改数字"型编造（相似度比值拦不住）
│   ├── report.py                T8 Word 报告 [~270行]：build_report(result)->Document /
│   │                              save_report(result, out_path)->str / report_bytes(result)->bytes
│   │                              版式6步: 标题→副题(document_name)→信息表→风险统计(彩色)→
│   │                              明细表(序号/等级/条款/风险点/说明/建议)→
│   │                              5.5需人工确认清单(T12: high且llm_/经验判断，无命中跳过)→免责声明
│   ├── feedback.py              T11 误报反馈记忆库 [W3]：init_db/add_feedback/load_feedback/
│   │                              delete_feedback/is_suppressed/apply_feedback——SQLite 存储，
│   │                              抑制判据=rule_id 相等+normalize_zh 后相似度≥0.85，详见 docstring
│   └── orchestrator.py          T4 状态机主循环 [~171行]：run_review(file_path, config_dir=None,
│                                  use_llm=False) -> ReviewResult
│                                  use_llm=False: PARSE→SPLIT→RULE_CHECK→REPORT（纯规则，0.12s）
│                                  use_llm=True:  PARSE→SPLIT→LLM_EXTRACT(flash全局定义+合同类型)
│                                                 →RULE_CHECK(带类型路由)→LLM_SEMANTIC(语义+溯源)
│                                                 →REPORT（合并排序，tokens/cost 汇总）
│                                  每步异常包装 RuntimeError('审查中断于 {STEP}: ...')，绝不返回半成品
├── data/
│   ├── generate_corpus.py       15 份盲测语料生成器（NDA/采购/销售各5，含2份零风险对照）
│   │                            生成后自动自检：逐份跑管线核对 ground truth，当前 15/15 OK
│   ├── make_sample_contract.py  埋点样本合同生成器（13 处风险+对照条款，主验收样本）
│   ├── sample_contracts/        测试服务合同-含风险样本.docx（主验收样本）
│   │                            corpus/ NDA-01~05.docx、采购-01~05.docx、销售-01~05.docx
│   └── ground_truth/            测试服务合同-标注.json（13 处埋点+不应命中清单）
│                                corpus_ground_truth.json（15 份的 expected 规则集）
├── app.py                       ← T10 Streamlit 工作台（streamlit run app.py）★ W3 已完成
├── tests/                       88 项测试全绿（pytest tests/ -q）
│   ├── test_app.py             T10/T11: 7 用例（AppTest 首页/详情/筛选/执行端到端/误报记忆链路/阈值注入/持久化/观察器还原）
│   ├── test_feedback.py        T11: 12 用例（建库幂等/参数校验/CRUD/相似抑制带/确认不抑制/分级保序）
│   ├── test_smoke.py            骨架冒烟：模块导入/数据类/yaml 合法性
│   ├── test_parser.py           T1: 7 用例（docx表格/pdf/gbk/异常路径，样例运行时动态生成）
│   ├── test_splitter.py         T2: 8 用例（偏移量无缝覆盖还原=溯源根基、兜底、中阿数字）
│   ├── test_rule_engine_recall.py T3: 5 用例（★核心：13 埋点召回=100%、对照条款不误报、
│   │                              quote 可溯源、条款定位、排序）
│   ├── test_gateway.py          T5: 6 用例（Key缺失/假Key/默认env/非法env/非法tier/无Key硬编码扫描）
│   ├── test_quote_verifier.py   T6: 10 用例（真实/变形/书名号包裹引用必过，编造/数字篡改必拦）
│   ├── test_llm_review.py       T7: 12 用例（FakeClient 零token：围栏解析/编造拦截/批次重试/
│   │                              网络隔离/flash分档/多批并发拆分）
│   └── test_report.py           T8+T12: 12 用例（真实结果渲染/明细行数/空findings/bytes/落盘/
│                                  确认清单：llm_high与经验判断必进、普通规则与medium必不进、编号保序、空清单跳过）
├── prompts/                     （空目录，W3 法规 RAG prompt 备用）
└── output/                      审查报告输出目录（gitignore）
```

代码量约 4000 行（core 1870 + tests 1090 + app 550 + scripts/data 520）。git 主线 main，20 个 commit，每个任务卡一个存档点。

## 四、核心架构（五层 + 数据流）

```
⑤ 应用层   run_review.py CLI（现役）· Streamlit 工作台 app.py（现役）· Word 报告
④ Agent层  单 Agent 多角色状态机（orchestrator）：
           PARSE → SPLIT → LLM_EXTRACT(flash全局定义+合同类型) → RULE_CHECK(类型路由)
           → LLM_SEMANTIC(flash语义审查+quote溯源) → REPORT
③ 确定性引擎 15 条红线规则引擎（零 token、可复现）+ 金额一致性校验
② 模型网关  配置驱动（demo=智谱云 / prod=私有化 GLM）· 分档路由 · 思考预算 · 4路并发 · 计量加锁
① 数据层   rules.yaml(15条) · 盲测评测集(15份+ground truth) · 误报记忆库 feedback.db(W3) · 真实盲测集(W4)
```

**关键机制（接手者必须理解的四件事）**：

1. **双引擎发现**：规则引擎产出确定性发现（rule_id=规则id）；LLM 产出语义发现（rule_id 前缀 `llm_`，rule_name='AI 语义风险'）。合并后按 severity(rank)+pos 排序。两者在报告/UI 中按来源分组标注。
2. **quote 溯源防幻觉**：LLM 每条发现必须带 `quote`（原文逐字摘录），经 `verify_quote` 归一化校验（精确子串→最长连续公共块/quote长度 ≥0.90）。**判据语义是"至少90%是原文连续逐字文本"**，能拦截相似度比值拦不住的数字篡改。失败丢弃，批次 0 产出重试一次。
3. **Planner 路由**：LLM_EXTRACT 提取合同类型 → `run_rules(contract_type=...)` 按规则 `applies_to` 过滤（如保密协议不查验收条款）。这是"规划"组件的落地形态：输入决定策略。
4. **成本实测结论（已锁定）**：语义审查 flash 档与旗舰质量相当、成本 1/85（0.0069 vs 0.59）、耗时 1/3 —— 默认档 flash，旗舰留作参数。单份全流程 0.0093 元。

## 五、已锁定的架构决策（不要翻案，除非有压倒性理由）

1. **Workflow 优先，禁用自由 ReAct**：法务场景要可复现可审计，LLM 自主性放在"判断"（语义审查）而非"流程"（编排固定）。多 Agent 流水线已明确排除。
2. **细粒度工具 + 纯函数**：每个模块单一职责、可独立单测、异常不吞。
3. **单文件数据类集中**：core/interfaces.py 是唯一数据结构定义处。
4. **分档模型路由**：flash 干粗活（全局提取/分类/语义初审），旗舰只留给质量优先场景（当前未启用）。
5. **关键判断确定性优先**：能用规则的不用 LLM；LLM 输出一律过验证。
6. **不引入 langchain 等框架**；依赖白名单 = requirements.txt。
7. **Key 永不进代码/配置文件**：一律环境变量（ZHIPU_API_KEY）。
8. **砍掉项**（已论证）：批量审查队列、扫描件 OCR、一致性校验、RabbitMQ/MySQL 重依赖架构。
   （注：以上为 V1.0 MVP 阶段控制边界的砍掉项；进入 V2.0 商业化阶段后，批量队列与可选 OCR 等按第十一节路线图排期恢复。）

## 六、实测数据（截至 2026.10.14 收官，可写进验收报告）

| 指标 | KPI | 实测 |
|---|---|---|
| 15 份盲测出报告 | 100% | ✓ 15/15（真实合同盲测文本型 5/5） |
| 规则召回率 | ≥90% | ✓ 27/27 = 100%，误报 0（含 2 份零风险对照） |
| 单份成本 | <0.15 元 | ✓ 0.0107 元（15 份均值）；真实合同 4~8 页 0.0426 元 |
| 单份耗时 | <60s | ⚠ 1 页均值 90.3s（52~176s）、4~8 页均值 287.9s（150~409s）——LLM 思考方差，验收口径=均值+页数-耗时曲线（csv 随评测累积） |
| **真实盲测人工复核** | — | ✓ **有效率 94.8%**（✔34/△21/✘3，AI 层误报率 2.3%）——见 docs/验收报告-三板斧.md |

**踩坑记录（避免重蹈）**：
- 智谱 glm-5.3 系列"始终思考"不可关闭，正确参数是 `thinking: {type: 'enabled', budget: N}`（对象形式；字符串形式和 disabled 都报 400）。
- 中文合同天数写法"180日内"的 `日内/之内/以内` 三种都要覆盖（`日(?:之?内|以内)`）。
- quote 匹配必须先归一化（全半角/空白/标点），且判据用"最长连续块"而非相似度比值（后者拦不住改一个数字）。
- PDF 解析文本常无换行：条款切分兜底须按句号再切超长段落。
- LLM 思考时长方差极大（同任务 50s~150s），耗时 KPI 验收要用多条样本均值+曲线。

## 七、开发环境与运行

```powershell
# 环境：Python 3.12 + 项目 .venv（PyCharm 打开即用）
cd E:\agent\Contract-Review-Agent
pip install -r requirements.txt          # venv 内
setx ZHIPU_API_KEY "你的key"             # 一次性；重开 PyCharm 生效
python -m pytest tests/ -q               # 88 项全绿为健康态
python run_review.py data/sample_contracts/测试服务合同-含风险样本.docx --llm
python run_review.py data/sample_contracts/corpus/采购-01.docx   # 纯规则模式
```

另有演示资产（不在本项目内）：`E:\agent\10.13上午demo\合同风险审查Agent-演示Demo-v2.html`——产品原型（登录门/任务中心/审查详情/报告中心/问答/规则配置/审计日志 9 模块，双击浏览器打开，数据为真实引擎输出）。W3 的 Streamlit 就是要把这个原型变成真界面。

## 八、接下来做什么（W3 → W4，含已锁定设计）

### W3：Web 工作台 + 记忆（预计 3-4 天）

**T10 Streamlit 工作台**（`app.py`，Flash 级任务）✅ **已完成（2026-10-13）**：
- 复刻演示 HTML 的结构：上传(st.file_uploader) → 运行(run_review，st.status 逐节点) → 左右分屏(左条款原文带命中标红，右风险卡片可展开建议) → 筛选(等级/来源) → 下载 Word 报告(st.download_button 用 report_bytes) → 侧边栏阈值滑块(改 config 后生效)。
- 逐条追加渲染用 st.status + placeholder，禁用 WebSocket。
- **落地要点**：① 逐节点进度=运行期临时包装 core 模块函数（属性级 patch，try/finally 还原，不复制编排逻辑，run_review 仍是单一事实源）；② 侧边栏阈值写入**临时 config_dir/rules.yaml** 传给 run_review（原生支持，零 core 改动）；"保存到规则库"按钮用行级正则改 config/rules.yaml 的 meta 段（**保留行尾注释**，规则条目不动）；③ 报告字节流构建一次缓存进 session_state；④ 条款正文按偏移量从上传临时文件重读切片（ReviewResult 只带 start/end）。
- 测试：tests/test_app.py 6 项（AppTest 首页/详情页/筛选联动/端到端上传→执行→清理/config_dir 注入/持久化保注释/观察器还原），全套 67 绿。

**T11 误报反馈记忆库**（`core/feedback.py`，Pro 级任务，harness 记忆组件）✅ **已完成（2026-10-13，Gemini 实现 + 审查验收）**：
- SQLite 表 `feedback(id, rule_id, clause_text, action, created_at)`；UI 每条风险加"误报/确认"按钮写入。
- 同一 rule_id + 相似条款文本（normalize_zh 后 SequenceMatcher ≥0.85）的误报 → 该 Finding 标记 `suppressed=True`（不进主列表，进"已忽略"区可恢复）。
- 演示话术："标一次误报，下次同类条款不再打扰——越用越准"。
- **落地要点（含一处原设计修订）**：① 抑制在**应用层**做（execute_review 调 `apply_feedback`），原设计的"rule_engine.run_rules 读取反馈"改为编排后分级——rule_engine/orchestrator 零改动，W4 评测管线保持原始口径不被记忆污染；② interfaces.py 禁改 → suppressed/feedback_id 用**动态属性**，读取端一律 getattr 默认 False；③ 恢复 = 删对应记忆行（依赖误报时回写的 feedback_id）；④ Word 报告与 stats 三级计数只含 active，报告统计与明细一致。

**T12 人工确认清单**（并入 report.py）✅ **已完成（2026-10-13）**：
- severity=high 且 legal_basis 含"经验判断"（或 rule_id 前缀 llm_）的发现，汇总为报告尾部"需人工确认清单"。
- **落地要点**：① 选在 report.py 版式 5.5 段（明细表之后、免责声明之前）——CLI 与 UI 下载共用 build_report 一条通路；② 无命中整段跳过（干净合同不出现空清单）；③ 条目含条款/风险点/说明/依据，编号保序；④ UI 侧统计卡下方一条 st.info 提示与报告同口径。真实 LLM 实测：样本合同 5 条 AI 发现（全 high）全部进清单。

**T13 顺手项**：签署栏定位显示"尾部"而非"第十条"（splitter 已知小瑕疵）；法规 RAG 可选（时间富余才做）。

### W4：评测回归 + 上架 ✅ **全部完成（2026-10-14 收官）**

1. ✅ 15 份语料批量回归（`scripts/eval_corpus.py`：逐份跑→汇总召回/误报/成本/耗时→输出 md 报告+csv 明细）。**2026-10-14 纯规则实测：召回 27/27=100%、误报 0**；支持 `--llm` 全量与 `--gt none` 盲测两种模式；CSV 含 pages/chars/elapsed，供耗时曲线汇总。LLM 全量回归数据以 output/eval/ 最新报告为准。
2. ✅ **真实合同盲测（已锁定）**：6 份上市公司公告附件合同，1 份扫描件被防护拦截，5 份双引擎审查 58 条发现（规则 15 + AI 43）、成本 0.2129 元、均值 287.9s/份。**人工复核终评：有效率 94.8%（✔34/△21/✘3），AI 语义层误报率 2.3%**；王炸案例=租赁协议暗埋免费 IP 授权（贤丰）、2 亿合同数据增训模型归属锁定（华为云）、供应链中断塞入不可抗力（豆神）。明细见 `docs/真实合同盲测复核清单.md`。
3. ✅ 三板斧验收报告：`docs/验收报告-三板斧.md`（召回/成本/稳定性 + AI 层价值案例 + 盲测采纳率，全部实测数据）。
4. ✅ 上架材料：`docs/上架材料.md`（产品说明/五层架构与六个技术决策/四档定价建议/私有化部署五步/3 分钟演示脚本）。
5. 报告导出 PDF 支持——可选，未做（并入二期阶段四，与 Word 批注回写合并实现）。

### 已知待修（小）
- ~~管辖规则对中性约定误报~~ ✅ 已修复（原告/被告住所地等跳过，含单测，2026-10-14）。
- ~~T13 签署栏定位~~ ✅ 已修复（签署栏独立成块，样本合同 blank 定位由"第十条"改为"签署栏"，含单测）。
- ~~report.py 副题兜底~~ ✅ 已核实关闭（CLI/工作台/评测均经 orchestrator 组装 document_name，未复现）。
- 公告类语料（巨潮 PDF）混有公告头尾文字，AI 会把风险提示表述当合同条款审——开放项：宜做头尾剥离预处理（盲测 #11/#58）。
- LLM 耗时方差大：验收口径=多样本均值+页数-耗时曲线（实测 1 页 52~176s，4~8 页 150~409s），不承诺单次。

## 九、开发协作规范（沿用至今的工作流）

1. **任务卡制**：每张卡五要素——目标/输入输出/接口签名（从 INTERFACE.md 取，写死不许改）/约束/验收清单。AI（Gemini）只实现 `raise NotImplementedError` 的函数体，stub 的 docstring 即规格。
2. **接口先行**：签名由架构侧定死写入 stub，AI 填空，杜绝接口漂移。
3. **审查闭环**：AI 产出 → 覆盖文件 → 跑 pytest → 人工/AI 审查（对照验收清单）→ 通过则 git commit（一卡一存档）。
4. **模型分工**：架构/算法/疑难调试用强模型；样板代码/测试数据/文档用快模型。
5. **代码纪律**：中文注释、# -*- coding: utf-8 -*-、库模块不 print、异常不吞、禁 langchain。

## 十、快速自检清单（接手后先跑）

```powershell
python -m pytest tests/ -q                 # 应 88 passed
python run_review.py data/sample_contracts/测试服务合同-含风险样本.docx          # 纯规则：13条风险
python run_review.py data/sample_contracts/测试服务合同-含风险样本.docx --llm   # 18条(13规则+5AI)
python data/generate_corpus.py             # 15/15 自检 OK
streamlit run app.py                       # T10 工作台（浏览器打开即用）
```

四条全过 = 项目处于 W1~W4 完整交付健康态。

---

## 十一、下一阶段：二期商业化演进路线图（V2.0 候选）

当前 MVP 版本（V1.0）已完成核心引擎（`core/`）与评测基准闭环。后续进入正式投产或商业化售卖阶段时，`core/` 层代码与 `interfaces.py` 数据契约保持零改动，仅在外围按以下四个阶段渐进升级：

### 阶段一：内部投产与容器化封装（预计 0.5 天）
- **Docker 一键交付**：编写 `Dockerfile` 与 `docker-compose.yml`，固化 Python 3.12 环境与依赖，支持内网服务器一键启停。
- **网关鉴权与定时清理**：外挂 Nginx 反向代理与基础登录鉴权；增加 `output/` 临时报告定时清理脚本，防止磁盘占满。

### 阶段二：商业级前后端分离换壳（预计 3~5 天，首单落地后启动）
- **FastAPI 异步服务化**：新建 `api/` 层封装 `orchestrator.run_review()`，提供上传审查、SSE 状态机逐节点进度流式推送、误报反馈、报告下载 4 个标准 REST 接口。
- **批量审查与异步队列**：引入后台任务队列应对多人并发与批量合同体检，消除同步长耗时阻塞。
- **Vue3 独立前端**：替换 Streamlit 薄壳，实现更丝滑的左侧 PDF/Word 原文高亮定位与右侧风险卡片双向联动。

### 阶段三：多租户与数据层升级（预计 2~3 天）
- **数据库平滑迁移**：将本地 `data/feedback.db`（SQLite）升级为 PostgreSQL/MySQL，消除多人并发写锁问题。
- **租户/部门级隔离**：在 `rules.yaml` 与反馈记忆表中引入 `tenant_id` / `dept_id`，支持不同客户或部门（如采购部 vs 销售部）配置专属红线阈值与独立误报记忆库，并新增历史审查台账统计表。

### 阶段四：深水区功能扩展（按客户签约需求选配）
- **非标语料预处理**：针对上市公司公告类 PDF，增加头尾非合同文本（董事会说明/保荐核查页）自动剥离（对应盲测 #11/#58 改进项）。
- **轻量 OCR 可选插件**：在 `parser.py` 扫描件拦截处预留配置开关，按需挂载内网轻量级 OCR 服务以支持历史归档扫描件倒查。
- **Word 原生批注回写（Redline）与 PDF 报告直出**：利用 `quote_verifier` 定位偏移量，支持在原版 `.docx` 侧边栏直接插入修订批注气泡，并支持审查报告一键导出 PDF。

### 附：二期实施技术备忘（架构师判断，接手前先读）

1. **容器化细节（阶段一）**：Streamlit 容器内启动必须加 `--server.headless`（否则尝试开浏览器卡住）；健康检查端点是 `/_stcore/health`（不是习惯性的 `/healthz`）；ZHIPU/GLM 的 Key 走 compose 的 `env_file` 注入，镜像内绝不 bake。
2. **Word 批注回写（Redline）是全路线图唯一高风险项**：python-docx 无原生批注 API（需手搓 OOXML 的 comments part），且 `Finding.pos` 是"提取纯文本"的偏移量、不是 docx run 的偏移——中间必须补一层**文本-run 对齐**（可用 quote 归一化匹配辅助定位）。独立按 **3~5 天**评估，不要按顺手项排期；**优先做 PDF 直出**（Word→PDF 成本极低），Redline 等有客户点名再上。
3. **批量队列恢复时的口径**：阶段二引入后台队列与 MVP"砍掉批量审查"不矛盾——前者是商业化并发需要，后者是 4 周交付边界；实现时误报记忆与阈值配置须按租户隔离（联动阶段三），否则 A 公司标的误报会抑制 B 公司的同类发现。