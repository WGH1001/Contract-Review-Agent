# -*- coding: utf-8 -*-
"""T58 单元测试：深度档四工具预算与审查详情切换依赖的任务查询/404 行为。

覆盖：
    1. max 档可完整接力四大工具并 finish；
    2. 档位步数映射 low=2 / high=3 / max=4；
    3. 任务列表按 tenant_id 过滤隔离；
    4. 不存在任务详情返回 404。
"""
from fastapi.testclient import TestClient

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import Tenant, User
import backend.routers.tasks as tasks_router_mod
from backend.worker import TaskWorker, reset_worker
from core.interfaces import LLMResponse
from core.react_agent import _TIER_STEPS, run_legal_qa
from tests.test_react_agent import _make_sample_review_result


class _ScriptedLLMClient:
    """按预设 JSON 依序返回 ReAct 决策，用于零 token 工具链测试。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def chat(self, messages, model_tier='flash'):
        self.calls += 1
        item = self.responses.pop(0)
        return LLMResponse(
            content=item,
            model='fake-glm-flash',
            prompt_tokens=100,
            completion_tokens=50,
            cost_estimate=0.0002,
        )


def test_01_max_tier_runs_all_four_tools_then_finishs():
    """① max 档四工具接力不截断，最终生成完整 answer。"""
    review_res, text = _make_sample_review_result()
    responses = [
        '{"thought":"查法规","action":"search_statutes","action_input":{"query":"违约金","top_k":1},"answer":""}',
        '{"thought":"比对模板","action":"diff_template","action_input":{"contract_type":"采购","clause_text":"第五条 违约责任 违约金为50%。"},"answer":""}',
        '{"thought":"算敞口","action":"calc_exposure","action_input":{"contract_amount":1000000,"penalty_pct":50},"answer":""}',
        '{"thought":"查部门记忆","action":"query_memory","action_input":{},"answer":""}',
        '{"thought":"强制收敛","action":"finish","action_input":{},"answer":"四大工具证据链完整，建议下调违约金。","citations":["第五条"]}',
    ]
    client = _ScriptedLLMClient(responses)
    qa = run_legal_qa(
        "综合评估第五条",
        review_res,
        text,
        client=client,
        max_steps=None,
        reasoning_effort='max',
    )
    # max_steps=4：四次工具调用后由强制收敛生成最终答案，finish 不作为独立 ReActStep
    assert [s.action for s in qa.steps] == [
        'search_statutes',
        'diff_template',
        'calc_exposure',
        'query_memory',
    ]
    assert qa.answer
    assert '第五条' in qa.citations


def test_02_tier_steps_mapping():
    """② T58 档位映射：low=2 / high=3 / max=4。"""
    assert _TIER_STEPS == {'low': 2, 'high': 3, 'max': 4}


def _make_router_env(tmp_path, monkeypatch):
    db_file = tmp_path / 't58_router.db'
    db_url = f'sqlite:///{db_file.as_posix()}'
    engine = init_db(db_url, seed=False)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as session:
        t1 = Tenant(code='dept_a', name='A部门')
        t2 = Tenant(code='dept_b', name='B部门')
        session.add_all([t1, t2])
        session.flush()
        session.add(User(username='u1', display_name='用户1', role='specialist', tenant_id=t1.id))
        session.commit()
        t1_id, t2_id = t1.id, t2.id

    upload_dir = tmp_path / 'uploads'
    upload_dir.mkdir()
    monkeypatch.setattr(tasks_router_mod, '_UPLOAD_DIR', upload_dir)

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    def _upload(file_name: str, tenant_id: int):
        content = (
            '测试合同\n'
            '第一条 标的与价款\n本合同总金额为人民币100万元整，甲方委托乙方提供企业级合同审查系统建设服务，服务范围包括需求调研、系统部署、培训与验收支持。\n'
            '第二条 违约责任\n违约方应支付合同总额20%的违约金，逾期每日按万分之五计息。\n'
            '第三条 交付与验收\n乙方应在合同签订后90日内完成系统部署、培训与验收资料移交，逾期每日按未付金额万分之五支付违约金。\n'
            '第四条 保密义务\n双方对本合同商业秘密负有保密义务，保密期限自签署之日起三年。\n'
            '第五条 争议解决\n提交甲方所在地人民法院诉讼解决。'
        ).encode('utf-8')
        resp = client.post(
            '/api/tasks',
            data={'mode': 'rules', 'tenant_id': str(tenant_id)},
            files=[('files', (file_name, content, 'text/plain'))],
        )
        assert resp.status_code == 200, resp.text

    _upload('A合同.txt', t1_id)
    _upload('B合同.txt', t2_id)
    assert worker.wait_all(timeout=15.0) is True

    return client, worker, SessionLocal, engine, t1_id, t2_id


def test_03_tasks_tenant_filter_and_detail_404(tmp_path, monkeypatch):
    """③ 租户过滤只返回本部门任务；④ 不存在详情返回 404。"""
    client, worker, SessionLocal, engine, t1_id, t2_id = _make_router_env(
        tmp_path, monkeypatch
    )
    try:
        resp = client.get('/api/tasks', params={'tenant_id': t1_id, 'status': 'done'})
        assert resp.status_code == 200
        data = resp.json()
        assert data['total'] == 1
        assert data['items'][0]['tenant_id'] == t1_id
        assert data['items'][0]['file_name'] == 'A合同.txt'

        other = client.get('/api/tasks', params={'tenant_id': t2_id, 'status': 'done'})
        assert other.json()['total'] == 1
        assert other.json()['items'][0]['tenant_id'] == t2_id

        assert client.get('/api/tasks/999999').status_code == 404
    finally:
        worker.shutdown(wait=True)
        reset_worker()
        engine.dispose()
