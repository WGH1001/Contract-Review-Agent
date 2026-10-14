# -*- coding: utf-8 -*-
"""T4 状态机主循环 [Gemini-Pro] —— 单 Agent 多角色的编排器（W1 末尾实现，W2 激活）

实现规格（签名不得修改）：
    run_review(file_path, config_dir=None, use_llm=False) -> ReviewResult

状态机主干：
    W1(use_llm=False): PARSE -> SPLIT -> RULE_CHECK -> REPORT -> DONE
    W2(use_llm=True):  PARSE -> SPLIT -> LLM_EXTRACT -> RULE_CHECK -> LLM_SEMANTIC -> REPORT -> DONE

W1 行为要求（use_llm=False）：
    1. PARSE:    parser.parse_document(file_path)
    2. SPLIT:    splitter.split_clauses(doc.text)
    3. RULE_CHECK: rule_engine.run_rules(doc.text, clauses, rules) —— use_llm=False 时
       直接作为最终 findings
    4. REPORT:   组装 ReviewResult：
       - findings 按 severity/pos 已由 rule_engine 排序；
       - stats: {'document_name','pages','clause_count','chars','high','medium','low',
                 'prompt_tokens':0,'completion_tokens':0,'cost':0.0,'elapsed_sec'}
       - trace: 每个{'step','detail','elapsed'}一条（elapsed 单秒，保留2位）；
       任何一步抛异常 → 包装为 RuntimeError(f'审查中断于 {step}: {原因}') 抛出，
       绝不返回半成品。
    5. 全程用 time.perf_counter 计时。

W2 行为要求（use_llm=True）：
    1. LLM_EXTRACT：调 llm_gateway 拿 client，调用 extract_global_context 获取合同类型。
    2. RULE_CHECK：传入 contract_type 走路由。
    3. LLM_SEMANTIC：调用 review_clauses，合并 findings 并按 SEVERITY_RANK 重新排序。
    4. REPORT：从 client.total_usage() 获取 token 和 cost。

禁止事项：不得在业务层直接 import dashscope/openai —— 只准通过 llm_gateway。
"""
import time
import os

from core.interfaces import ReviewResult
from core import parser
from core import splitter
from core import rule_engine

# W2 引入网关与 LLM 引擎
from core import llm_gateway
from core import llm_review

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
        # 扫描件/图片型 PDF 防护：解析字数过少时不做审查（OCR 已明确砍掉），快速失败给人话
        if len(doc.text) < 100:
            raise RuntimeError(
                f'解析所得文本仅 {len(doc.text)} 字，疑似扫描件/图片型 PDF'
                f'（OCR 不在支持范围），请提供可选中复制文字的 Word/PDF/TXT')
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

    # 初始化 W2 变量
    contract_type = None
    client = None
    prompt_tokens = 0
    completion_tokens = 0
    cost = 0.0

    if use_llm:
        # --- LLM_EXTRACT ---
        step_start = time.perf_counter()
        try:
            client = llm_gateway.get_llm_client()
            ctx = llm_review.extract_global_context(doc.text, client)
            contract_type = ctx.get('合同类型', '')
        except Exception as e:
            raise RuntimeError(f'审查中断于 {LLM_EXTRACT}: {e}') from e
        step_elapsed = time.perf_counter() - step_start
        trace.append({'step': LLM_EXTRACT, 'detail': f'合同类型: {contract_type or "未识别"}', 'elapsed': round(step_elapsed, 2)})

    # --- 3. RULE_CHECK ---
    step_start = time.perf_counter()
    try:
        rules_path = None
        if config_dir:
            rules_path = os.path.join(config_dir, 'rules.yaml')
        config = rule_engine.load_rules(rules_path)
        # 支持 W2 路由：传入 contract_type
        findings = rule_engine.run_rules(doc.text, clauses, config, contract_type=contract_type)
    except Exception as e:
        raise RuntimeError(f'审查中断于 {RULE_CHECK}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    trace.append({'step': RULE_CHECK, 'detail': f'发现{len(findings)}处风险', 'elapsed': round(step_elapsed, 2)})

    if use_llm:
        # --- LLM_SEMANTIC ---
        step_start = time.perf_counter()
        try:
            llm_findings = llm_review.review_clauses(doc.text, clauses, ctx, client)
            findings.extend(llm_findings)
            # 重新排序：severity(rank) -> pos
            findings.sort(key=lambda x: (rule_engine.SEVERITY_RANK.get(x.severity, 3), x.pos))
        except Exception as e:
            raise RuntimeError(f'审查中断于 {LLM_SEMANTIC}: {e}') from e
        step_elapsed = time.perf_counter() - step_start
        trace.append({'step': LLM_SEMANTIC, 'detail': f'LLM 新增 {len(llm_findings)} 条语义发现', 'elapsed': round(step_elapsed, 2)})

        # 更新 token 和 成本
        if client:
            usage = client.total_usage()
            prompt_tokens = usage.get('prompt_tokens', 0)
            completion_tokens = usage.get('completion_tokens', 0)
            cost = usage.get('cost', 0.0)

    # --- 4. REPORT ---
    step_start = time.perf_counter()
    try:
        high_count = sum(1 for f in findings if f.severity == 'high')
        medium_count = sum(1 for f in findings if f.severity == 'medium')
        low_count = sum(1 for f in findings if f.severity == 'low')

        total_elapsed = time.perf_counter() - total_start_time

        stats = {
            'document_name': os.path.basename(file_path),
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