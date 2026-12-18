# -*- coding: utf-8 -*-
"""T84 · 自定义模型计价与三处用户客户端构造统一收口专项测试。

覆盖：
    1. user_llm.py / qa.py / model_config.py 三处统一经 build_client_from_user_config 构造且无重复屏蔽逻辑；
    2. build_user_pricing_map：单位元/百万 Tokens，model_flash == model_flagship 时合并非零单价；
    3. 非零单价注入 LLMClient 后 _calc_and_record_usage 按元/百万 Tokens 精确计费（unit: per_1k 兼容旧口径）；默认 0 时 cost==0.0；
    4. PUT /api/model-config/my 拒绝负数、NaN、Infinity、bool 单价（422）；
    5. 旧库缺少 4 个单价列时 _run_lightweight_migrations 幂等补列并回填 0.0。
"""
import inspect
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, text

from backend import auth as auth_mod
from backend.database import _run_lightweight_migrations, get_session_factory, init_db
from backend.main import create_app
from backend.models import Tenant, User, UserModelConfig
from backend.routers import model_config as model_cfg_mod, qa as qa_router_mod
from backend.utils import user_llm as user_llm_mod
from backend.worker import TaskWorker
import core.llm_gateway as llm_gateway_mod
from core.llm_gateway import LLMClient, build_client_from_user_config, build_user_pricing_map


@pytest.fixture()
def t84_env(tmp_path, monkeypatch):
    monkeypatch.setenv('REQUIRE_AUTH', '1')
    monkeypatch.setenv('AUTH_SECRET', 't84-test-secret')
    db_file = tmp_path / 't84.db'
    engine = init_db(f'sqlite:///{db_file.as_posix()}', seed=True)
    SessionLocal = get_session_factory(engine)
    with SessionLocal() as s:
        legal = s.query(Tenant).filter_by(code='dept_legal').first()
        u = User(
            username='price_user', display_name='计价测试员',
            role='specialist', tenant_id=legal.id,
        )
        s.add(u)
        s.commit()
        uid, tid = u.id, legal.id
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)
    tok = auth_mod.create_token('price_user', 'specialist', tenant_id=tid)
    return {
        'client': client,
        'SessionLocal': SessionLocal,
        'headers': {'Authorization': f'Bearer {tok}'},
        'user_id': uid,
    }


def test_01_three_builders_unified_and_compat_with_llm_client_init(monkeypatch):
    # 源码无重复环境 dict 拼接分支
    for mod in (qa_router_mod, model_cfg_mod, user_llm_mod):
        src = inspect.getsource(mod)
        assert "'provider': 'user_custom'" not in src

    captured = {}

    def fake_init(self, env_config, api_key):
        captured['env_config'] = env_config
        captured['api_key'] = api_key
        self.models = env_config['models']
        self.pricing = env_config['pricing']
        self.chat_options = env_config.get('chat_options', {})
        self.supports_reasoning_effort = True
        self._usage = {'prompt_tokens': 0, 'completion_tokens': 0, 'cost': 0.0, 'calls': 0}

    def fake_chat(self, messages, model_tier='flagship', max_tokens=None, reasoning_effort=None):
        captured['last_effort'] = reasoning_effort
        return SimpleNamespace(content='ok')

    monkeypatch.setattr(LLMClient, '__init__', fake_init)
    monkeypatch.setattr(LLMClient, 'chat', fake_chat)

    pricing = build_user_pricing_map(
        model_flash='my-flash',
        model_flagship='my-pro',
        flash_prompt_price=2.0,
        flash_completion_price=8.0,
        flagship_prompt_price=10.0,
        flagship_completion_price=30.0,
    )
    cli = build_client_from_user_config(
        base_url='https://api.example.com/v1',
        api_key='sk-test-1234',
        model_flash='my-flash',
        model_flagship='my-pro',
        supports_reasoning_effort=False,
        pricing=pricing,
    )
    assert captured['env_config']['pricing']['my-flash'] == {'prompt': 2.0, 'completion': 8.0}
    assert captured['env_config']['pricing']['my-pro'] == {'prompt': 10.0, 'completion': 30.0}
    assert cli.supports_reasoning_effort is False
    cli.chat([{'role': 'user', 'content': 'hi'}], model_tier='flash', reasoning_effort='max')
    assert captured['last_effort'] is None  # 由统一入口屏蔽 reasoning_effort


