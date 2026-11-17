# -*- coding: utf-8 -*-
"""骨架冒烟测试：所有模块可导入、数据类可构造、配置文件合法。"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_imports():
    from core import interfaces, parser, splitter, rule_engine, llm_gateway, quote_verifier, orchestrator
    assert all(m is not None for m in
               [interfaces, parser, splitter, rule_engine, llm_gateway, quote_verifier, orchestrator])


def test_dataclasses():
    from core.interfaces import ParsedDoc, Clause, Finding, LLMResponse, ReviewResult
    d = ParsedDoc('合同文本', 'txt', 1)
    assert d.text == '合同文本' and d.source_type == 'txt' and d.pages == 1
    c = Clause('第五条', '违约责任', 10, 50)
    assert (c.no, c.title, c.start, c.end) == ('第五条', '违约责任', 10, 50)
    f = Finding('r', 'n', 'high', 'c', 'b', '第五条', 'q', 'm', 's')
    assert f.severity == 'high' and f.pos == -1 and f.verified is True
    assert LLMResponse('x', 'm').cost_estimate == 0.0
    assert ReviewResult([], [], {}, []).stats == {}


def test_rules_yaml():
    import yaml
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / 'config' / 'rules.yaml').read_text(encoding='utf-8'))
    assert len(cfg['rules']) == 23, f'规则数应为23，实际{len(cfg["rules"])}'
    ids = [r['id'] for r in cfg['rules']]
    assert len(ids) == len(set(ids)), '规则 id 重复'
    for r in cfg['rules']:
        assert r['type'] in {'numeric_ratio', 'numeric_days', 'rate_wanfen', 'keyword',
                             'jurisdiction', 'ip_check', 'blank', 'amount_mismatch', 'missing',
                             'hardware_mismatch', 'payment_direction', 'price_arithmetic'}, r['id']
        assert r['severity'] in {'high', 'medium', 'low'}, r['id']
        assert 'message' in r and 'suggestion' in r, r['id']


def test_models_yaml():
    import yaml
    cfg = yaml.safe_load((Path(__file__).resolve().parents[1] / 'config' / 'models.yaml').read_text(encoding='utf-8'))
    assert cfg['default_env'] in cfg['envs']
    for env, conf in cfg['envs'].items():
        assert set(conf['models']) == {'flagship', 'flash'}, env
        assert 'base_url' in conf and 'api_key_env' in conf, env


def test_scanned_pdf_guard(tmp_path):
    """扫描件防护：解析字数过少时快速失败给人话，而不是对垃圾文本吐出误导性风险。"""
    from core.orchestrator import run_review
    tiny = tmp_path / '扫描件.txt'
    tiny.write_text('同意', encoding='utf-8')
    try:
        run_review(str(tiny))
        raise AssertionError('应抛 RuntimeError 而非返回半成品')
    except RuntimeError as e:
        assert '扫描件' in str(e) and '审查中断于 PARSE' in str(e)


if __name__ == '__main__':
    test_imports(); print('imports OK')
    test_dataclasses(); print('dataclasses OK')
    test_rules_yaml(); print('rules.yaml OK (23条)')
    test_models_yaml(); print('models.yaml OK')
    test_scanned_pdf_guard(); print('scanned guard OK')
    print('SMOKE PASS')
