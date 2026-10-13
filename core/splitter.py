# -*- coding: utf-8 -*-
"""T2 条款切分器 [Gemini-Pro] —— 本项目的分块基础（替代通用分块器）

实现规格（签名不得修改）：
    split_clauses(text) -> list[Clause]

行为要求：
    1. 主策略——按条款切分：
       - 正则在 MULTILINE 模式下匹配行首条款号：
         pattern = r'^[ \\t\\u3000]*第\\s*([零一二三四五六七八九十百0-9]{1,7})\\s*([条章节])'
       - 命中数 >= 2 时启用：
         a) 每个 Clause：no = 匹配文本 strip 去空格（如 '第五条'）；
            title = 匹配行内 match 之后到行尾的文字，strip 后截取前 24 字；
            start = match.start()；end = 下一个 match 的 start（最后一条到 len(text)）。
         b) 若第一个 match 前还有内容，插入一个 Clause(no='首部', title='', start=0, end=第一个match.start())。
    2. 兜底策略——命中 < 2 条（无条款号的合同）：
       - 按段落（text.split('\\n'）顺序聚合，每累计 >= 400 字符切一块；
       - Clause(no=f'段落{i}', title='', start=块起始偏移, end=块结束偏移)，i 从 1 开始；
       - 偏移按原文字符数累计（段落长度 + 1 个换行符）。
    3. 空 text：返回 [Clause(no='全文', title='', start=0, end=0)]。
    4. 偏移量必须与 text 完全对齐（用 text[start:end] 切片应得到该条款原文）——
       这是后续 quote 溯源定位的根基，验收时会用随机条款抽样校验。

禁止事项：
    - 不得引入第三方库（re/标准库随便用）；
    - 不得修改签名；不得 print。
"""
import re

from core.interfaces import Clause


def split_clauses(text: str) -> list:
    """将合同全文切分为条款列表（含字符偏移量）。

    Args:
        text: 全文纯文本。

    Returns:
        list[Clause]: 按出现顺序排列；详见模块 docstring 行为要求。
    """
    raise NotImplementedError('T2: 由 Gemini 实现')