def test_02_same_model_price_merge_and_exact_gateway_cost():
    merged = build_user_pricing_map(
        model_flash='same-model',
        model_flagship='same-model',
        flash_prompt_price=2.0,
        flash_completion_price=0.0,
        flagship_prompt_price=0.0,
        flagship_completion_price=8.0,
    )
    assert merged == {'same-model': {'prompt': 2.0, 'completion': 8.0}}

    cli = build_client_from_user_config(
        base_url='https://api.example.com/v1',
        api_key='sk-test-price',
        model_flash='same-model',
        model_flagship='same-model',
        supports_reasoning_effort=True,
        pricing=merged,
    )
    cost = cli._calc_and_record_usage('same-model', prompt_tokens=1500, completion_tokens=500)
    # 默认口径元/百万 Tokens：1500/1_000_000 * 2.0 + 500/1_000_000 * 8.0 = 0.003 + 0.004 = 0.007
    assert cost == pytest.approx(0.007)
    assert cli.total_usage()['cost'] == pytest.approx(0.007)

    # 兼容旧口径：pricing.unit 标注为 per_1k（含大小写与空白）时按 /1000 计费，结果等价
    cli_per_1k = build_client_from_user_config(
        base_url='https://api.example.com/v1',
        api_key='sk-test-price-legacy',
        model_flash='same-model',
        model_flagship='same-model',
        supports_reasoning_effort=True,
        pricing={
            'currency': 'CNY',
            'unit': '  PER_1K ',
            'same-model': {'prompt': 0.002, 'completion': 0.008},
        },
    )
    legacy_cost = cli_per_1k._calc_and_record_usage('same-model', prompt_tokens=1500, completion_tokens=500)
    assert legacy_cost == pytest.approx(0.007)

    # 脏配置：非字典模型条目 / unit 元数据键均不报错且按零单价或默认百万口径处理
    cli_dirty = build_client_from_user_config(
        base_url='https://api.example.com/v1',
        api_key='sk-test-price-dirty',
        model_flash='same-model',
        pricing={'unit': ' per_1m ', 'same-model': 'dirty'},
    )
    assert cli_dirty._calc_and_record_usage('same-model', 2000, 1000) == 0.0
    assert cli_dirty._calc_and_record_usage('unit', 2000, 1000) == 0.0

    cli_zero = build_client_from_user_config(
        base_url='https://api.example.com/v1',
        api_key='sk-test-zero',
        model_flash='same-model',
    )
    assert cli_zero._calc_and_record_usage('same-model', 2000, 1000) == 0.0


def test_03_api_save_roundtrip_and_invalid_price_rejected(t84_env):
    client = t84_env['client']
    headers = t84_env['headers']

    ok_save = client.put(
        '/api/model-config/my',
        json={
            'provider_name': '测试平台',
            'base_url': 'https://api.example.com/v1',
            'api_key': 'sk-price-roundtrip-9999',
            'model_flash': 'm-flash',
            'model_flagship': 'm-pro',
            'supports_reasoning_effort': False,
            'flash_prompt_price': 0.028571,
            'flash_completion_price': 4.5,
            'flagship_prompt_price': 5.0,
            'flagship_completion_price': 15.0,
            'enabled': True,
        },
        headers=headers,
    )
    assert ok_save.status_code == 200, ok_save.text
    saved = ok_save.json()
    assert saved['flash_prompt_price'] == pytest.approx(0.028571)
    assert saved['flash_completion_price'] == pytest.approx(4.5)
    assert saved['flagship_prompt_price'] == pytest.approx(5.0)
    assert saved['flagship_completion_price'] == pytest.approx(15.0)

    got = client.get('/api/model-config/my', headers=headers).json()
    assert got['flagship_completion_price'] == pytest.approx(15.0)

    # 通过 user_llm 与 qa 两处统一解析出的客户端均携带精确单价（含 6 位小数低价模型）
    u_cli = user_llm_mod.resolve_user_llm_client_by_user_id(t84_env['SessionLocal'], t84_env['user_id'])
    assert u_cli is not None
    assert u_cli.pricing['m-flash'] == {'prompt': 0.028571, 'completion': 4.5}
    assert u_cli.pricing['m-pro'] == {'prompt': 5.0, 'completion': 15.0}

    qa_cli, qa_effort = qa_router_mod._resolve_user_custom_client(
        t84_env['SessionLocal'], {'sub': 'price_user'},
    )
    assert qa_cli is not None and qa_effort is False
    assert qa_cli.pricing['m-flash'] == {'prompt': 0.028571, 'completion': 4.5}

    # 非法单价：负数 / NaN / Infinity / bool 全部 422
    base_payload = {
        'provider_name': '测试平台',
        'base_url': 'https://api.example.com/v1',
        'model_flash': 'm-flash',
    }
    for bad_val in (-0.01, True, 'NaN', 'Infinity', '-Infinity'):
        r = client.put(
            '/api/model-config/my',
            content=json.dumps({**base_payload, 'flash_prompt_price': bad_val}),
            headers={**headers, 'Content-Type': 'application/json'},
        )
        assert r.status_code == 422, f'bad_val={bad_val!r} should be 422, got {r.status_code}'


def test_04_lightweight_migration_adds_pricing_columns_and_backfills(tmp_path):
    legacy_db = tmp_path / 'legacy_cfg.db'
    eng = create_engine(f'sqlite:///{legacy_db.as_posix()}')
    with eng.connect() as conn:
        conn.execute(text(
            """
            CREATE TABLE user_model_configs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL UNIQUE,
                provider_name VARCHAR(64) NOT NULL,
                base_url VARCHAR(256) NOT NULL,
                api_key_cipher TEXT NOT NULL,
                model_flash VARCHAR(128) NOT NULL,
                model_flagship VARCHAR(128) NOT NULL,
                supports_reasoning_effort BOOLEAN NOT NULL DEFAULT 0,
                enabled BOOLEAN NOT NULL DEFAULT 1,
                created_at DATETIME,
                updated_at DATETIME
            )
            """
        ))
        conn.execute(text(
            "INSERT INTO user_model_configs "
            "(user_id, provider_name, base_url, api_key_cipher, model_flash, model_flagship, supports_reasoning_effort, enabled) "
            "VALUES (1, 'old', 'https://api.old.com', 'cipher', 'f1', 'p1', 0, 1)"
        ))
        conn.commit()

    # 幂等执行两次迁移
    _run_lightweight_migrations(eng)
    _run_lightweight_migrations(eng)

    with eng.connect() as conn:
        row = conn.execute(text(
            "SELECT flash_prompt_price, flash_completion_price, flagship_prompt_price, flagship_completion_price "
            "FROM user_model_configs WHERE user_id = 1"
        )).fetchone()
    assert row == (0.0, 0.0, 0.0, 0.0)
