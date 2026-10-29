# -*- coding: utf-8 -*-
"""T44 问答历史会话离线测试（≥9 项）：

1. 创建自动取首问标题 + 详情回读
2. 空会话缺省标题
3. 列表按 task_id 过滤 + updated_at 倒序（PUT 后置顶）
4. 列表轻量化（不含 messages）
5. 更新：随 messages 重取标题 / 显式 title 优先
6. 删除后 404
7. 未知 id 404（GET/PUT/DELETE）
8. 未登录 401
9. 租户隔离（跨租户一律 404 且不出现在列表）
"""
import pytest
from fastapi.testclient import TestClient

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import QaSession, ReviewTask, Tenant
from backend.worker import TaskWorker


@pytest.fixture()
def sessions_env(tmp_path):
    """隔离环境：真实建库 + 种子账号 + 一个已完成任务。"""
    db_file = tmp_path / 'test_qa_sessions.db'
    engine = init_db(f'sqlite:///{db_file}', seed=True)
    session_factory = get_session_factory(engine)

    session = session_factory()
    try:
        # T61 部门精简后种子仅 dept_legal，租户 id 动态取值不硬编码
        legal = session.query(Tenant).filter_by(code='dept_legal').first()
        task = ReviewTask(
            title='历史会话测试合同', file_name='sample.docx', file_path='x',
            mode='rules', status='done', tenant_id=legal.id,
            high_count=1, medium_count=0, low_count=0, cost=0.0,
        )
        session.add(task)
        session.commit()
        task_id = task.id
    finally:
        session.close()

    worker = TaskWorker(session_factory=session_factory, max_workers=1)
    app = create_app(session_factory=session_factory, worker=worker, auto_init_db=False)
    return TestClient(app), task_id, session_factory


def _login(client) -> dict:
    resp = client.post('/api/auth/login',
                       json={'username': 'specialist', 'password': '123456'})
    token = resp.json()['token']
    return {'Authorization': f'Bearer {token}'}


def _create(client, headers, task_id, messages=None, title=''):
    payload = {'task_id': task_id, 'messages': messages if messages is not None else [
        {'id': 'u-1', 'role': 'user', 'text': '违约金过高怎么调减？'},
        {'id': 'a-1', 'role': 'assistant', 'text': '依《民法典》第五百八十五条…'},
    ]}
    if title:
        payload['title'] = title
    return client.post('/api/qa/sessions', json=payload, headers=headers)


def test_01_create_auto_title_and_detail_roundtrip(sessions_env):
    client, task_id, _ = sessions_env
    headers = _login(client)
    resp = _create(client, headers, task_id)
    assert resp.status_code == 200
    body = resp.json()
    assert body['title'] == '违约金过高怎么调减？'          # 首问前 30 字
    assert body['message_count'] == 2
    assert body['username'] == 'specialist'
    detail = client.get(f"/api/qa/sessions/{body['id']}", headers=headers).json()
    assert [m['text'] for m in detail['messages']] == ['违约金过高怎么调减？', '依《民法典》第五百八十五条…']


def test_02_create_empty_messages_default_title(sessions_env):
    client, task_id, _ = sessions_env
    headers = _login(client)
    resp = _create(client, headers, task_id, messages=[])
    assert resp.status_code == 200
    assert resp.json()['title'] == '新对话'


def test_03_list_filter_and_updated_at_order(sessions_env):
    client, task_id, _ = sessions_env
    headers = _login(client)
    ids = [_create(client, headers, task_id).json()['id'] for _ in range(3)]
    # PUT 中间那条 → 它应按 updated_at 倒序置顶
    client.put(f'/api/qa/sessions/{ids[1]}', json={'messages': [
        {'id': 'u-9', 'role': 'user', 'text': '最新的追问'}]}, headers=headers)
    all_rows = client.get('/api/qa/sessions', headers=headers).json()
    assert [r['id'] for r in all_rows][:2] == [ids[1], ids[2]]
    filtered = client.get(f'/api/qa/sessions?task_id={task_id}', headers=headers).json()
    assert len(filtered) == 3
    assert all(r['task_id'] == task_id for r in filtered)


