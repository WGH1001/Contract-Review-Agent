# -*- coding: utf-8 -*-
"""T70-A 双通道我方立场解析器（确定性公司名匹配 0 Token + Flash LLM 语义识别 + 永不瞎猜兜底）。

解析顺序：
    1. 确定性抽取合同首部甲方 / 乙方 / 居间方名称（前 3000 字）；
    2. Step ① 0 Token 精确匹配：
       - 用户口语描述（stance_input）中命中合同首部公司名，或明确表述「我是甲方/乙方/居间」；
       - 或租户级「我方公司名称（our_company）」在用户未手填冲突描述时直接命中合同首部；
    3. Step ② Flash LLM 解析（仅当 Step ① 未命中且用户填了自由描述时触发）：
       结合合同首部与用户描述输出结构化 JSON（our_party_role / company_name / role_desc）；
       网关异常或无法判断时静默降级返回 resolved=False，绝不猜、绝不阻塞审查发起；
    4. 结果必须经调用方回显给用户确认/修改后再入队审查。
"""
from __future__ import annotations

import json
import re
from typing import Any

VALID_ROLES = ('甲方', '乙方', '居间')

PROMPT_RESOLVE_STANCE = '''你是合同签约立场解析助手。请结合【合同文本节选】与【用户口语化描述】，判断用户属于该合同的哪一方。
规则：
1. our_party_role 只能从 "甲方"、"乙方"、"居间" 或空字符串 "" 中选择；
2. 严禁预设“甲方=采购方、乙方=服务方”的固定假设！现实合同中完全可能出现甲方为服务方/卖方/出租方/发包方、乙方为买方/采购方/承租方/承包方的情况，必须严格依据【合同文本节选】中的称谓与权责归属判断；
3. 若合同通篇使用「出租人/承租人」「发包人/承包人」「采购人/供应商」等专业称谓而未标注甲乙方，可根据正文"以下简称甲方/乙方"或首部双方顺序（通常发起方/出租人/发包人/采购人对应 "甲方"，承接方/承租人/承包人/供应商对应 "乙方"）给出映射，并在 role_desc 中明确写清合同真实称谓（如"出租人""承包人""采购人"）；
4. 只有在合同条款角色/义务/名称与用户描述存在明确对应关系时，才填写 our_party_role、company_name（该方公司/机构名称，没有则填空串）与 role_desc（简短实际业务定位，如"MaaS平台运营方""采购方""出租方""承包人"）；
5. 若信息严重不足（节选里看不出双方谁提供/谁接收或两侧均可能），严禁猜测，必须输出 "our_party_role": ""；
6. 只输出一个 JSON 对象，不要 markdown 围栏以外的任何解释文本。
示例：{"our_party_role":"乙方","company_name":"并行科技（广州）有限公司","role_desc":"MaaS平台运营方"}'''

_CORP_SUFFIX_RE = re.compile(
    r'(?:股份有限公司|有限责任公司|有限公司|集团有限公司|集团|公司|厂|中心|研究院|工作室)$'
)
_CLEAN_TOKEN_RE = re.compile(r'[\s\(\)（）【】\[\]「」"\'“”：:,，。；;、·\-_]+')
_TRAILING_ALIAS_RE = re.compile(r'[（(]\s*(?:以下)?(?:简称|称)[^）)]*[）)].*$')

_EXPLICIT_ROLE_RE = re.compile(
    r'(?:我方|我们|我是|我司|本公司|本单位|己方|这边)\s*(?:是|为|作为|属于|选|站)?\s*(甲方|乙方|居间方?)'
    r'|^(甲方|乙方|居间方?)$'
)


def _normalize_company_name(raw: str) -> str:
    """清理括号说明及标点空白，提取可比对的公司名称。"""
    s = _TRAILING_ALIAS_RE.sub('', (raw or '').strip())
    s = re.split(r'(?:地址|住所|法定代表人|联系人|电话|邮箱|统一社会信用代码)[：:\s]', s)[0]
    return s.strip(' ：:\t\r\n，。；;')


def _strip_corp_core(raw: str) -> str:
    """去掉标点及企业通用后缀（公司/有限公司等），保留核心字号，防“有限公司”误碰。"""
    cleaned = _CLEAN_TOKEN_RE.sub('', _normalize_company_name(raw))
    prev = None
    while cleaned and cleaned != prev:
        prev = cleaned
        cleaned = _CORP_SUFFIX_RE.sub('', cleaned)
    return cleaned


