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
| llm_gateway | `get_llm_client(env=None) -> LLMClient`; `LLMClient.chat(messages, model_tier) -> LLMResponse`; `total_usage() -> dict` | W1-T5 |
| quote_verifier | `normalize_zh(text) -> str`; `verify_quote(quote, source, threshold=0.90) -> bool` | W1-T6 |

## 全局编码规范

1. 每个文件顶部 `# -*- coding: utf-8 -*-`
2. 异常：库模块只抛不打印；CLI/入口层统一捕获
3. 禁用依赖：langchain / llama-index / transformers 等；白名单 = requirements.txt
4. Python 3.12，类型注解可省略（保持与 stub 一致即可）