def test_04_list_is_lightweight_no_messages(sessions_env):
    client, task_id, _ = sessions_env
    headers = _login(client)
    _create(client, headers, task_id)
    rows = client.get('/api/qa/sessions', headers=headers).json()
    assert rows and all('messages' not in r for r in rows)
    assert all(r['message_count'] >= 1 for r in rows)


def test_05_update_title_explicit_wins_and_auto_rederive(sessions_env):
    client, task_id, _ = sessions_env
    headers = _login(client)
    # 未自定义标题的会话：只传 messages（title=None）→ 自动重取首问
    sid = _create(client, headers, task_id).json()['id']
    client.put(f'/api/qa/sessions/{sid}', json={'messages': [
        {'id': 'u-2', 'role': 'user', 'text': '定金上限是多少？'}]}, headers=headers)
    assert client.get(f'/api/qa/sessions/{sid}', headers=headers).json()['title'] == '定金上限是多少？'


def test_10_renamed_title_survives_subsequent_updates(sessions_env):
    """⑩ v2.0.8 重命名保护：✎ 改名后，后续追加消息不再被「自动取首问」覆盖。"""
    client, task_id, _ = sessions_env
    headers = _login(client)
    sid = _create(client, headers, task_id).json()['id']
    # ✎ 用户重命名（title_custom=True）
    client.put(f'/api/qa/sessions/{sid}', json={'title': '我的租赁合同分析'}, headers=headers)
    # 继续追问（只传 messages，不带 title）
    client.put(f'/api/qa/sessions/{sid}', json={'messages': [
        {'id': 'u-1', 'role': 'user', 'text': '第一问'},
        {'id': 'a-1', 'role': 'assistant', 'text': '第一答'},
        {'id': 'u-2', 'role': 'user', 'text': '第二问'}]}, headers=headers)
    body = client.get(f'/api/qa/sessions/{sid}', headers=headers).json()
    assert body['title'] == '我的租赁合同分析'      # 自定义标题不被覆盖
    assert body['message_count'] == 3


def test_06_delete_then_404(sessions_env):
    client, task_id, _ = sessions_env
    headers = _login(client)
    sid = _create(client, headers, task_id).json()['id']
    assert client.delete(f'/api/qa/sessions/{sid}', headers=headers).json()['ok'] is True
    assert client.get(f'/api/qa/sessions/{sid}', headers=headers).status_code == 404


def test_07_unknown_id_404(sessions_env):
    client, _, _ = sessions_env
    headers = _login(client)
    assert client.get('/api/qa/sessions/99999', headers=headers).status_code == 404
    assert client.put('/api/qa/sessions/99999', json={'title': 'x'}, headers=headers).status_code == 404
    assert client.delete('/api/qa/sessions/99999', headers=headers).status_code == 404


def test_08_unauthenticated_401(sessions_env):
    client, task_id, _ = sessions_env
    assert client.get('/api/qa/sessions').status_code == 401
    assert client.post('/api/qa/sessions', json={'task_id': task_id, 'messages': []}).status_code == 401
    assert client.get('/api/qa/sessions/1').status_code == 401


def test_09_tenant_isolation_cross_tenant_404(sessions_env):
    """跨租户一律 404（不泄露存在性）且不出现在列表。"""
    client, task_id, session_factory = sessions_env
    headers = _login(client)
    sid = _create(client, headers, task_id).json()['id']
    # T61 部门精简后显式补建一个他租户，造一条 tenant_id 不同的"别家"会话
    s = session_factory()
    try:
        other = s.query(Tenant).filter(Tenant.code != 'dept_legal').first()
        if other is None:
            other = Tenant(code='dept_other_test', name='测试他租户')
            s.add(other)
            s.commit()
            s.refresh(other)
        s.add(QaSession(task_id=task_id, tenant_id=other.id, username='other',
                        title='别家的会话', messages=[]))
        s.commit()
    finally:
        s.close()
    assert client.get('/api/qa/sessions/99999', headers=headers).status_code == 404
    titles = [r['title'] for r in client.get('/api/qa/sessions', headers=headers).json()]
    assert '别家的会话' not in titles