def extract_contract_parties(contract_text: str) -> dict[str, str]:
    """从合同首部（及传入节选，前 8000 字）确定性提取甲方 / 乙方 / 居间方名称映射。

    两轮策略：
    1. 第一轮优先识别显式「甲方 / 乙方 / 居间方（丙方）」，即使甲方为服务方或乙方为采购方也不颠倒；
    2. 第二轮仅在未找到显式甲/乙方时，用行业称谓（采购人/供应商、出租人/承租人、发包人/承包人等）兜底。
    """
    header = (contract_text or '')[:8000]
    parties: dict[str, str] = {}
    strict_patterns = (
        ('甲方', r'(?:甲\s*方|[^\n：:]{1,12}[（(]\s*(?:以下)?(?:简)?称?[“"\']?甲\s*方[”"\']?\s*[）)])(?:[（(][^）)\n]{1,24}[）)])?\s*[：:]\s*([^\n；。]{2,80})'),
        ('乙方', r'(?:乙\s*方|[^\n：:]{1,12}[（(]\s*(?:以下)?(?:简)?称?[“"\']?乙\s*方[”"\']?\s*[）)])(?:[（(][^）)\n]{1,24}[）)])?\s*[：:]\s*([^\n；。]{2,80})'),
        ('居间', r'(?:居间方|丙\s*方(?:[（(][^）)\n]{1,16}[）)])?)(?:[（(][^）)\n]{1,24}[）)])?\s*[：:]\s*([^\n；。]{2,80})'),
    )
    fallback_patterns = (
        ('甲方', r'(?:委托人|委托方|需\s*方|采购人|采购方|买\s*方|买受人|出租人|出租方|发包人|发包方)(?:[（(][^）)\n]{1,24}[）)])?\s*[：:]\s*([^\n；。]{2,80})'),
        ('乙方', r'(?:受托人|受托方|供\s*方|供应商|服务方|销售方|卖\s*方|出卖人|承租人|承租方|承包人|承包方)(?:[（(][^）)\n]{1,24}[）)])?\s*[：:]\s*([^\n；。]{2,80})'),
    )
    for role, pat in strict_patterns:
        m = re.search(pat, header)
        if m:
            comp = _normalize_company_name(m.group(1))
            if comp and not re.match(r'^[_＿\s]+$', comp):
                parties[role] = comp
    for role, pat in fallback_patterns:
        if role in parties:
            continue
        m = re.search(pat, header)
        if m:
            comp = _normalize_company_name(m.group(1))
            if comp and not re.match(r'^[_＿\s]+$', comp):
                parties[role] = comp
    return parties


def _match_company_in_parties(query: str, parties: dict[str, str]) -> tuple[str, str]:
    """检查 query（我方公司名或包含公司名的描述）是否明确命中合同首部某一方。"""
    q_norm = _CLEAN_TOKEN_RE.sub('', query or '')
    q_core = _strip_corp_core(query or '')
    if len(q_norm) < 2:
        return '', ''

    best_role = ''
    best_comp = ''
    best_score = 0

    for role in VALID_ROLES:
        comp = parties.get(role, '')
        if not comp:
            continue
        c_norm = _CLEAN_TOKEN_RE.sub('', comp)
        c_core = _strip_corp_core(comp)
        if not c_core or len(c_core) < 2:
            continue

        score = 0
        if c_norm and (c_norm in q_norm or q_norm in c_norm) and len(min(c_norm, q_norm, key=len)) >= 4:
            score = len(min(c_norm, q_norm, key=len)) + 20
        elif len(c_core) >= 3 and (c_core in q_norm or c_core in q_core):
            score = len(c_core) + 10
        elif len(q_core) >= 4 and q_core in c_norm:
            score = len(q_core)

        if score > best_score:
            best_score = score
            best_role = role
            best_comp = comp

    return best_role, best_comp


def _parse_json_object(content: str) -> dict[str, Any]:
    """容错解析 LLM 返回的首个 JSON 对象；失败返空字典。"""
    txt = (content or '').strip()
    if txt.startswith('```'):
        m = re.search(r'```(?:json)?\s*(.*?)\s*```', txt, re.DOTALL)
        if m:
            txt = m.group(1).strip()
    start = txt.find('{')
    end = txt.rfind('}')
    if start == -1 or end == -1 or end < start:
        return {}
    try:
        obj = json.loads(txt[start:end + 1])
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def _normalize_role(raw_role: str | None) -> str:
    r = (raw_role or '').strip()
    if r == '居间方':
        r = '居间'
    return r if r in VALID_ROLES else ''


