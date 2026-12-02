# -*- coding: utf-8 -*-
"""T75 单元测试：任务协作式中断 + 取消后删除护栏（纯离线 TestClient）。

覆盖：
    ① 运行中任务中断 → 200 / DB failed('用户中断') / SSE failed 帧 / 零半程 findings；
    ② pending 任务可中断，终态再次中断 409，中断后可删除；
    ③ 运行中删除仍 422；中断并等线程退出后删除 200；
    ④ orchestrator 的 should_cancel 检查点在审查启动前即生效（不解析文件）。
"""
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import ReviewFinding, ReviewTask, Tenant, User
import backend.routers.tasks as tasks_router_mod
import backend.worker as worker_mod
from backend.worker import TaskWorker, reset_worker
import core.feedback as feedback_mod
from core.feedback import init_db as init_fb_db
from core.orchestrator import ReviewCancelled, run_review

SAMPLE_CONTRACT_TEXT = (
    "技术开发与服务合同\n"
    "甲方：北京市星辰数字科技有限公司\n"
    "乙方：上海市云帆智能软件有限公司\n"
    "第一条 乙方为甲方开发合同审查系统。\n"
    "第二条 甲方于验收后180日内付清尾款。\n"
)


@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    """隔离数据库 / 上传目录 / feedback 库 / TaskWorker 的 TestClient 环境。"""
    db_file = tmp_path / "t75_cancel.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=False)
    SessionLocal = get_session_factory(engine)

    with SessionLocal() as session:
        tenant = Tenant(code="dept_legal", name="法务部")
        session.add(tenant)
        session.flush()
        user = User(
            username="specialist",
            display_name="法务专员",
            role="specialist",
            tenant_id=tenant.id,
        )
        session.add(user)
        session.commit()
        tenant_id = tenant.id

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)

    fb_file = tmp_path / "t75_feedback.db"
    init_fb_db(str(fb_file))
    monkeypatch.setattr(feedback_mod, "DB_PATH", fb_file)

    worker = TaskWorker(session_factory=SessionLocal, max_workers=2)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    yield {
        "client": client,
        "worker": worker,
        "SessionLocal": SessionLocal,
        "upload_dir": upload_dir,
        "tenant_id": tenant_id,
        "tmp_path": tmp_path,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def _create_task(api_env, status: str = "pending") -> tuple[int, str]:
    """插入一条任务行（文件放在 uploads 外，删除时不会被清理）。"""
    file_path = (api_env["tmp_path"] / "t75_contract.txt").resolve()
    file_path.write_text(SAMPLE_CONTRACT_TEXT, encoding="utf-8", newline="\n")
    SessionLocal = api_env["SessionLocal"]
    with SessionLocal() as session:
        row = ReviewTask(
            title="T75 中断测试合同",
            file_name=file_path.name,
            file_path=str(file_path),
            mode="rules",
            status=status,
            tenant_id=api_env["tenant_id"],
        )
        session.add(row)
        session.commit()
        return row.id, str(file_path)


def _blocking_run_review(started: threading.Event):
    """模拟长耗时审查：阻塞直到收到中断令牌（或 10 秒兜底超时）。"""

    def _fake(**kwargs):
        started.set()
        should_cancel = kwargs.get("should_cancel")
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            if should_cancel is not None and should_cancel():
                raise ReviewCancelled("用户中断")
            time.sleep(0.01)
        raise RuntimeError("测试超时：未收到中断令牌")

    return _fake


def test_cancel_running_task_marks_failed_and_keeps_no_findings(api_env, monkeypatch):
    """① 运行中中断：接口 200 → DB failed('用户中断') → 线程停止 → 零 findings。"""
    started = threading.Event()
    monkeypatch.setattr(worker_mod, "run_review", _blocking_run_review(started))
    client = api_env["client"]
    worker = api_env["worker"]
    SessionLocal = api_env["SessionLocal"]

    task_id, file_path = _create_task(api_env, status="pending")
    worker.submit_task(
        task_id=task_id,
        file_path=file_path,
        mode="rules",
        tenant_code="dept_legal",
    )
    assert started.wait(5.0) is True

    resp = client.post(f"/api/tasks/{task_id}/cancel")
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["status"] == "failed"

    assert worker.wait_all(10.0) is True

    with SessionLocal() as session:
        row = session.query(ReviewTask).filter_by(id=task_id).first()
        assert row is not None
        assert row.status == "failed"
        assert row.error_msg == "用户中断"
        assert session.query(ReviewFinding).filter_by(task_id=task_id).count() == 0

    latest = worker.broadcaster.latest(task_id)
    assert latest is not None
    assert latest.status == "failed"
    assert latest.error == "用户中断"


def test_cancel_pending_task_then_delete(api_env):
    """② pending 任务可直接中断；终态再次中断 409；中断后可删除。"""
    client = api_env["client"]
    SessionLocal = api_env["SessionLocal"]
    task_id, _ = _create_task(api_env, status="pending")

    resp = client.post(f"/api/tasks/{task_id}/cancel")
    assert resp.status_code == 200
    with SessionLocal() as session:
        row = session.query(ReviewTask).filter_by(id=task_id).first()
        assert row.status == "failed"
        assert row.error_msg == "用户中断"

    # 终态重复中断 → 409
    again = client.post(f"/api/tasks/{task_id}/cancel")
    assert again.status_code == 409

    # 中断后删除 → 200
    deleted = client.delete(f"/api/tasks/{task_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted_task_id"] == task_id


def test_delete_running_task_rejected_then_allowed_after_cancel(api_env, monkeypatch):
    """③ 运行中删除 422；中断并等待线程退出后删除 200（无锁死/复活写入）。"""
    started = threading.Event()
    monkeypatch.setattr(worker_mod, "run_review", _blocking_run_review(started))
    client = api_env["client"]
    worker = api_env["worker"]

    task_id, file_path = _create_task(api_env, status="pending")
    worker.submit_task(
        task_id=task_id,
        file_path=file_path,
        mode="rules",
        tenant_code="dept_legal",
    )
    assert started.wait(5.0) is True

    resp = client.delete(f"/api/tasks/{task_id}")
    assert resp.status_code == 422
    assert "暂不能删除" in resp.json()["detail"]

    cancel_resp = client.post(f"/api/tasks/{task_id}/cancel")
    assert cancel_resp.status_code == 200
    assert worker.wait_all(10.0) is True

    deleted = client.delete(f"/api/tasks/{task_id}")
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True


def test_orchestrator_should_cancel_at_entry(tmp_path):
    """④ should_cancel 命中时在 PARSE 之前抛 ReviewCancelled（不读文件、零半程结果）。"""
    sample = tmp_path / "never_parsed.txt"
    sample.write_text(SAMPLE_CONTRACT_TEXT, encoding="utf-8", newline="\n")

    with pytest.raises(ReviewCancelled):
        run_review(str(sample), use_llm=False, should_cancel=lambda: True)
