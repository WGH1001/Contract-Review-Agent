# -*- coding: utf-8 -*-
"""T83 · 双版本比对历史记录留存与回看专项测试。

覆盖：
    1. POST /api/diff/compare 自动落库返回 record_id，且上传临时文件零残留；
    2. POST /api/diff/assess 传 record_id 按 item_id 合并回写并累加 assess_cost；
    3. 虚拟 token（查无 User/Tenant）外键安全兜底 creator_id=None / tenant_id=None；
       删除关联 ReviewTask 后历史记录仍可完整回看；
    4. 部门隔离（跨部门 list/detail/assess/delete 阻断且 assess 不耗 LLM）与 admin 跨部门比对/查询；
    5. DELETE /api/diff/records/{id} 留审计日志，以及 reset_ledger.py 清空 diff_records。
"""
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend import auth as auth_mod
from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import AuditLog, DiffRecord, ReviewTask, Tenant, User
import backend.routers.diff as diff_router_mod
from backend.worker import TaskWorker
from core.interfaces import LLMResponse
from scripts import reset_ledger


CONTRACT_V1 = """技术服务合同
第一条 服务范围：乙方提供软件系统开发与维护服务。
第二条 付款方式：甲方于验收合格后 30 日内支付合同总价款 100 万元。
第三条 违约责任：任何一方违约应支付合同总价款 10% 的违约金。
"""

CONTRACT_V2 = """技术服务合同
第一条 服务范围：乙方提供软件系统开发、部署与一年期维护服务。
第二条 付款方式：甲方于验收合格后 60 日内支付合同总价款 95 万元。
第三条 违约责任：乙方违约应支付合同总价款 30% 的违约金。
"""


@pytest.fixture()
def t83_env(tmp_path, monkeypatch):
    monkeypatch.setenv('REQUIRE_AUTH', '1')
    db_file = tmp_path / 't83.db'
    uploads_dir = tmp_path / 'uploads'
    uploads_dir.mkdir(parents=True, exist_ok=True)
    db_url = f'sqlite:///{db_file.as_posix()}'
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as s:
        legal = s.query(Tenant).filter_by(code='dept_legal').first()
        sales = s.query(Tenant).filter_by(code='dept_sales').first()
        u_legal = User(
            username='legal_spec', display_name='法务专员A',
            role='specialist', tenant_id=legal.id,
        )
        u_sales = User(
            username='sales_spec', display_name='销售专员B',
            role='specialist', tenant_id=sales.id,
        )
        u_admin = User(
            username='root_admin', display_name='超管',
            role='admin', tenant_id=legal.id,
        )
        s.add_all([u_legal, u_sales, u_admin])
        s.flush()

        p1 = uploads_dir / 'legal_v1.txt'
        p2 = uploads_dir / 'sales_v2.txt'
        p1.write_text(CONTRACT_V1, encoding='utf-8', newline='\n')
        p2.write_text(CONTRACT_V2, encoding='utf-8', newline='\n')
        t_legal = ReviewTask(
            title='法务底稿V1', file_name='legal_v1.txt', file_path=str(p1),
            mode='rules', status='done', tenant_id=legal.id, creator_id=u_legal.id,
        )
        t_sales = ReviewTask(
            title='销售修订V2', file_name='sales_v2.txt', file_path=str(p2),
            mode='rules', status='done', tenant_id=sales.id, creator_id=u_sales.id,
        )
        s.add_all([t_legal, t_sales])
        s.commit()

        ids = {
            'legal_id': legal.id,
            'sales_id': sales.id,
            'u_legal_id': u_legal.id,
            't_legal_id': t_legal.id,
            't_sales_id': t_sales.id,
        }

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    def _hdr(sub: str, role: str, tid):
        tok = auth_mod.create_token(sub, role, tenant_id=tid)
        return {'Authorization': f'Bearer {tok}'}

    return {
        'client': client,
        'SessionLocal': SessionLocal,
        'db_url': db_url,
        'legal_headers': _hdr('legal_spec', 'specialist', ids['legal_id']),
        'sales_headers': _hdr('sales_spec', 'specialist', ids['sales_id']),
        'admin_headers': _hdr('root_admin', 'admin', ids['legal_id']),
        'ghost_headers': _hdr('ghost_user', 'specialist', 99999),
        'tmp_path': tmp_path,
        **ids,
    }


def _upload_files():
    return [
        ('base_file', ('v1.txt', CONTRACT_V1.encode('utf-8'), 'text/plain')),
        ('target_file', ('v2.txt', CONTRACT_V2.encode('utf-8'), 'text/plain')),
    ]


