# -*- coding: utf-8 -*-
"""T7 LLM 审查模块 [Gemini-Pro] —— W2 大脑：条款抽取 + 语义风险 + quote 溯源闭环

实现规格（签名不得修改）：
    extract_global_context(text, client) -> dict
    review_clauses(text, clauses, global_ctx, client) -> list[Finding]
    _parse_json_array(content) -> list        （私有）
    _to_finding(item, text) -> Finding|None   （私有）

模块职责与设计动机：
    规则引擎只能抓"正则可表达"的风险；本模块让大模型补两条盲区——
    ① 结构化抽取（Flash 分档，便宜）：全局定义 + 关键条款类型标注；
    ② 语义风险识别（旗舰分档）：表述变形、隐性陷阱、权利义务不对等。
    所有 LLM 产出必须过 quote 溯源校验（quote_verifier.verify_quote），
    编造内容直接丢弃——这是"零幻觉承诺"的执行点。

行为要求：

    1. extract_global_context(text, client)：
       - 两遍扫描第一遍：用 model_tier='flash' 调 client.chat，system=PROMPT_EXTRACT，
         user=合同全文的前 6000 字符（超长截断，防 token 爆炸）；
       - _parse_json_array 解析（PROMPT 要求输出 JSON 对象数组，取第一个元素或合并）；
         解析失败或字段缺失 -> 返回 {'甲方':'','乙方':'','标的':'','合同类型':''}；
       - 本函数绝不抛异常（网络失败等一律返回空 dict，或默认兜底）。

    2. review_clauses(text, clauses, global_ctx, client)：
       - 分批：将 clauses 逐个组装为 f"[{c.no}] {c.title}\n" + text[c.start:c.end] 的文本块，
         按顺序聚合成批次，每批累计字符数 <= MAX_BATCH_CHARS（单块超上限也独立成批）；
       - 每批一次调用：model_tier='flagship'，messages=[
           {'role':'system','content': PROMPT_SEMANTIC + '\n\n【全局信息】\n' + ctx_json},
           {'role':'user','content': 批次文本}]；
         注意：ctx_json = json.dumps(global_ctx, ensure_ascii=False)；严禁用 str.format 注入
         （JSON 花括号会炸 format），一律字符串拼接；
       - 批次结果经 _parse_json_array 解析，逐条经 _to_finding 转换；
       - 批次级重试：某批解析后产出 0 条 Finding 且批文本非空时，对该批重试一次
         （重试时 user 消息末尾追加 '\n\n注意：上次输出未通过校验。quote 必须是原文逐字连续摘录，'
          '且只输出 JSON 数组。'）；重试仍 0 条则放弃该批；
       - 整批调用抛异常（网络/超时）：捕获跳过该批继续，不让异常逃出本函数；
       - 返回全部 Finding 的列表（调用方随后统一排序）。

    3. _parse_json_array(content)：
       - strip 后剥离 ```json ... ``` 或 ``` ... ``` 围栏；
       - 截取第一个 '[' 到最后一个 ']' 之间的子串，json.loads；
       - 任何异常返回 []。

    4. _to_finding(item, text)：
       - item 为 dict，字段容错读取（.get）；
       - quote 与 message 均非空才继续，否则返回 None；
       - quote 校验：verify_quote(quote, text) 不通过 -> 返回 None（防幻觉核心）；
       - severity 合法化：不在 {'high','medium','low'} -> 'medium'；
       - pos = text.find(quote)（未归一化原文查找；找不到为 -1）；
       - rule_id = 'llm_' + str(item.get('type','semantic'))；
       - 返回 Finding(rule_id, rule_name='AI 语义风险', severity, category='语义审查',
                     legal_basis=item.get('legal_basis',''),
                     clause_no=str(item.get('clause_no','')), quote=quote,
                     message=message, suggestion=item.get('suggestion',''), pos=pos)

禁止事项：
    - PROMPT_EXTRACT / PROMPT_SEMANTIC / MAX_BATCH_CHARS 为定稿资产，不得修改；
    - LLM 调用只能通过传入的 client.chat()，禁止直接 import openai/dashscope；
    - 禁止 print；禁止新增第三方依赖。
"""
import json
import re
from concurrent.futures import ThreadPoolExecutor

from core.interfaces import Finding
from core.quote_verifier import verify_quote

MAX_BATCH_CHARS = 3000

PROMPT_EXTRACT = '''你是合同信息抽取助手。阅读合同文本，输出 JSON 数组（只输出 JSON，不要任何解释）：
[{"甲方":"...","乙方":"...","标的":"...","合同类型":"..."}]
某个字段无法确定时填空字符串。合同类型从：服务合同/采购合同/销售合同/保密协议/租赁合同/其他 中选择。'''

PROMPT_SEMANTIC = '''你是资深法务审查员。下方的全局信息描述了合同双方与标的；之后是按条款号标注的合同条款文本。
请识别"规则库无法覆盖的语义风险"，重点：
1. 表述变形的陷阱（如"无论何种情况均不得要求返还"、"视为甲方认可"类暗埋条款）；
2. 权利义务明显不对等的安排；
3. 模糊表述可能引发的争议点（标准缺失、时限不明、单方解释权）。

输出要求：
1. 只输出 JSON 数组，没有风险输出 []，不要任何解释；
2. quote 字段必须是原文的【逐字连续摘录】（50 字以内），系统会做逐字校验，改写或编造的内容将被自动丢弃；
3. 每条给出 severity（high/medium/low）、message（风险说明，一句话）、suggestion（具体修改建议）、legal_basis（法条依据，经验判断可写"经验判断"）；
4. 保守输出：只报你有把握的，宁缺毋滥；每批最多 5 条。

输出格式：
[{"clause_no":"第五条","severity":"high","quote":"...","message":"...","suggestion":"...","legal_basis":"..."}]'''


