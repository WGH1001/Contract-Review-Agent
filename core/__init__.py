# -*- coding: utf-8 -*-
"""Contract-Review-Agent 核心包。

模块依赖关系（只允许向下依赖，禁止循环）：
    orchestrator -> parser / splitter / rule_engine / llm_gateway / quote_verifier
    rule_engine / quote_verifier -> interfaces
"""
__version__ = '0.1.0'
