# -*- coding: utf-8 -*-
"""T4 状态机主循环 [Gemini-Pro] —— 单 Agent 多角色的编排器（W1 末尾实现）

实现规格（签名不得修改）：
    run_review(file_path, config_dir=None, use_llm=False) -> ReviewResult

状态机主干（W1 固定骨架，LLM 节点 W2 激活）：
    PARSE -> SPLIT -> RULE_CHECK -> [LLM_EXTRACT -> LLM_SEMANTIC -> VERIFY]（W2）
          -> REPORT -> DONE

W1 行为要求（use_llm=False）：
    1. PARSE:    parser.parse_document(file_path)
    2. SPLIT:    splitter.split_clauses(doc.text)
    3. RULE_CHECK: rule_engine.run_rules(doc.text, clauses, rules) —— use_llm=False 时
       直接作为最终 findings
    4. REPORT:   组装 ReviewResult：
       - findings 按 severity/pos 已由 rule_engine 排序；
       - stats: {'pages','clause_count','chars','high','medium','low',
                 'prompt_tokens':0,'completion_tokens':0,'cost':0.0,'elapsed_sec'}
       - trace: 每个{'step','detail','elapsed'}一条（elapsed 单秒，保留2位）；
       任何一步抛异常 → 包装为 RuntimeError(f'审查中断于 {step}: {原因}') 抛出，
       绝不返回半成品。
    5. 全程用 time.perf_counter 计时。

W2 行为要求（use_llm=True，先留 TODO 占位即可）：
    - LLM_EXTRACT/LLM_SEMANTIC 经 llm_gateway 调模型，产出 Finding 时
      quote 必须 quote_verifier.verify_quote 通过，否则重试一次，仍失败丢弃；
    - 全局定义两遍扫描（Flash 提取甲乙方/标的信息，注入后续审查 system prompt）；
    - tokens/cost 汇总进 stats。

禁止事项：不得在业务层直接 import dashscope/openai —— 只准通过 llm_gateway。
"""
import time
import os

from core.interfaces import ReviewResult
from core import parser
from core import splitter
from core import rule_engine

# 状态名常量（trace 与异常信息使用）
PARSE = 'PARSE'
SPLIT = 'SPLIT'
RULE_CHECK = 'RULE_CHECK'
LLM_EXTRACT = 'LLM_EXTRACT'
LLM_SEMANTIC = 'LLM_SEMANTIC'
VERIFY = 'VERIFY'
REPORT = 'REPORT'


def run_review(file_path: str, config_dir=None, use_llm: bool = False) -> ReviewResult:
    """执行一次完整合同审查。

    Args:
        file_path: 合同文件路径。
        config_dir: 配置目录（缺省项目 config/）。
        use_llm: W1 传 False；W2 起 True 启用 LLM 节点。
    """
    total_start_time = time.perf_counter()
    trace = []

    # --- 1. PARSE ---
    step_start = time.perf_counter()
    try:
        doc = parser.parse_document(file_path)
    except Exception as e:
        raise RuntimeError(f'审查中断于 {PARSE}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    trace.append({'step': PARSE, 'detail': f'{doc.pages}页, {len(doc.text)}字符', 'elapsed': round(step_elapsed, 2)})

    # --- 2. SPLIT ---
    step_start = time.perf_counter()
    try:
        clauses = splitter.split_clauses(doc.text)
    except Exception as e:
        raise RuntimeError(f'审查中断于 {SPLIT}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    trace.append({'step': SPLIT, 'detail': f'{len(clauses)}条款', 'elapsed': round(step_elapsed, 2)})

    # --- 3. RULE_CHECK ---
    step_start = time.perf_counter()
    try:
        rules_path = None
        if config_dir:
            rules_path = os.path.join(config_dir, 'rules.yaml')
        config = rule_engine.load_rules(rules_path)
        findings = rule_engine.run_rules(doc.text, clauses, config)
    except Exception as e:
        raise RuntimeError(f'审查中断于 {RULE_CHECK}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    trace.append({'step': RULE_CHECK, 'detail': f'发现{len(findings)}处风险', 'elapsed': round(step_elapsed, 2)})

    # --- W2 LLM Nodes (TODO) ---
    prompt_tokens = 0
    completion_tokens = 0
    cost = 0.0

    if use_llm:
        # TODO(W2): LLM_EXTRACT -> LLM_SEMANTIC -> VERIFY
        # 1. 调 llm_gateway 提取与语义审查
        # 2. 调 quote_verifier 验证
        # 3. 汇总 findings, tokens, cost
        pass

    # --- 4. REPORT ---
    step_start = time.perf_counter()
    try:
        high_count = sum(1 for f in findings if f.severity == 'high')
        medium_count = sum(1 for f in findings if f.severity == 'medium')
        low_count = sum(1 for f in findings if f.severity == 'low')

        total_elapsed = time.perf_counter() - total_start_time

        stats = {
            'pages': doc.pages,
            'clause_count': len(clauses),
            'chars': len(doc.text),
            'high': high_count,
            'medium': medium_count,
            'low': low_count,
            'prompt_tokens': prompt_tokens,
            'completion_tokens': completion_tokens,
            'cost': round(cost, 4),
            'elapsed_sec': round(total_elapsed, 2)
        }

        step_elapsed = time.perf_counter() - step_start
        trace.append({'step': REPORT, 'detail': '生成报告数据', 'elapsed': round(step_elapsed, 2)})

        result = ReviewResult(
            findings=findings,
            clauses=clauses,
            stats=stats,
            trace=trace
        )
        return result
    except Exception as e:
        raise RuntimeError(f'审查中断于 {REPORT}: {e}') from e