# -*- coding: utf-8 -*-
"""T3 红线规则引擎 [Gemini-Pro] —— 全系统唯一"确定性判断"层，零 token

实现规格（签名不得修改）：
    load_rules(path=None) -> dict            # 加载 config/rules.yaml
    run_rules(text, clauses, config) -> list[Finding]   # 跑全部规则

规则 type 一共 9 种，逐一实现（规则内容已在 config/rules.yaml，不要改规则文件）：

    1. numeric_ratio  数值百分比比对：
       正则 r'百分之([零一二三四五六七八九十百]{1,8})|([0-9]+(?:\\.[0-9]+)?)\\s*[%％]'
       提取百分比（中文数字用 cn_to_num 转换）；context 正则在命中点前后 ±28 字符窗口内
       命中才有效；val > threshold（从 meta 取，规则里的 threshold 字段是 meta 的键名）则报风险。
    2. numeric_days   付款天数比对：
       正则 r'([0-9]+|[零一二三四五六七八九十百]{1,6})\\s*(?:个)?(?:工作)?日(?:之内?|以内)'；
       同样 context 窗口 ±28；val > threshold 报风险。
    3. rate_wanfen    逾期利率（万分之/千分之）：
       正则 r'(万分之|千分之)\\s*([0-9]+|[零一二三四五六七八九十百]{1,6})'；
       千分之的值 ×10 折算为万分之口径；> threshold 报风险；context 窗口 ±28。
    4. keyword        关键词组：patterns 列表中任一正则命中即报；一条规则聚合为
       一个 Finding（message 列出命中表述，quote 取第一处命中前后 ±25 字符）。
    5. jurisdiction   管辖地比对：
       正则 r'(?:由|提交|向|诉至|移送)\\s*([^\\s，。；、,]{2,22}?)\\s*(?:人民法院|中级法院|法院|仲裁委员会|仲裁委)'；
       捕获地不含 meta.our_city 则报；message 用 {loc} {our_city} 占位。
    6. ip_check       知识产权归属：
       正则 r'知识产权[^。；\\n]{0,30}?归\\s*(甲方|乙方|丙方|对方|双方|各方|各自)'；
       捕获组不在 ('双方','各方','各自') 且 != meta.our_side 则报。
    7. blank          空白栏检测：
       正则 r'_{3,}|＿{2,}|【\\s*】|（\\s*）|\\(\\s*\\)'；命中数>0 报一条，
       message 用 {val}=命中处数，quote 取第一处上下文。
    8. amount_mismatch 大小写金额一致性：
       大写 r'[人民币RMB]{0,3}\\s*([壹贰叁肆伍陆柒捌玖拾佰仟万亿零]{2,})\\s*[元圆]' 用 cn_to_num 转数值；
       小写两个来源：r'[¥￥]\\s*([0-9][0-9,，]*(?:\\.[0-9]+)?)' 和
       r'([0-9][0-9,，]*(?:\\.[0-9]+)?)\\s*(万)?\\s*[元圆]'（万则 ×10000；去千分位逗号）；
       两个集合均非空且交集为空 → 报一条 high，message 用 {upper}/{lower} 占位（数值列表）。
    9. missing        缺失条款：keywords 任一出现在全文则通过（不报）；
       全部未出现 → 报一条，clause_no='全篇'，quote=''。

通用要求：
    a. 每条 Finding：clause_no 用条款定位（按 pos 落在哪个 Clause 的 [start,end) 内，
       取 c.no；不在任何条款内为 '首部'）；pos = 命中位置（missing 类为 -1）；
       message/suggestion 中的 {val}{threshold}{loc}{our_city}{upper}{lower} 占位符要填充。
    b. 返回前排序：severity(high<0,medium<1,low<2) → pos 升序。
    c. 中文数字转换 cn_to_num(s)->int|None 需一并实现（模块内私有函数即可）：
       支持壹贰叁肆伍陆柒捌玖拾佰仟万亿零（大小写归一），如 '伍拾万'->500000，'五十'->50，'三'->3。
    d. 单条规则抛异常不得中断整体：捕获后跳过该规则继续（保证 15 条盲测 100% 出报告）。
    e. 不得引入第三方库（yaml 用于 load_rules）。

验收时我会用埋好 13 处风险的样本合同逐条核对召回。
"""
from pathlib import Path

import yaml

from core.interfaces import Finding, Clause

DEFAULT_RULES_PATH = Path(__file__).resolve().parents[1] / 'config' / 'rules.yaml'

SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def load_rules(path=None) -> dict:
    """加载规则库 YAML，返回 {'meta': {...}, 'rules': [...]}；缺省键补空。"""
    raise NotImplementedError('T3: 由 Gemini 实现')


def run_rules(text: str, clauses: list, config: dict) -> list:
    """对全文执行全部规则，返回排序后的 Finding 列表。

    Args:
        text: 全文纯文本。
        clauses: splitter 产出的条款列表（用于定位 clause_no）。
        config: load_rules 的返回值。
    """
    raise NotImplementedError('T3: 由 Gemini 实现')