def resolve_stance(
    contract_text: str,
    stance_input: str = '',
    tenant_our_company: str = '',
    tenant_our_side: str = '',
    client=None,
) -> dict[str, Any]:
    """两段式立场解析：0-Token 确定性匹配优先，未命中且有自由描述时调 Flash 模型，异常静默兜底。"""
    parties = extract_contract_parties(contract_text)
    desc = (stance_input or '').strip()
    tenant_comp = (tenant_our_company or '').strip()

    # Step ①-a 用户自由描述中直接包含合同首部甲方/乙方/居间方公司名称（0 Token）
    if desc and parties:
        m_role, m_comp = _match_company_in_parties(desc, parties)
        if m_role:
            return {
                'resolved': True,
                'our_party_role': m_role,
                'company_name': m_comp,
                'role_desc': '',
                'stance_source': 'user_desc_deterministic',
                'basis_note': '用户描述与合同首部精确匹配（0 Token）',
                'parties': parties,
            }

    # Step ①-b 用户描述中明确写出角色词（0 Token）
    if desc:
        rm = _EXPLICIT_ROLE_RE.search(desc)
        if rm:
            norm_role = _normalize_role(rm.group(1) or rm.group(2))
            if norm_role:
                return {
                    'resolved': True,
                    'our_party_role': norm_role,
                    'company_name': parties.get(norm_role, ''),
                    'role_desc': '',
                    'stance_source': 'user_desc_deterministic',
                    'basis_note': '用户描述明确指定角色（0 Token）',
                    'parties': parties,
                }

    # Step ①-c 租户级配置「我方公司名称」与合同首部精确匹配（当用户未输入自由描述时 0 Token 自动定立场）
    if not desc and tenant_comp and parties:
        c_role, c_comp = _match_company_in_parties(tenant_comp, parties)
        if c_role:
            return {
                'resolved': True,
                'our_party_role': c_role,
                'company_name': c_comp,
                'role_desc': '租户我方公司自动匹配',
                'stance_source': 'company_match',
                'basis_note': '租户我方公司名与合同首部匹配（0 Token）',
                'parties': parties,
            }

    # Step ② 无自由描述直接退出，不无故调 LLM
    if not desc:
        return {
            'resolved': False,
            'our_party_role': '',
            'company_name': '',
            'role_desc': '',
            'stance_source': 'fallback',
            'basis_note': '未输入自由描述且未匹配租户公司名，沿用默认或手选',
            'parties': parties,
        }

    # Step ③ 调用现有 LLM（flash 档）结合合同文本节选解析；失败静默回退并标明原因
    llm_error = False
    try:
        eff_client = client
        if eff_client is None:
            from core import llm_gateway
            eff_client = llm_gateway.get_llm_client()
        header_excerpt = (contract_text or '')[:5500]
        messages = [
            {'role': 'system', 'content': PROMPT_RESOLVE_STANCE},
            {'role': 'user', 'content': f'【合同文本节选】\n{header_excerpt}\n\n【用户描述】\n{desc}'},
        ]
        rsp = eff_client.chat(messages, model_tier='flash')
        parsed = _parse_json_object(getattr(rsp, 'content', ''))
        role = _normalize_role(parsed.get('our_party_role'))
        if role:
            comp_name = str(parsed.get('company_name') or parties.get(role, '') or '').strip()[:128]
            role_desc = str(parsed.get('role_desc') or '').strip()[:64]
            return {
                'resolved': True,
                'our_party_role': role,
                'company_name': comp_name,
                'role_desc': role_desc,
                'stance_source': 'user_desc_llm',
                'basis_note': '用户描述+LLM识别',
                'parties': parties,
            }
    except Exception:
        llm_error = True

    return {
        'resolved': False,
        'our_party_role': '',
        'company_name': '',
        'role_desc': '',
        'stance_source': 'fallback',
        'basis_note': (
            '立场自动识别调用模型受阻（请检查个人模型配置或服务端 Key），已回退手动选择'
            if llm_error
            else '未能从合同节选与描述中唯一识别我方立场（可尝试输入合同中对应的公司名称），已回退手动选择'
        ),
        'parties': parties,
    }
