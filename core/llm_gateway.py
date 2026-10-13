# -*- coding: utf-8 -*-
"""T5 模型网关 [Gemini-Flash] —— 业务代码与模型/部署形态之间的唯一隔断层

实现规格（签名不得修改）：
    get_llm_client(env=None) -> LLMClient
    LLMClient.chat(messages, model_tier='flagship') -> LLMResponse
    LLMClient.total_usage() -> dict   # 累计用量

行为要求：
    1. 配置驱动：读 config/models.yaml；env 缺省取 default_env。
       envs.<env>.api_key_env 指定的环境变量名里读 API Key；
       环境变量缺失 raise RuntimeError(f'未配置环境变量 {name}，禁止将 Key 硬编码进代码')。
    2. chat()：用 OpenAI 兼容协议调用（dashscope 兼容模式与私有化接口都是 OpenAI 格式）。
       推荐用 openai 官方库（pip install openai）：
           from openai import OpenAI
           client = OpenAI(base_url=..., api_key=...)
           rsp = client.chat.completions.create(model=..., messages=..., temperature=0.2)
       若环境没有 openai 库，允许退化为 requests.post(f'{base_url}/chat/completions', ...)。
       model 按 model_tier ('flagship'|'flash') 从 envs.<env>.models 取。
       temperature 固定 0.2；请求失败重试 1 次后 raise RuntimeError(错误摘要)。
    3. 计量：从 rsp.usage 取 prompt_tokens/completion_tokens；
       cost = prompt/1000*price.prompt + completion/1000*price.completion
       （价格从 envs.<env>.pricing[模型名] 取，缺 pricing 条目则 cost=0）。
       每次调用累加进实例级/模块级累计器，total_usage() 返回
       {'prompt_tokens': int, 'completion_tokens': int, 'cost': float, 'calls': int}。
    4. messages 格式：[{'role': 'system'|'user'|'assistant', 'content': str}, ...] 原样透传。

禁止事项：
    - 不得在代码中出现任何 API Key 字面量；
    - 不得引入 langchain 等框架；
    - 不得修改签名。
"""
from pathlib import Path

import yaml

from core.interfaces import LLMResponse

CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'models.yaml'


def get_llm_client(env=None) -> 'LLMClient':
    """按环境名构造客户端；env=None 时取 default_env。"""
    raise NotImplementedError('T5: 由 Gemini 实现')


class LLMClient:
    def chat(self, messages: list, model_tier: str = 'flagship') -> LLMResponse:
        """调用模型并返回 LLMResponse（含 token 与成本计量）。

        Args:
            messages: OpenAI 格式消息列表。
            model_tier: 'flagship' | 'flash'。
        """
        raise NotImplementedError('T5: 由 Gemini 实现')

    def total_usage(self) -> dict:
        """返回累计用量 {'prompt_tokens','completion_tokens','cost','calls'}。"""
        raise NotImplementedError('T5: 由 Gemini 实现')
