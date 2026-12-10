# -*- coding: utf-8 -*-
"""T21 单元测试：FastAPI 核心业务路由 tasks.py + dashboard.py（共 13 个纯离线 TestClient 用例）。"""
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from backend.database import get_session_factory, init_db
from backend.main import create_app
from backend.models import ReviewFinding, ReviewTask, Tenant, User
import backend.routers.tasks as tasks_router_mod
from backend.schemas import CURRENT_STEPS, STEP_STATUSES, TASK_STATUSES
from backend.worker import TaskWorker, reset_worker
import core.feedback as feedback_mod
from core.feedback import init_db as init_fb_db
from core.feedback import load_feedback

SAMPLE_CONTRACT_TEXT = (
    "技术开发与服务合同\n"
    "合同编号：HT-2026-301\n"
    "甲方：北京市星辰数字科技有限公司\n"
    "乙方：上海市云帆智能软件有限公司\n\n"
    "第一条 项目内容与价款\n"
    "乙方为甲方开发企业合同智能体系统，合同总价人民币伍拾万元整（¥480,000.00）。\n\n"
    "第二条 付款与定金\n"
    "甲方于合同签订后支付合同总额30%的定金，尾款于验收合格后180日内付清。\n\n"
    "第三条 知识产权与解除权\n"
    "本合同研发成果的知识产权归甲方所有。甲方有权随时解除本合同，且对间接损失概不负责。\n\n"
    "第四条 违约责任与争议解决\n"
    "任何一方违约应支付合同总额50%的违约金，逾期付款每日按万分之八计息。"
    "因本合同引起的争议提交上海市浦东新区人民法院诉讼解决。\n"
)


@pytest.fixture()
def api_env(tmp_path, monkeypatch):
    """在 tmp_path 下构建完全隔离的数据库、上传目录、feedback 记忆库、TaskWorker 与 FastAPI TestClient。"""
    db_file = tmp_path / "router_test.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=False)
    SessionLocal = get_session_factory(engine)

    # 手工创建 2 个测试租户与 1 个用户
    with SessionLocal() as session:
        t1 = Tenant(code="dept_legal", name="法务部")
        t2 = Tenant(code="dept_sales", name="销售部")
        session.add_all([t1, t2])
        session.flush()
        u1 = User(username="specialist", display_name="法务专员", role="specialist", tenant_id=t1.id)
        session.add(u1)
        session.commit()
        t1_id, t2_id, u1_id = t1.id, t2.id, u1.id

    # 隔离上传目录与 feedback 记忆库
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)

    fb_file = tmp_path / "router_feedback.db"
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
        "fb_file": str(fb_file),
        "t1_id": t1_id,
        "t2_id": t2_id,
        "u1_id": u1_id,
        "tmp_path": tmp_path,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()


def test_health_endpoint(api_env):
    """① 健康检查：GET /api/health -> 200 {'status': 'ok', ...}。"""
    resp = api_env["client"].get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"