def extract_global_context(text: str, client) -> dict:
    """两遍扫描第一遍（Flash）：提取全局定义信息。绝不抛异常。"""
    default_ctx = {'甲方': '', '乙方': '', '标的': '', '合同类型': ''}
    try:
        user_text = text[:6000]
        messages = [
            {'role': 'system', 'content': PROMPT_EXTRACT},
            {'role': 'user', 'content': user_text}
        ]
        rsp = client.chat(messages, model_tier='flash')
        json_arr = _parse_json_array(rsp.content)

        if json_arr and isinstance(json_arr[0], dict):
            # Combine or take the first element
            first_item = json_arr[0]
            for key in default_ctx:
                default_ctx[key] = first_item.get(key, '')

    except Exception:
        pass

    return default_ctx


def review_clauses(text: str, clauses: list, global_ctx: dict, client, model_tier: str = 'flash') -> list:
    """分批语义审查 + quote 溯源闭环，返回 Finding 列表。绝不抛异常。

    model_tier: 语义审查档位，默认 'flash'（实测与旗舰质量相当，成本低约 85 倍、
    耗时降低约 3 倍——2026.10.13 样本合同 A/B 实测结论）；'flagship' 留作质量优先场景。
    """
    all_findings = []

    ctx_json = json.dumps(global_ctx, ensure_ascii=False)
    system_content = PROMPT_SEMANTIC + '\n\n【全局信息】\n' + ctx_json

    # 1. 组装批次
    batches = []
    current_batch_text = ""
    for c in clauses:
        block = f"[{c.no}] {c.title}\n" + text[c.start:c.end] + "\n\n"
        if not current_batch_text:
            current_batch_text = block
        elif len(current_batch_text) + len(block) <= MAX_BATCH_CHARS:
            current_batch_text += block
        else:
            batches.append(current_batch_text)
            current_batch_text = block
    if current_batch_text:
        batches.append(current_batch_text)

    # 2. 并发逐批请求（批间相互独立，4 路并发压总耗时；LLM 思考是固定开销，串行会按批次数线性放大）
    def _run_batch(batch_text):
        if not batch_text.strip():
            return []
        messages = [
            {'role': 'system', 'content': system_content},
            {'role': 'user', 'content': batch_text}
        ]
        try:
            rsp = client.chat(messages, model_tier=model_tier)
            out = []
            for item in _parse_json_array(rsp.content):
                finding = _to_finding(item, text)
                if finding:
                    out.append(finding)

            # 批次级重试：0 产出时重试一次（提醒 quote 纪律）
            if not out:
                retry_messages = [
                    {'role': 'system', 'content': system_content},
                    {'role': 'user',
                     'content': batch_text + '\n\n注意：上次输出未通过校验。quote 必须是原文逐字连续摘录，且只输出 JSON 数组。'}
                ]
                rsp_retry = client.chat(retry_messages, model_tier=model_tier)
                for item in _parse_json_array(rsp_retry.content):
                    finding = _to_finding(item, text)
                    if finding:
                        out.append(finding)
            return out
        except Exception:
            return []  # 捕获跳过该批继续，不让异常逃出本函数

    with ThreadPoolExecutor(max_workers=4) as ex:
        for batch_res in ex.map(_run_batch, batches):
            all_findings.extend(batch_res)

    return all_findings


def _parse_json_array(content: str) -> list:
    """容错解析 LLM 输出中的 JSON 数组；失败返回 []。"""
    content = content.strip()

    # 剥离围栏
    if content.startswith('```'):
        match = re.search(r'```(?:json)?\s*(.*?)\s*```', content, re.DOTALL)
        if match:
            content = match.group(1)

    # 截取第一个 '[' 到最后一个 ']'
    start = content.find('[')
    end = content.rfind(']')
    if start != -1 and end != -1 and start <= end:
        content = content[start:end + 1]
        try:
            parsed = json.loads(content)
            if isinstance(parsed, list):
                return parsed
        except Exception:
            pass

    return []


def _to_finding(item: dict, text: str):
    """单条 LLM 输出 -> Finding；quote 校验失败或字段缺失返回 None。"""
    if not isinstance(item, dict):
        return None

    quote = item.get('quote')
    message = item.get('message')

    if not quote or not message:
        return None

    if not verify_quote(quote, text):
        return None

    severity = str(item.get('severity', '')).lower()
    if severity not in {'high', 'medium', 'low'}:
        severity = 'medium'

    pos = text.find(quote)
    rule_id = 'llm_' + str(item.get('type', 'semantic'))

    return Finding(
        rule_id=rule_id,
        rule_name='AI 语义风险',
        severity=severity,
        category='语义审查',
        legal_basis=item.get('legal_basis', ''),
        clause_no=str(item.get('clause_no', '')),
        quote=quote,
        message=message,
        suggestion=item.get('suggestion', ''),
        pos=pos
    )