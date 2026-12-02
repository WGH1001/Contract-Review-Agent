# -*- coding: utf-8 -*-
"""T4 状态机主循环 [Gemini-Pro] —— 单 Agent 多角色的编排器（W1 末尾实现，W2 激活，T18 兼容扩展）

实现规格（签名向后兼容扩展）：
    run_review(file_path, config_dir=None, use_llm=False,
               on_step=None, preprocess=False,
               tenant_id='default', disabled_rule_ids=None) -> ReviewResult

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

# T18 引入非标语料清洗器（仅当 preprocess=True 时调用）
from core import preprocessor

# 状态名常量（trace 与异常信息使用）
PREPROCESS = 'PREPROCESS'
PARSE = 'PARSE'
SPLIT = 'SPLIT'
RULE_CHECK = 'RULE_CHECK'
LLM_EXTRACT = 'LLM_EXTRACT'
LLM_SEMANTIC = 'LLM_SEMANTIC'
VERIFY = 'VERIFY'
REPORT = 'REPORT'


class ReviewCancelled(Exception):
    """T75 协作式中断信号：用户在任务运行中点了「中断」。

    worker 通过 should_cancel 回调在节点边界检查该状态；命中即抛出本异常，
    由 worker 捕获后落库 failed('用户中断') 并广播 SSE 终态帧。
    注意：它不是审查失败——不写入任何半程 findings。
    """


def _check_cancel(should_cancel):
    """T75 中断检查点：should_cancel 为 None 时零行为变化（全部旧调用兼容）。"""
    if should_cancel is not None and should_cancel():
        raise ReviewCancelled('用户中断')


def _emit_step(on_step, step_name: str, status: str, detail: str, elapsed: float = 0.0):
    """线程安全地触发 on_step 回调：捕获回调内部一切异常，绝不中断审查主流程。"""
    if on_step is None:
        return
    try:
        on_step(step_name, status, detail, round(float(elapsed), 2))
    except Exception:
        pass


def run_review(file_path: str, config_dir=None, use_llm: bool = False,
               on_step=None, preprocess: bool = False,
               tenant_id: str = 'default', disabled_rule_ids: list[str] = None,
               custom_rules: list[dict] = None, our_side: str = None,
               business_scene: str = 'general', meta_overrides: dict = None,
               stance_context: dict = None, client=None,
               should_cancel=None) -> ReviewResult:
    """执行一次完整合同审查。

    Args:
        file_path: 合同文件路径。
        config_dir: 配置目录（缺省项目 config/）。
        use_llm: W1 传 False；W2 起 True 启用 LLM 节点。
        on_step: 可选进度回调函数 on_step(step_name, status, detail, elapsed)。
        preprocess: 是否启用 T14 公告头尾剥离预处理（默认 False，与 V1.0 完全一致）。
        tenant_id: 租户/部门标识（默认 'default'，写入 stats['tenant_id']）。
        disabled_rule_ids: 禁用的规则 ID 列表，透传给 rule_engine.run_rules。
        custom_rules: T48 部门自定义规则列表（可选，透传 rule_engine 模式 A 与 llm_review 模式 B；默认 None = 行为与 T48 前一致）。
        our_side: T70 我方立场（'甲方' / '乙方'；None 时读取配置 meta.our_side，默认 '乙方'）。
        business_scene: T70 合同业务场景（'general' | 'software_service' | 'hardware_purchase'）。
        meta_overrides: T70 从数据库 RuleConfig 透传的阈值与城市/立场覆盖。
        client: T74 可选注入的 LLMClient 实例（如用户个人模型配置）；None 时回退 llm_gateway.get_llm_client()。
        should_cancel: T75 可选协作式中断回调（无参返回 bool）；None 时行为与旧版完全一致。
                       运行时在节点边界检查，命中抛 ReviewCancelled（不落任何半程结果）。
    """
    total_start_time = time.perf_counter()
    trace = []

    # T75：进入审查前先响应一次中断（排队期间被取消的任务直接不启动）
    _check_cancel(should_cancel)

    # --- 1. PARSE ---
    step_start = time.perf_counter()
    _emit_step(on_step, PARSE, 'running', '正在解析合同文档', 0.0)
    try:
        doc = parser.parse_document(file_path)
        # 扫描件/图片型 PDF 防护：解析字数过少时不做审查（OCR 已明确砍掉），快速失败给人话
        if len(doc.text) < 100:
            raise RuntimeError(
                f'解析所得文本仅 {len(doc.text)} 字，疑似扫描件/图片型 PDF'
                f'（OCR 不在支持范围），请提供可选中复制文字的 Word/PDF/TXT')
    except Exception as e:
        step_elapsed = time.perf_counter() - step_start
        _emit_step(on_step, PARSE, 'failed', str(e), step_elapsed)
        raise RuntimeError(f'审查中断于 {PARSE}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    parse_detail = f'{doc.pages}页, {len(doc.text)}字符'
    trace.append({'step': PARSE, 'detail': parse_detail, 'elapsed': round(step_elapsed, 2)})
    _emit_step(on_step, PARSE, 'done', parse_detail, step_elapsed)
    _check_cancel(should_cancel)

    # --- 1.5 PREPROCESS（T18 可选接入，默认 preprocess=False 零变化） ---
    review_text = doc.text
    preprocess_meta = None
    if preprocess:
        step_start = time.perf_counter()
        _emit_step(on_step, PREPROCESS, 'running', '正在执行非标语料头尾噪音清洗', 0.0)
        try:
            cleaned_text, meta_info = preprocessor.strip_announcement_noise(
                review_text, enable_ocr=False
            )
        except Exception as e:
            step_elapsed = time.perf_counter() - step_start
            _emit_step(on_step, PREPROCESS, 'failed', str(e), step_elapsed)
            raise RuntimeError(f'审查中断于 {PREPROCESS}: {e}') from e
        step_elapsed = time.perf_counter() - step_start
        pp_detail = (
            f"is_announcement={meta_info['is_announcement']}, "
            f"stripped_head={meta_info['stripped_head_chars']}, "
            f"stripped_tail={meta_info['stripped_tail_chars']}, "
            f"ocr_used={meta_info['ocr_used']}"
        )
        _emit_step(on_step, PREPROCESS, 'done', pp_detail, step_elapsed)
        if meta_info.get('is_announcement'):
            review_text = cleaned_text
            preprocess_meta = meta_info
            trace.append({
                'step': PREPROCESS,
                'detail': pp_detail,
                'elapsed': round(step_elapsed, 2),
                'meta': dict(meta_info),
            })

    # --- 2. SPLIT ---
    _check_cancel(should_cancel)
    step_start = time.perf_counter()
    _emit_step(on_step, SPLIT, 'running', '正在切分合同条款', 0.0)
    try:
        clauses = splitter.split_clauses(review_text)
    except Exception as e:
        step_elapsed = time.perf_counter() - step_start
        _emit_step(on_step, SPLIT, 'failed', str(e), step_elapsed)
        raise RuntimeError(f'审查中断于 {SPLIT}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    split_detail = f'{len(clauses)}条款'
    trace.append({'step': SPLIT, 'detail': split_detail, 'elapsed': round(step_elapsed, 2)})
    _emit_step(on_step, SPLIT, 'done', split_detail, step_elapsed)
    _check_cancel(should_cancel)

    # 初始化 W2 变量与立场/场景上下文
    contract_type = None
    injected_client = client
    client = None
    prompt_tokens = 0
    completion_tokens = 0
    cost = 0.0
    rules_path = os.path.join(config_dir, 'rules.yaml') if config_dir else None
    preloaded_cfg = rule_engine.load_rules(rules_path)
    yaml_meta = dict(preloaded_cfg.get('meta', {}) or {})
    effective_our_side = str(
        (our_side or '').strip()
        or ((meta_overrides or {}).get('our_side') or '').strip()
        or yaml_meta.get('our_side')
        or '乙方'
    ).strip()
    effective_scene = (business_scene or 'general').strip() or 'general'
    stance_ctx = stance_context if isinstance(stance_context, dict) else {}
    stance_company = str(stance_ctx.get('company_name') or '').strip()
    stance_role_desc = str(stance_ctx.get('role_desc') or '').strip()
    stance_basis = str(stance_ctx.get('basis_note') or '').strip()
    scene_label_map = {
        'general': '通用自动识别',
        'software_service': '软件 / SaaS / MaaS 服务（无物理货物开箱验收，重点防硬件条款错贴）',
        'hardware_purchase': '硬件采购 / 设备集成（含发货验收与硬件交付核查）',
    }
    role_summary_map = {
        '乙方': '未额外指定业务角色，结合合同条款判定乙方实际权利义务',
        '甲方': '未额外指定业务角色，结合合同条款判定甲方实际权利义务',
        '居间': '居间/撮合服务方（重点关注居间报酬触发条件与防跳单边界）',
    }
    stance_extra_parts = []
    if stance_company:
        stance_extra_parts.append(stance_company)
    if stance_role_desc:
        stance_extra_parts.append(stance_role_desc)
    stance_extra_str = f"（{' / '.join(stance_extra_parts)}）" if stance_extra_parts else ''

    if use_llm:
        # --- LLM_EXTRACT ---
        step_start = time.perf_counter()
        _emit_step(on_step, LLM_EXTRACT, 'running', '正在提取全局定义与合同类型', 0.0)
        try:
            client = injected_client if injected_client is not None else llm_gateway.get_llm_client()
            ctx = llm_review.extract_global_context(review_text, client)
            if not isinstance(ctx, dict):
                ctx = {}
            # T70 / T70-A：将我方立场、识别公司/实际业务身份及业务场景显式注入全局上下文（不硬绑定甲方=采购、乙方=服务）
            if effective_our_side == '居间':
                role_hint = role_summary_map['居间']
            elif stance_role_desc:
                role_hint = f'我方实际业务身份为：{stance_role_desc}'
            else:
                role_hint = role_summary_map.get(effective_our_side, '结合合同正文权责判定我方核心权益')
            ctx['我方立场'] = f"我方为本合同【{effective_our_side}】{stance_extra_str}（{role_hint}）"
            ctx['业务场景'] = scene_label_map.get(effective_scene, '通用自动识别')
            # T48：部门自定义 NL 规则注入（模式 B 在 llm_review 内拼 Prompt）
            if custom_rules:
                ctx['custom_rules'] = list(custom_rules)
            contract_type = ctx.get('合同类型', '')
        except Exception as e:
            step_elapsed = time.perf_counter() - step_start
            _emit_step(on_step, LLM_EXTRACT, 'failed', str(e), step_elapsed)
            raise RuntimeError(f'审查中断于 {LLM_EXTRACT}: {e}') from e
        step_elapsed = time.perf_counter() - step_start
        extract_detail = f'合同类型: {contract_type or "未识别"}（立场: {effective_our_side}）'
        trace.append({'step': LLM_EXTRACT, 'detail': extract_detail, 'elapsed': round(step_elapsed, 2)})
        _emit_step(on_step, LLM_EXTRACT, 'done', extract_detail, step_elapsed)
        _check_cancel(should_cancel)

    # --- 3. RULE_CHECK ---
    step_start = time.perf_counter()
    _emit_step(on_step, RULE_CHECK, 'running', '正在执行红线规则引擎', 0.0)
    try:
        config = rule_engine.load_rules(rules_path)
        # T48：部门自定义规则注入（模式 A 在 rule_engine 内执行）
        if custom_rules:
            config['custom_rules'] = list(custom_rules)
        rule_kwargs = {'contract_type': contract_type}
        if disabled_rule_ids is not None:
            rule_kwargs['disabled_rule_ids'] = disabled_rule_ids
        if our_side or meta_overrides or effective_scene != 'general':
            rule_kwargs['our_side'] = effective_our_side
            rule_kwargs['business_scene'] = effective_scene
            if meta_overrides:
                rule_kwargs['meta_overrides'] = meta_overrides
        findings = rule_engine.run_rules(review_text, clauses, config, **rule_kwargs)
    except Exception as e:
        step_elapsed = time.perf_counter() - step_start
        _emit_step(on_step, RULE_CHECK, 'failed', str(e), step_elapsed)
        raise RuntimeError(f'审查中断于 {RULE_CHECK}: {e}') from e
    step_elapsed = time.perf_counter() - step_start
    rule_detail = f'发现{len(findings)}处风险'
    trace.append({'step': RULE_CHECK, 'detail': rule_detail, 'elapsed': round(step_elapsed, 2)})
    _emit_step(on_step, RULE_CHECK, 'done', rule_detail, step_elapsed)
    _check_cancel(should_cancel)

    if use_llm:
        # --- LLM_SEMANTIC ---
        step_start = time.perf_counter()
        _emit_step(on_step, LLM_SEMANTIC, 'running', '正在执行大模型语义审查与溯源', 0.0)
        try:
            llm_findings = llm_review.review_clauses(review_text, clauses, ctx, client)
            findings.extend(llm_findings)
            # 重新排序：severity(rank) -> pos
            findings.sort(key=lambda x: (rule_engine.SEVERITY_RANK.get(x.severity, 3), x.pos))
        except Exception as e:
            step_elapsed = time.perf_counter() - step_start
            _emit_step(on_step, LLM_SEMANTIC, 'failed', str(e), step_elapsed)
            raise RuntimeError(f'审查中断于 {LLM_SEMANTIC}: {e}') from e
        step_elapsed = time.perf_counter() - step_start
        sem_detail = f'LLM 新增 {len(llm_findings)} 条语义发现'
        trace.append({'step': LLM_SEMANTIC, 'detail': sem_detail, 'elapsed': round(step_elapsed, 2)})
        _emit_step(on_step, LLM_SEMANTIC, 'done', sem_detail, step_elapsed)

        # 更新 token 和 成本
        if client:
            usage = client.total_usage()
            prompt_tokens = usage.get('prompt_tokens', 0)
            completion_tokens = usage.get('completion_tokens', 0)
            cost = usage.get('cost', 0.0)

    # --- 4. REPORT ---
    _check_cancel(should_cancel)
    step_start = time.perf_counter()
    _emit_step(on_step, REPORT, 'running', '正在汇总生成报告数据', 0.0)
    try:
        high_count = sum(1 for f in findings if f.severity == 'high')
        medium_count = sum(1 for f in findings if f.severity == 'medium')
        low_count = sum(1 for f in findings if f.severity == 'low')

        total_elapsed = time.perf_counter() - total_start_time

        stats = {
            'document_name': os.path.basename(file_path),
            'pages': doc.pages,
            'clause_count': len(clauses),
            'chars': len(review_text),
            'high': high_count,
            'medium': medium_count,
            'low': low_count,
            'prompt_tokens': prompt_tokens,
            'completion_tokens': completion_tokens,
            'cost': round(cost, 4),
            'elapsed_sec': round(total_elapsed, 2),
            'tenant_id': tenant_id or 'default',
        }
        if preprocess_meta is not None:
            stats['stripped_head_chars'] = preprocess_meta['stripped_head_chars']
            stats['stripped_tail_chars'] = preprocess_meta['stripped_tail_chars']
        if stance_ctx or our_side:
            company_part = f" · {stance_company}" if stance_company else ''
            role_part = f"（{stance_role_desc}）" if stance_role_desc else ''
            basis_part = f"（依据：{stance_basis}）" if stance_basis else ''
            stats['stance_note'] = f"我方={effective_our_side}{company_part}{role_part}{basis_part}"

        step_elapsed = time.perf_counter() - step_start
        trace.append({'step': REPORT, 'detail': '生成报告数据', 'elapsed': round(step_elapsed, 2)})
        _emit_step(on_step, REPORT, 'done', '生成报告数据', step_elapsed)

        result = ReviewResult(
            findings=findings,
            clauses=clauses,
            stats=stats,
            trace=trace
        )
        return result
    except Exception as e:
        step_elapsed = time.perf_counter() - step_start
        _emit_step(on_step, REPORT, 'failed', str(e), step_elapsed)
        raise RuntimeError(f'审查中断于 {REPORT}: {e}') from e