def test_01_compare_persists_record_and_detail_roundtrip(t83_env):
    client = t83_env['client']
    uploads_root = Path(__file__).resolve().parents[1] / 'data' / 'uploads'
    before_files = set(p.name for p in uploads_root.iterdir()) if uploads_root.is_dir() else set()

    resp = client.post(
        '/api/diff/compare',
        data={'run_rule_check': 'true'},
        files=_upload_files(),
        headers=t83_env['legal_headers'],
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    rec_id = data['record_id']
    assert isinstance(rec_id, int) and rec_id > 0

    after_files = set(p.name for p in uploads_root.iterdir()) if uploads_root.is_dir() else set()
    assert after_files == before_files  # 上传临时文件即用即毁，不落生产 data/uploads

    with t83_env['SessionLocal']() as s:
        rec = s.query(DiffRecord).filter_by(id=rec_id).first()
        assert rec is not None
        assert rec.tenant_id == t83_env['legal_id']
        assert rec.creator_id == t83_env['u_legal_id']
        assert rec.creator_name == 'legal_spec'

    lst = client.get('/api/diff/records', headers=t83_env['legal_headers'])
    assert lst.status_code == 200
    assert lst.json()['total'] == 1
    assert lst.json()['items'][0]['id'] == rec_id

    detail = client.get(f'/api/diff/records/{rec_id}', headers=t83_env['legal_headers'])
    assert detail.status_code == 200
    d_json = detail.json()
    assert d_json['id'] == rec_id
    assert d_json['result']['record_id'] == rec_id
    assert len(d_json['result']['items']) == len(data['items'])
    assert d_json['assessments'] == []


def test_02_assess_merges_by_item_id_and_accumulates_cost(t83_env, monkeypatch):
    client = t83_env['client']
    cmp_resp = client.post(
        '/api/diff/compare',
        data={'run_rule_check': 'false'},
        files=_upload_files(),
        headers=t83_env['legal_headers'],
    )
    assert cmp_resp.status_code == 200
    cmp_data = cmp_resp.json()
    rec_id = cmp_data['record_id']
    changed = [i for i in cmp_data['items'] if i['diff_type'] != 'unchanged']
    assert len(changed) >= 2
    it1, it2 = changed[0], changed[1]

    class FakeDiffLlm:
        def __init__(self, item_id, cost, label):
            self.item_id = item_id
            self.cost = cost
            self.label = label

        def chat(self, messages, model_tier='flash'):
            content = (
                f'{{"assessments":[{{"item_id":{self.item_id},"clause_label":"{self.label}",'
                f'"rating":"trap","analysis":"分析{self.item_id}","counter_proposal":"回击{self.item_id}"}}]}}'
            )
            return LLMResponse(
                content=content, model='fake-flash',
                prompt_tokens=100, completion_tokens=50, cost_estimate=self.cost,
            )

    monkeypatch.setattr(
        diff_router_mod, '_resolve_llm_client',
        lambda: FakeDiffLlm(it1['item_id'], 0.0025, '条款1'),
    )
    a1 = client.post(
        '/api/diff/assess',
        json={
            'record_id': rec_id,
            'changed_items': [{
                'item_id': it1['item_id'], 'diff_type': it1['diff_type'],
                'v1_text': it1['v1_text'], 'v2_text': it1['v2_text'],
            }],
        },
        headers=t83_env['legal_headers'],
    )
    assert a1.status_code == 200, a1.text

    monkeypatch.setattr(
        diff_router_mod, '_resolve_llm_client',
        lambda: FakeDiffLlm(it2['item_id'], 0.0015, '条款2'),
    )
    a2 = client.post(
        '/api/diff/assess',
        json={
            'record_id': rec_id,
            'changed_items': [{
                'item_id': it2['item_id'], 'diff_type': it2['diff_type'],
                'v1_text': it2['v1_text'], 'v2_text': it2['v2_text'],
            }],
        },
        headers=t83_env['legal_headers'],
    )
    assert a2.status_code == 200, a2.text

    detail = client.get(f'/api/diff/records/{rec_id}', headers=t83_env['legal_headers']).json()
    saved_ids = [a['item_id'] for a in detail['assessments']]
    assert sorted(saved_ids) == sorted([it1['item_id'], it2['item_id']])
    assert detail['assessed_count'] == 2
    assert detail['assess_model_tier'] == 'flash'
    assert detail['assess_cost'] == pytest.approx(0.004)
    assert detail['assessed_at'] is not None


def test_03_virtual_token_fk_safe_and_deleted_tasks_keep_history(t83_env):
    client = t83_env['client']
    # 1) 虚拟 token（查无 User / Tenant）不抛外键异常
    ghost_resp = client.post(
        '/api/diff/compare',
        data={'run_rule_check': 'false'},
        files=_upload_files(),
        headers=t83_env['ghost_headers'],
    )
    assert ghost_resp.status_code == 200, ghost_resp.text
    ghost_rec_id = ghost_resp.json()['record_id']
    with t83_env['SessionLocal']() as s:
        rec = s.query(DiffRecord).filter_by(id=ghost_rec_id).first()
        assert rec.creator_id is None
        assert rec.tenant_id is None

    # 2) admin 跨部门比对两个历史任务，删掉原 ReviewTask 后比对历史仍可读
    adm_resp = client.post(
        '/api/diff/compare',
        data={
            'base_task_id': str(t83_env['t_legal_id']),
            'target_task_id': str(t83_env['t_sales_id']),
            'run_rule_check': 'false',
        },
        headers=t83_env['admin_headers'],
    )
    assert adm_resp.status_code == 200, adm_resp.text
    adm_rec_id = adm_resp.json()['record_id']

    with t83_env['SessionLocal']() as s:
        s.query(ReviewTask).filter(
            ReviewTask.id.in_([t83_env['t_legal_id'], t83_env['t_sales_id']])
        ).delete()
        s.commit()

    detail = client.get(f'/api/diff/records/{adm_rec_id}', headers=t83_env['admin_headers'])
    assert detail.status_code == 200
    assert detail.json()['base_task_id'] == t83_env['t_legal_id']
    assert detail.json()['target_task_id'] == t83_env['t_sales_id']
    assert detail.json()['result']['base_label'] == '法务底稿V1'


def test_04_tenant_isolation_and_delete_audit_and_reset_ledger(t83_env, monkeypatch):
    client = t83_env['client']
    created = client.post(
        '/api/diff/compare',
        data={'run_rule_check': 'false'},
        files=_upload_files(),
        headers=t83_env['legal_headers'],
    ).json()
    rec_id = created['record_id']

    # 非 admin 跨部门 list / get / delete / assess 均隔离
    assert client.get('/api/diff/records', headers=t83_env['sales_headers']).json()['total'] == 0
    assert client.get(f'/api/diff/records/{rec_id}', headers=t83_env['sales_headers']).status_code == 404
    assert client.delete(f'/api/diff/records/{rec_id}', headers=t83_env['sales_headers']).status_code == 404

    llm_called = {'flag': False}

    def _boom():
        llm_called['flag'] = True
        raise AssertionError('跨部门越权 assess 不应调用 LLM')

    monkeypatch.setattr(diff_router_mod, '_resolve_llm_client', _boom)
    cross_assess = client.post(
        '/api/diff/assess',
        json={
            'record_id': rec_id,
            'changed_items': [{'item_id': 1, 'diff_type': 'modified', 'v1_text': 'a', 'v2_text': 'b'}],
        },
        headers=t83_env['sales_headers'],
    )
    assert cross_assess.status_code == 404
    assert llm_called['flag'] is False

    # 非 admin 不能跨部门比对任务
    assert client.post(
        '/api/diff/compare',
        data={
            'base_task_id': str(t83_env['t_legal_id']),
            'target_task_id': str(t83_env['t_sales_id']),
        },
        headers=t83_env['sales_headers'],
    ).status_code == 404

    # admin 跨部门可见并支持按 tenant_id 筛选
    assert client.get('/api/diff/records', headers=t83_env['admin_headers']).json()['total'] == 1
    assert client.get(
        f"/api/diff/records?tenant_id={t83_env['sales_id']}",
        headers=t83_env['admin_headers'],
    ).json()['total'] == 0

    # 本部门删除留审计
    del_resp = client.delete(f'/api/diff/records/{rec_id}', headers=t83_env['legal_headers'])
    assert del_resp.status_code == 200
    assert del_resp.json() == {'ok': True, 'deleted_id': rec_id}
    assert client.get(f'/api/diff/records/{rec_id}', headers=t83_env['legal_headers']).status_code == 404
    with t83_env['SessionLocal']() as s:
        audit = s.query(AuditLog).filter_by(action='diff_record_delete').first()
        assert audit is not None

    # 再创建一条后验证 reset_ledger.py 清空 diff_records 且保留部门/账号
    created2 = client.post(
        '/api/diff/compare',
        data={'run_rule_check': 'false'},
        files=_upload_files(),
        headers=t83_env['legal_headers'],
    ).json()
    assert created2['record_id'] > 0
    assert reset_ledger.main(['--db-url', t83_env['db_url'], '--yes']) == 0
    with t83_env['SessionLocal']() as s:
        assert s.query(DiffRecord).count() == 0
        assert s.query(Tenant).count() >= 1
        assert s.query(User).count() >= 1
