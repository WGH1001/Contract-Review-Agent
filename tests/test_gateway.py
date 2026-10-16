# -*- coding: utf-8 -*-
"""T5 模型网关验收测试——不发起真实 API 调用（零成本）。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

from core.llm_gateway import get_llm_client


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """隔离环境变量，保证测试可复现。"""
    monkeypatch.delenv('ZHIPU_API_KEY', raising=False)
    monkeypatch.delenv('PRIVATE_API_KEY', raising=False)


def test_missing_key_raises():
    with pytest.raises(RuntimeError, match='ZHIPU_API_KEY'):
        get_llm_client('demo')


def test_get_client_with_fake_key(monkeypatch):
    monkeypatch.setenv('ZHIPU_API_KEY', 'sk-test-fake')
    c = get_llm_client('demo')
    # T29 受控演进：models.yaml 双档统一 glm-5.3-flash（提速调优）
    assert c.models['flagship'] == 'glm-5.3-flash'
    assert c.models['flash'] == 'glm-5.3-flash'
    assert c.total_usage() == {'prompt_tokens': 0, 'completion_tokens': 0, 'cost': 0.0, 'calls': 0}


def test_default_env(monkeypatch):
    monkeypatch.setenv('ZHIPU_API_KEY', 'sk-test-fake')
    c = get_llm_client()  # 缺省取 default_env=demo
    assert c.base_url.startswith('https://open.bigmodel.cn')


def test_invalid_env(monkeypatch):
    monkeypatch.setenv('ZHIPU_API_KEY', 'sk-test-fake')
    with pytest.raises((ValueError, KeyError, RuntimeError)):
        get_llm_client('no_such_env')


def test_invalid_tier_fails_before_request(monkeypatch):
    """非法 model_tier 必须在发请求前就报错（不耗 token）。"""
    monkeypatch.setenv('ZHIPU_API_KEY', 'sk-test-fake')
    c = get_llm_client('demo')
    with pytest.raises(ValueError):
        c.chat([{'role': 'user', 'content': 'hi'}], model_tier='premium')


def test_no_key_literal_in_source():
    """源码中不允许出现任何 Key 字面量。"""
    src = (Path(__file__).resolve().parents[1] / 'core' / 'llm_gateway.py').read_text(encoding='utf-8')
    import re
    assert not re.search(r'sk-[A-Za-z0-9\-_]{20,}', src), '检测到疑似 API Key 硬编码'
    assert 'api_key="' not in src and "api_key='" not in src


if __name__ == '__main__':
    sys.exit(pytest.main([__file__, '-v']))
