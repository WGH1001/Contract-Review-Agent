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
import os
from pathlib import Path
import threading
import time
import yaml

from core.interfaces import LLMResponse

CONFIG_PATH = Path(__file__).resolve().parents[1] / 'config' / 'models.yaml'


def get_llm_client(env=None) -> 'LLMClient':
    """按环境名构造客户端；env=None 时取 default_env。"""
    with open(CONFIG_PATH, 'r', encoding='utf-8') as f:
        config = yaml.safe_load(f)

    if env is None:
        env = config.get('default_env')

    env_config = config.get('envs', {}).get(env)
    if not env_config:
        raise ValueError(f"环境中未找到配置: {env}")

    api_key_env = env_config.get('api_key_env')
    api_key = os.environ.get(api_key_env)

    if not api_key:
        raise RuntimeError(f'未配置环境变量 {api_key_env}，禁止将 Key 硬编码进代码')

    return LLMClient(env_config, api_key)


class LLMClient:
    def __init__(self, env_config: dict, api_key: str):
        self.env_config = env_config
        self.api_key = api_key
        self.base_url = env_config.get('base_url')
        self.models = env_config.get('models', {})
        self.pricing = env_config.get('pricing', {})
        self.chat_options = env_config.get('chat_options', {}) or {}
        self._lock = threading.Lock()  # 并发批次下的用量累加保护

        self._usage = {
            'prompt_tokens': 0,
            'completion_tokens': 0,
            'cost': 0.0,
            'calls': 0
        }

        try:
            from openai import OpenAI
            self.client = OpenAI(api_key=self.api_key, base_url=self.base_url)
            self.use_openai = True
        except ImportError:
            import requests
            self.client = requests
            self.use_openai = False

    def chat(self, messages: list, model_tier: str = 'flagship') -> LLMResponse:
        """调用模型并返回 LLMResponse（含 token 与成本计量）。

        Args:
            messages: OpenAI 格式消息列表。
            model_tier: 'flagship' | 'flash'。
        """
        model_name = self.models.get(model_tier)
        if not model_name:
            raise ValueError(f"未找到 model_tier '{model_tier}' 对应的模型名")

        # 配置驱动的附加参数：thinking_budget -> {"thinking": {"type": "enabled", "budget": N}}
        # （智谱该系列模型始终思考不可关闭，用预算档控制推理 token）
        extra_body = {}
        budget = self.chat_options.get('thinking_budget')
        if budget:
            extra_body['thinking'] = {'type': 'enabled', 'budget': int(budget)}

        temperature = 0.2
        max_retries = 1

        for attempt in range(max_retries + 1):
            try:
                if self.use_openai:
                    response = self.client.chat.completions.create(
                        model=model_name,
                        messages=messages,
                        temperature=temperature,
                        extra_body=extra_body
                    )
                    content = response.choices[0].message.content
                    prompt_tokens = response.usage.prompt_tokens
                    completion_tokens = response.usage.completion_tokens
                else:
                    headers = {
                        "Authorization": f"Bearer {self.api_key}",
                        "Content-Type": "application/json"
                    }
                    payload = {
                        "model": model_name,
                        "messages": messages,
                        "temperature": temperature,
                        **extra_body
                    }
                    resp = self.client.post(
                        f"{self.base_url}/chat/completions",
                        headers=headers,
                        json=payload
                    )
                    resp.raise_for_status()
                    data = resp.json()
                    content = data['choices'][0]['message']['content']
                    prompt_tokens = data['usage']['prompt_tokens']
                    completion_tokens = data['usage']['completion_tokens']

                # Calculate cost
                model_pricing = self.pricing.get(model_name, {})
                price_prompt = model_pricing.get('prompt', 0.0)
                price_completion = model_pricing.get('completion', 0.0)

                cost = (prompt_tokens / 1000.0 * price_prompt) + (completion_tokens / 1000.0 * price_completion)

                # Update total usage（并发批次下加锁）
                with self._lock:
                    self._usage['prompt_tokens'] += prompt_tokens
                    self._usage['completion_tokens'] += completion_tokens
                    self._usage['cost'] += cost
                    self._usage['calls'] += 1

                return LLMResponse(
                    content=content,
                    model=model_name,
                    prompt_tokens=prompt_tokens,
                    completion_tokens=completion_tokens,
                    cost_estimate=cost
                )

            except Exception as e:
                if attempt == max_retries:
                    raise RuntimeError(f"API 请求失败重试耗尽: {e}")
                time.sleep(1)  # simple backoff

        raise RuntimeError("不可达状态")

    def total_usage(self) -> dict:
        """返回累计用量 {'prompt_tokens','completion_tokens','cost','calls'}。"""
        return self._usage.copy()