def test_upload_single_file_and_persist_done(api_env):
    """② 上传单文件（rules 模式）-> 200 返回 1 个 TaskOut，wait_all 后 DB 为 done，文件落盘 uploads/。"""
    client = api_env["client"]
    worker = api_env["worker"]
    t1_id = api_env["t1_id"]

    files = [("files", ("采购测试合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=files,
    )
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    task_out = items[0]
    assert task_out["file_name"] == "采购测试合同.txt"
    assert task_out["tenant_id"] == t1_id
    assert Path(task_out["file_path"]).exists()

    assert worker.wait_all(timeout=15.0) is True
    detail_resp = client.get(f"/api/tasks/{task_out['id']}")
    assert detail_resp.status_code == 200
    assert detail_resp.json()["task"]["status"] == "done"
    assert len(detail_resp.json()["findings"]) >= 5


def test_upload_batch_files_preserves_order_and_avoids_overwrite(api_env):
    """③ 批量上传 2 个同名文件 -> 返回 2 个 TaskOut 顺序一致、重名自动加后缀防覆盖、全部执行完 done。"""
    client = api_env["client"]
    worker = api_env["worker"]
    t1_id = api_env["t1_id"]

    files = [
        ("files", ("同名合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain")),
        ("files", ("同名合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain")),
    ]
    resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=files,
    )
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 2
    assert items[0]["id"] < items[1]["id"]
    assert items[0]["file_path"] != items[1]["file_path"]
    assert Path(items[0]["file_path"]).exists()
    assert Path(items[1]["file_path"]).exists()

    assert worker.wait_all(timeout=15.0) is True
    for item in items:
        r = client.get(f"/api/tasks/{item['id']}")
        assert r.json()["task"]["status"] == "done"


def test_upload_invalid_mode_422_and_missing_tenant_404(api_env):
    """④ mode 非法返回 422；tenant_id 不存在返回 404。"""
    client = api_env["client"]
    t1_id = api_env["t1_id"]
    files = [("files", ("a.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]

    r_bad_mode = client.post(
        "/api/tasks",
        data={"mode": "invalid_mode", "tenant_id": str(t1_id)},
        files=files,
    )
    assert r_bad_mode.status_code == 422

    r_no_tenant = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": "99999"},
        files=files,
    )
    assert r_no_tenant.status_code == 404


def test_list_tasks_filtering_pagination_and_tenant_isolation(api_env):
    """⑤ & ⑪ 列表过滤与分页：status/keyword/page_size 生效，且 tenant_a 与 tenant_b 任务互不可见。"""
    client = api_env["client"]
    worker = api_env["worker"]
    t1_id = api_env["t1_id"]
    t2_id = api_env["t2_id"]

    client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=[("files", ("阿尔法采购合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))],
    )
    client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=[("files", ("贝塔服务协议.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))],
    )
    client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t2_id)},
        files=[("files", ("销售部专属合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))],
    )
    assert worker.wait_all(timeout=20.0) is True

    # 全量列表
    r_all = client.get("/api/tasks")
    assert r_all.status_code == 200
    assert r_all.json()["total"] == 3

    # 租户隔离：t1 仅 2 条，t2 仅 1 条
    r_t1 = client.get("/api/tasks", params={"tenant_id": t1_id})
    r_t2 = client.get("/api/tasks", params={"tenant_id": t2_id})
    assert r_t1.json()["total"] == 2
    assert r_t2.json()["total"] == 1
    assert r_t2.json()["items"][0]["title"] == "销售部专属合同.txt"

    # keyword 过滤
    r_kw = client.get("/api/tasks", params={"keyword": "阿尔法"})
    assert r_kw.json()["total"] == 1
    assert r_kw.json()["items"][0]["file_name"] == "阿尔法采购合同.txt"

    # status 过滤与非法 status 422
    r_done = client.get("/api/tasks", params={"status": "done"})
    assert r_done.json()["total"] == 3
    r_bad_status = client.get("/api/tasks", params={"status": "unknown_status"})
    assert r_bad_status.status_code == 422

    # 分页 page_size=1
    r_page = client.get("/api/tasks", params={"page": 1, "page_size": 1})
    assert r_page.json()["total"] == 3
    assert len(r_page.json()["items"]) == 1


def test_get_task_detail_sorting_and_404(api_env):
    """⑥ 任务详情：findings 严格按 severity (high->medium->low) 与 pos 升序排列；不存在返回 404。"""
    client = api_env["client"]
    worker = api_env["worker"]
    t1_id = api_env["t1_id"]

    resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=[("files", ("详情排序测试.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))],
    )
    tid = resp.json()[0]["id"]
    assert worker.wait_all(timeout=15.0) is True

    detail = client.get(f"/api/tasks/{tid}").json()
    findings = detail["findings"]
    assert len(findings) >= 5

    rank_map = {"high": 0, "medium": 1, "low": 2}
    sort_keys = [(rank_map[f["severity"]], f["pos"]) for f in findings]
    assert sort_keys == sorted(sort_keys)

    assert client.get("/api/tasks/999999").status_code == 404


def test_sse_stream_progress_and_termination(api_env):
    """⑦ SSE 流收帧：解析每个 'data: {...}' 为 JSON，八字段齐全、progress 单调、末帧 done/100 后自动关闭。"""
    client = api_env["client"]
    worker = api_env["worker"]
    t1_id = api_env["t1_id"]

    resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=[("files", ("SSE测试.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))],
    )
    tid = resp.json()[0]["id"]
    assert worker.wait_all(timeout=15.0) is True

    frames = []
    with client.stream("GET", f"/api/tasks/{tid}/stream") as stream_resp:
        assert stream_resp.status_code == 200
        assert "text/event-stream" in stream_resp.headers["content-type"]
        for line in stream_resp.iter_lines():
            if line.startswith("data: "):
                payload = json.loads(line[len("data: "):])
                frames.append(payload)

    assert len(frames) >= 1
    required_keys = {
        "task_id", "status", "current_step", "step_status",
        "progress", "detail", "elapsed_sec", "error",
    }
    for f in frames:
        assert set(f.keys()) == required_keys
        assert f["status"] in TASK_STATUSES
        assert f["current_step"] in CURRENT_STEPS
        assert f["step_status"] in STEP_STATUSES

    progress_vals = [f["progress"] for f in frames]
    assert progress_vals == sorted(progress_vals)
    assert frames[-1]["status"] == "done"
    assert frames[-1]["progress"] == 100

    # 不存在的 task_id 访问 stream 直接 404
    assert client.get("/api/tasks/888888/stream").status_code == 404


def test_sse_stream_pending_task_emits_waiting_frame_first(api_env):
    """⑪-b 对尚未入队执行的 pending 任务请求 SSE 流，首帧收到 status='pending' 等待帧。"""
    SessionLocal = api_env["SessionLocal"]
    worker = api_env["worker"]
    client = api_env["client"]
    t1_id = api_env["t1_id"]

    with SessionLocal() as session:
        pending_task = ReviewTask(
            title="静态Pending任务",
            file_name="pending.txt",
            file_path="data/uploads/pending.txt",
            mode="rules",
            status="pending",
            tenant_id=t1_id,
        )
        session.add(pending_task)
        session.commit()
        pid = pending_task.id

    # 预先向队列塞一帧 done 使生成器在发出 pending 首帧后能立即收敛结束测试
    from backend.schemas import TaskProgressMessage
    orig_subscribe = worker.broadcaster.subscribe

    def subscribe_with_done_followup(task_id):
        q = orig_subscribe(task_id)
        q.put_nowait(TaskProgressMessage(
            task_id=task_id, status='done', current_step='REPORT',
            step_status='done', progress=100, detail='完成',
        ))
        return q

    worker.broadcaster.subscribe = subscribe_with_done_followup
    try:
        frames = []
        with client.stream("GET", f"/api/tasks/{pid}/stream") as s_resp:
            for line in s_resp.iter_lines():
                if line.startswith("data: "):
                    frames.append(json.loads(line[6:]))
        assert len(frames) == 2
        assert frames[0]["status"] == "pending"
        assert frames[0]["step_status"] == "waiting"
        assert frames[1]["status"] == "done"
    finally:
        worker.broadcaster.subscribe = orig_subscribe


def test_feedback_false_positive_updates_memory_and_recalculates_counts(api_env):
    """⑧ & ⑨ 反馈联动与重算：发 false_positive -> status 变 suppressed、按 Tenant.code 写入记忆库、high_count 减 1；再发 reset -> 恢复 active 且 high_count 加回。"""
    client = api_env["client"]
    worker = api_env["worker"]
    t1_id = api_env["t1_id"]
    fb_file = api_env["fb_file"]

    resp = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t1_id)},
        files=[("files", ("反馈测试合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))],
    )
    tid = resp.json()[0]["id"]
    assert worker.wait_all(timeout=15.0) is True

    detail_before = client.get(f"/api/tasks/{tid}").json()
    orig_high = detail_before["task"]["high_count"]
    high_finding = next(f for f in detail_before["findings"] if f["severity"] == "high")
    fid = high_finding["id"]

    # 1. 发送 false_positive
    fb_resp = client.post(
        f"/api/tasks/{tid}/findings/{fid}/feedback",
        data={"action": "false_positive"},
    )
    assert fb_resp.status_code == 200
    assert fb_resp.json()["status"] == "suppressed"

    # 验证记忆库按租户 code ('dept_legal') 新增了 1 条记录
    mem_rows = load_feedback(db_path=fb_file, tenant_id="dept_legal")
    assert len(mem_rows) == 1
    assert mem_rows[0]["rule_id"] == high_finding["rule_id"]
    assert mem_rows[0]["action"] == "false_positive"

    # 验证该 task 的 high_count 减 1
    detail_after_fp = client.get(f"/api/tasks/{tid}").json()
    assert detail_after_fp["task"]["high_count"] == orig_high - 1

    # 2. 发送 reset 恢复为 active
    reset_resp = client.post(
        f"/api/tasks/{tid}/findings/{fid}/feedback",
        data={"action": "reset"},
    )
    assert reset_resp.status_code == 200
    assert reset_resp.json()["status"] == "active"

    detail_after_reset = client.get(f"/api/tasks/{tid}").json()
    assert detail_after_reset["task"]["high_count"] == orig_high

    # 3. 发送 confirmed
    conf_resp = client.post(
        f"/api/tasks/{tid}/findings/{fid}/feedback",
        data={"action": "confirmed"},
    )
    assert conf_resp.status_code == 200
    assert conf_resp.json()["status"] == "confirmed"


def test_feedback_invalid_action_422_and_wrong_task_404(api_env):
    """⑧-b 非法 action 返回 422，不存在的 finding 或跨 task 访问返回 404。"""
    client = api_env["client"]
    r_bad = client.post("/api/tasks/1/findings/1/feedback", data={"action": "bad_act"})
    assert r_bad.status_code == 422

    r_not_found = client.post("/api/tasks/9999/findings/9999/feedback", data={"action": "reset"})
    assert r_not_found.status_code == 404


def test_dashboard_stats_empty_and_populated(api_env):
    """⑩ 大盘统计：空库返回全 0 不抛错；造数后 24 键齐全、任务计数/成本/findings 分布与 DB 一致、manual_review_min_per_page==8.0。"""
    client = api_env["client"]
    SessionLocal = api_env["SessionLocal"]
    t1_id = api_env["t1_id"]
    t2_id = api_env["t2_id"]

    # 1. 空库查询（用不存在任务的 t2_id 过滤）
    empty_resp = client.get("/api/dashboard/stats", params={"tenant_id": t2_id})
    assert empty_resp.status_code == 200
    empty_data = empty_resp.json()
    assert empty_data["total_tasks"] == 0
    assert empty_data["done_tasks"] == 0
    assert empty_data["total_cost"] == 0.0
    assert empty_data["efficiency"]["manual_review_min_per_page"] == 8.0
    assert empty_data["efficiency"]["saved_minutes"] == 0.0

    # 2. 写入确定性测试数据
    with SessionLocal() as session:
        task_done = ReviewTask(
            title="大盘已完成任务",
            file_name="done.docx",
            file_path="data/uploads/done.docx",
            mode="llm",
            status="done",
            pages=5,
            chars=3000,
            high_count=1,
            medium_count=1,
            low_count=1,
            cost=0.0125,
            elapsed_sec=15.0,
            tenant_id=t1_id,
        )
        task_failed = ReviewTask(
            title="大盘失败任务",
            file_name="fail.pdf",
            file_path="data/uploads/fail.pdf",
            mode="rules",
            status="failed",
            tenant_id=t1_id,
        )
        session.add_all([task_done, task_failed])
        session.flush()

        session.add_all([
            ReviewFinding(
                task_id=task_done.id, rule_id="r1", rule_name="高危项",
                severity="high", message="m1", status="active",
            ),
            ReviewFinding(
                task_id=task_done.id, rule_id="r2", rule_name="中危项",
                severity="medium", message="m2", status="suppressed",
            ),
            ReviewFinding(
                task_id=task_done.id, rule_id="r3", rule_name="低危项",
                severity="low", message="m3", status="confirmed",
            ),
        ])
        session.commit()

    stats_resp = client.get("/api/dashboard/stats")
    assert stats_resp.status_code == 200
    st = stats_resp.json()

    expected_top_keys = {
        "total_tasks", "done_tasks", "failed_tasks", "running_tasks", "pending_tasks",
        "total_cost", "avg_elapsed_sec", "total_pages",
        "high_count", "medium_count", "low_count",
        "active_findings", "suppressed_findings", "confirmed_findings",
        "tenant_breakdown", "efficiency",
    }
    assert set(st.keys()) == expected_top_keys
    assert st["total_tasks"] == 2
    assert st["done_tasks"] == 1
    assert st["failed_tasks"] == 1
    assert st["total_cost"] == pytest.approx(0.0125)
    assert st["avg_elapsed_sec"] == pytest.approx(15.0)
    assert st["total_pages"] == 5
    assert st["high_count"] == 1
    assert st["medium_count"] == 1
    assert st["low_count"] == 1
    assert st["active_findings"] == 1
    assert st["suppressed_findings"] == 1
    assert st["confirmed_findings"] == 1

    eff = st["efficiency"]
    assert set(eff.keys()) == {
        "agent_avg_sec_per_page", "manual_review_min_per_page", "saved_minutes",
    }
    assert eff["agent_avg_sec_per_page"] == pytest.approx(3.0)  # 15.0s / 5 pages
    assert eff["manual_review_min_per_page"] == 8.0
    assert eff["saved_minutes"] == pytest.approx(39.8, abs=0.1)  # 5 * 8 - 15/60 = 39.75 -> 39.8

# ── T30 失败任务重试 / 删除记录 ──────────────────────────────────────

def _make_failed_task(api_env, file_in_uploads: bool = True):
    """辅助：直接插一条 failed 任务行（可选指向 uploads 内真实文件）。"""
    upload_dir = api_env["upload_dir"]
    if file_in_uploads:
        f = upload_dir / "扫描件重试样本.txt"
        f.write_text(SAMPLE_CONTRACT_TEXT, encoding="utf-8", newline="\n")
        fpath = f.resolve().as_posix()
    else:
        fpath = "E:/nonexistent/虚构路径.pdf"
    SessionLocal = api_env["SessionLocal"]
    with SessionLocal() as session:
        row = ReviewTask(
            title="数据中心机房设备采购补充协议（扫描件异常）",
            file_name="扫描件重试样本.txt" if file_in_uploads else "虚构.pdf",
            file_path=fpath,
            mode="rules",
            status="failed",
            error_msg="审查中断于 PARSE：解析所得文本仅 18 字，疑似扫描件",
            tenant_id=api_env["t1_id"],
            creator_id=api_env["u1_id"],
        )
        session.add(row)
        session.commit()
        return row.id


def test_retry_failed_task_requeues_and_completes(api_env):
    """⑭ T30：failed 任务 retry → 重置 pending 重新入队 → 审查跑完 done。"""
    client = api_env["client"]
    worker = api_env["worker"]
    tid = _make_failed_task(api_env)

    resp = client.post(f"/api/tasks/{tid}/retry")
    assert resp.status_code == 200
    out = resp.json()
    assert out["status"] == "pending"
    assert out["error_msg"] is None

    worker.wait_all(timeout=60)
    detail = client.get(f"/api/tasks/{tid}").json()
    assert detail["task"]["status"] == "done"
    assert len(detail["findings"]) > 0
    assert detail["task"]["error_msg"] is None


def test_retry_non_failed_and_missing_file_422(api_env):
    """⑮ T30：done 任务重试 422；源文件不存在的 failed 任务重试 422。"""
    client = api_env["client"]
    worker = api_env["worker"]
    # done 任务不可重试
    files = [("files", ("正常合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post("/api/tasks", data={"mode": "rules", "tenant_id": str(api_env["t1_id"])},
                       files=files)
    done_tid = resp.json()[0]["id"]
    worker.wait_all(timeout=60)
    resp = client.post(f"/api/tasks/{done_tid}/retry")
    assert resp.status_code == 422
    assert "failed" in resp.json()["detail"]
    # 文件缺失的 failed 任务不可重试
    ghost_tid = _make_failed_task(api_env, file_in_uploads=False)
    resp = client.post(f"/api/tasks/{ghost_tid}/retry")
    assert resp.status_code == 422
    assert "源文件已不存在" in resp.json()["detail"]


def test_delete_task_removes_row_and_uploads_file(api_env):
    """⑯ T30：删除 done 任务 → 行消失（findings 级联）+ uploads 文件与
    .ocr.txt 伴生缓存被清理；重复删除 404。"""
    client = api_env["client"]
    worker = api_env["worker"]
    upload_dir = api_env["upload_dir"]
    files = [("files", ("待删除合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post("/api/tasks", data={"mode": "rules", "tenant_id": str(api_env["t1_id"])},
                       files=files)
    tid = resp.json()[0]["id"]
    worker.wait_all(timeout=60)
    # 手工造一个 .ocr.txt 伴生缓存模拟 T29 OCR 产物
    uploaded = next(p for p in upload_dir.iterdir() if p.name == "待删除合同.txt")
    ocr_cache = uploaded.with_name(uploaded.name + ".ocr.txt")
    ocr_cache.write_text("OCR 缓存", encoding="utf-8")

    resp = client.delete(f"/api/tasks/{tid}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert set(data["removed_files"]) == {"待删除合同.txt", "待删除合同.txt.ocr.txt"}
    assert not uploaded.exists() and not ocr_cache.exists()
    # 行与级联 findings 均已删除
    detail = client.get(f"/api/tasks/{tid}")
    assert detail.status_code == 404
    SessionLocal = api_env["SessionLocal"]
    with SessionLocal() as session:
        assert session.query(ReviewFinding).filter_by(task_id=tid).count() == 0
    # 重复删除 404
    assert client.delete(f"/api/tasks/{tid}").status_code == 404


def test_delete_running_pending_422_and_reference_file_kept(api_env):
    """⑰ T30：pending 任务删除 422；uploads 目录外的参照文件删除任务后
    文件保留（防种子/样本误删）。"""
    client = api_env["client"]
    SessionLocal = api_env["SessionLocal"]
    # pending 任务 → 422
    with SessionLocal() as session:
        row = ReviewTask(title="在途任务", file_name="a.txt", file_path="E:/x/a.txt",
                         mode="rules", status="pending", tenant_id=api_env["t1_id"])
        session.add(row)
        session.commit()
        pending_id = row.id
    resp = client.delete(f"/api/tasks/{pending_id}")
    assert resp.status_code == 422
    assert "暂不能删除" in resp.json()["detail"]
    # uploads 外的参照文件：任务删除但文件保留
    outside = api_env["tmp_path"] / "样本参照.docx"
    outside.write_text("样本文本", encoding="utf-8")
    with SessionLocal() as session:
        row = ReviewTask(title="种子任务", file_name="样本参照.docx",
                         file_path=outside.as_posix(), mode="rules", status="failed",
                         tenant_id=api_env["t1_id"])
        session.add(row)
        session.commit()
        seed_id = row.id
    resp = client.delete(f"/api/tasks/{seed_id}")
    assert resp.status_code == 200
    assert resp.json()["removed_files"] == []
    assert outside.exists()


# ── T30 失败任务重试 / 删除记录 ──────────────────────────────────────

def _make_failed_task(api_env, file_in_uploads: bool = True):
    """辅助：直接插一条 failed 任务行（可选指向 uploads 内真实文件）。"""
    upload_dir = api_env["upload_dir"]
    if file_in_uploads:
        f = upload_dir / "扫描件重试样本.txt"
        f.write_text(SAMPLE_CONTRACT_TEXT, encoding="utf-8", newline="\n")
        fpath = f.resolve().as_posix()
    else:
        fpath = "E:/nonexistent/虚构路径.pdf"
    SessionLocal = api_env["SessionLocal"]
    with SessionLocal() as session:
        row = ReviewTask(
            title="数据中心机房设备采购补充协议（扫描件异常）",
            file_name="扫描件重试样本.txt" if file_in_uploads else "虚构.pdf",
            file_path=fpath,
            mode="rules",
            status="failed",
            error_msg="审查中断于 PARSE：解析所得文本仅 18 字，疑似扫描件",
            tenant_id=api_env["t1_id"],
            creator_id=api_env["u1_id"],
        )
        session.add(row)
        session.commit()
        return row.id


def test_retry_failed_task_requeues_and_completes(api_env):
    """⑭ T30：failed 任务 retry → 重置 pending 重新入队 → 审查跑完 done。"""
    client = api_env["client"]
    worker = api_env["worker"]
    tid = _make_failed_task(api_env)

    resp = client.post(f"/api/tasks/{tid}/retry")
    assert resp.status_code == 200
    out = resp.json()
    assert out["status"] == "pending"
    assert out["error_msg"] is None

    worker.wait_all(timeout=60)
    detail = client.get(f"/api/tasks/{tid}").json()
    assert detail["task"]["status"] == "done"
    assert len(detail["findings"]) > 0
    assert detail["task"]["error_msg"] is None


def test_retry_non_failed_and_missing_file_422(api_env):
    """⑮ T30：done 任务重试 422；源文件不存在的 failed 任务重试 422。"""
    client = api_env["client"]
    worker = api_env["worker"]
    # done 任务不可重试
    files = [("files", ("正常合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post("/api/tasks", data={"mode": "rules", "tenant_id": str(api_env["t1_id"])},
                       files=files)
    done_tid = resp.json()[0]["id"]
    worker.wait_all(timeout=60)
    resp = client.post(f"/api/tasks/{done_tid}/retry")
    assert resp.status_code == 422
    assert "failed" in resp.json()["detail"]
    # 文件缺失的 failed 任务不可重试
    ghost_tid = _make_failed_task(api_env, file_in_uploads=False)
    resp = client.post(f"/api/tasks/{ghost_tid}/retry")
    assert resp.status_code == 422
    assert "源文件已不存在" in resp.json()["detail"]


def test_delete_task_removes_row_and_uploads_file(api_env):
    """⑯ T30：删除 done 任务 → 行消失（findings 级联）+ uploads 文件与
    .ocr.txt 伴生缓存被清理；重复删除 404。"""
    client = api_env["client"]
    worker = api_env["worker"]
    upload_dir = api_env["upload_dir"]
    files = [("files", ("待删除合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post("/api/tasks", data={"mode": "rules", "tenant_id": str(api_env["t1_id"])},
                       files=files)
    tid = resp.json()[0]["id"]
    worker.wait_all(timeout=60)
    # 手工造一个 .ocr.txt 伴生缓存模拟 T29 OCR 产物
    uploaded = next(p for p in upload_dir.iterdir() if p.name == "待删除合同.txt")
    ocr_cache = uploaded.with_name(uploaded.name + ".ocr.txt")
    ocr_cache.write_text("OCR 缓存", encoding="utf-8")

    resp = client.delete(f"/api/tasks/{tid}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ok"] is True
    assert set(data["removed_files"]) == {"待删除合同.txt", "待删除合同.txt.ocr.txt"}
    assert not uploaded.exists() and not ocr_cache.exists()
    # 行与级联 findings 均已删除
    detail = client.get(f"/api/tasks/{tid}")
    assert detail.status_code == 404
    SessionLocal = api_env["SessionLocal"]
    with SessionLocal() as session:
        assert session.query(ReviewFinding).filter_by(task_id=tid).count() == 0
    # 重复删除 404
    assert client.delete(f"/api/tasks/{tid}").status_code == 404


def test_delete_running_pending_422_and_reference_file_kept(api_env):
    """⑰ T30：pending 任务删除 422；uploads 目录外的参照文件删除任务后
    文件保留（防种子/样本误删）。"""
    client = api_env["client"]
    SessionLocal = api_env["SessionLocal"]
    # pending 任务 → 422
    with SessionLocal() as session:
        row = ReviewTask(title="在途任务", file_name="a.txt", file_path="E:/x/a.txt",
                         mode="rules", status="pending", tenant_id=api_env["t1_id"])
        session.add(row)
        session.commit()
        pending_id = row.id
    resp = client.delete(f"/api/tasks/{pending_id}")
    assert resp.status_code == 422
    assert "暂不能删除" in resp.json()["detail"]
    # uploads 外的参照文件：任务删除但文件保留
    outside = api_env["tmp_path"] / "样本参照.docx"
    outside.write_text("样本文本", encoding="utf-8")
    with SessionLocal() as session:
        row = ReviewTask(title="种子任务", file_name="样本参照.docx",
                         file_path=outside.as_posix(), mode="rules", status="failed",
                         tenant_id=api_env["t1_id"])
        session.add(row)
        session.commit()
        seed_id = row.id
    resp = client.delete(f"/api/tasks/{seed_id}")
    assert resp.status_code == 200
    assert resp.json()["removed_files"] == []
    assert outside.exists()


def test_delete_task_cleans_qa_sessions_fk(api_env):
    """⑯b T69：任务关联问答历史（qa_sessions 外键）时删除不再 500——
    delete_task 先清 qa_sessions 再删任务行；删除后问答历史一并消失。"""
    client = api_env["client"]
    worker = api_env["worker"]
    SessionLocal = api_env["SessionLocal"]
    files = [("files", ("含问答历史合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post("/api/tasks", data={"mode": "rules", "tenant_id": str(api_env["t1_id"])},
                       files=files)
    tid = resp.json()[0]["id"]
    worker.wait_all(timeout=60)
    # 造一条挂在该任务下的问答历史（模拟 T44 会话持久化）
    from backend.models import QaSession
    with SessionLocal() as session:
        session.add(QaSession(task_id=tid, tenant_id=api_env["t1_id"], username="tester",
                              title="测试会话", messages=[{"role": "user", "text": "这条合同有哪些风险？"}]))
        session.commit()
        assert session.query(QaSession).filter_by(task_id=tid).count() == 1
    # 未修复前此处 ForeignKeyViolation 500；修复后 200
    resp = client.delete(f"/api/tasks/{tid}")
    assert resp.status_code == 200
    assert resp.json()["ok"] is True
    with SessionLocal() as session:
        assert session.query(QaSession).filter_by(task_id=tid).count() == 0


def test_recheck_done_task_in_place(api_env):
    """v2.0.39（方案 A）：done 任务原地重审 → 复用原 task_id、清空旧发现与统计、清去重后重新入队并生成新结果；
    pending/running 任务重新审查 422。"""
    client = api_env["client"]
    worker = api_env["worker"]
    SessionLocal = api_env["SessionLocal"]
    files = [("files", ("重新审查合同.txt", SAMPLE_CONTRACT_TEXT.encode("utf-8"), "text/plain"))]
    resp = client.post("/api/tasks", data={"mode": "rules", "tenant_id": str(api_env["t1_id"])},
                       files=files)
    task_id = resp.json()[0]["id"]
    assert worker.wait_all(timeout=60) is True
    assert task_id in worker._completed_ids
    old_detail = client.get(f"/api/tasks/{task_id}").json()
    old_finding_count = len(old_detail["findings"])
    assert old_finding_count >= 5

    # 预先写入一段虚假旧发现与耗时/成本，验证 recheck 原地重审会彻底重置且不翻倍
    with SessionLocal() as session:
        t_row = session.query(ReviewTask).filter_by(id=task_id).first()
        t_row.cost = 1.23
        t_row.elapsed_sec = 9.9
        session.add(ReviewFinding(
            task_id=task_id, rule_id="stale_rule", rule_name="旧残留风险",
            severity="high", quote="x", message="待清理旧记录", status="active",
        ))
        session.commit()

    recheck = client.post(f"/api/tasks/{task_id}/recheck")
    assert recheck.status_code == 200, recheck.text
    reset_task = recheck.json()
    assert reset_task["id"] == task_id
    assert reset_task["status"] == "pending"
    assert reset_task["current_step"] is None
    assert reset_task["error_msg"] is None
    assert reset_task["elapsed_sec"] is None
    assert reset_task["cost"] == 0.0
    assert reset_task["high_count"] == 0
    assert reset_task["medium_count"] == 0
    assert reset_task["low_count"] == 0
    assert reset_task["version_no"] == 1
    assert reset_task["file_name"] == "重新审查合同.txt"

    assert worker.wait_all(timeout=60) is True
    after_detail = client.get(f"/api/tasks/{task_id}").json()
    assert after_detail["task"]["status"] == "done"
    assert len(after_detail["findings"]) == old_finding_count
    assert all(f["rule_id"] != "stale_rule" for f in after_detail["findings"])

    # 运行中任务不允许重新审查
    with SessionLocal() as session:
        running = ReviewTask(
            title="运行中任务", file_name="a.txt", file_path="E:/x/a.txt",
            mode="rules", status="running", tenant_id=api_env["t1_id"],
        )
        session.add(running)
        session.commit()
        running_id = running.id
    rejected = client.post(f"/api/tasks/{running_id}/recheck")
    assert rejected.status_code == 422
    assert "仅已完成/失败任务可重新审查" in rejected.json()["detail"]
