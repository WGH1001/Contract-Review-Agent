# -*- coding: utf-8 -*-
"""T6 中文归一化 + Quote 溯源校验 [Gemini-Pro] —— 0 token 防幻觉核心

实现规格（签名不得修改）：
    normalize_zh(text) -> str
    verify_quote(quote, source_text, threshold=0.90) -> bool

行为要求：
    1. normalize_zh(text) 归一化（顺序执行）：
       a) 去除所有空白字符（空格、\\t、\\n、\\r、\\u3000 全角空格）；
       b) 全角转半角：ASCII 范围全角字符 -0xFEE0 偏移（'：'->':', '（）'->'()' 等）；
       c) 中文标点归一映射：'"'" '"\'' -> '"'，'''，'\'' -> '\\''，'，'->',',
          '。'->'.'，'；'->';'，'？'->'?'，'！'->'!'，'——'->'-'，'…'->'.'，'·'->'.'；
       d) 中文数字保留原样（不做数值转换）；
       e) 返回处理后字符串。
    2. verify_quote(quote, source_text, threshold)：
       a) quote 或 source 归一化后为空 -> False；
       b) 第一级：normalize_zh(quote) in normalize_zh(source_text) -> True；
       c) 第二级（子串失败时的模糊兜底）：对归一化后的 quote 与 source 做滑动窗口
          difflib.SequenceMatcher 相似度，取最大值 >= threshold -> True；
          窗口长度 = len(quote_norm)，步长 = max(1, len(quote_norm)//2)，
          source 过长（>100000 字符）时跳过模糊级直接 False（性能保护）；
       d) 两级都失败 -> False。
    3. 纯标准库实现（re / difflib / unicodedata 可用），禁止第三方依赖。

设计动机（给 Gemini 的背景）：LLM 引用原文时经常改动全/半角标点、空格、换行，
不做归一化会让"严格防幻觉"变成"无差别拒绝"。本模块保证：真实引用必通过，
编造内容必被拦截。
"""


def normalize_zh(text: str) -> str:
    """中文文本归一化：去空白、全角转半角、标点归一。"""
    raise NotImplementedError('T6: 由 Gemini 实现')


def verify_quote(quote: str, source_text: str, threshold: float = 0.90) -> bool:
    """校验 quote 是否真实来源于 source_text。

    Args:
        quote: LLM 给出的原文摘录。
        source_text: 合同全文。
        threshold: 模糊匹配相似度阈值。
    """
    raise NotImplementedError('T6: 由 Gemini 实现')
