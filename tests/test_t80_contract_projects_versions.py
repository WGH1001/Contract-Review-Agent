# -*- coding: utf-8 -*-
"""T80 单元测试：合同主任务多版本迭代、业务归属检索、最终生效版标记、
recheck 同文件共享引用防误删、跨租户隔离、admin 跨部门打包与存量幂等迁移。"""
from datetime import datetime, timedelta
import io
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient
import pytest

from backend import auth as auth_mod
from backend.database import _backfill_legacy_projects, get_session_factory, init_db
from backend.main import create_app
from backend.models import (
    AuditLog,
    Base,
    ContractProject,
    QaSession,
    ReportShare,
    ReviewFinding,
    ReviewTask,
    RuleConfig,
    Tenant,
    User,
)
import backend.routers.tasks as tasks_router_mod
from backend.worker import TaskWorker
from scripts import reset_ledger as reset_ledger_mod


SAMPLE_CONTRACT_V1 = (
    "技术服务合同\n"
    "甲方：星海智算科技有限公司\n"
    "乙方：云帆数据有限公司\n"
    "第一条 服务内容与费用：合同总价人民币 100 万元，付款周期 90 天。\n"
    "第二条 违约责任：如乙方逾期交付，须支付合同总额 40% 的违约金。\n"
    "第三条 争议解决：因本合同引起的争议提交甲方所在地法院诉讼解决。\n"
)

SAMPLE_CONTRACT_V2 = (
    "技术服务合同（修订二稿）\n"
    "甲方：星海智算科技有限公司\n"
    "乙方：云帆数据有限公司\n"
    "第一条 服务内容与费用：合同总价人民币 100 万元，付款周期 45 天。\n"
    "第二条 违约责任：如乙方逾期交付，须支付合同总额 15% 的违约金。\n"
    "第三条 争议解决：双方协商解决。\n"
)


@pytest.fixture()
def t80_env(tmp_path, monkeypatch):
    db_file = tmp_path / "t80_test.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(tasks_router_mod, "_UPLOAD_DIR", upload_dir)

    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)
    worker = TaskWorker(session_factory=SessionLocal, max_workers=2)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    with SessionLocal() as session:
        legal_t = session.query(Tenant).filter_by(code="dept_legal").first()
        sales_t = session.query(Tenant).filter_by(code="dept_sales").first()
        legal_id = legal_t.id
        sales_id = sales_t.id

        sales_user = User(
            username="sales_t80",
            display_name="销售专员A",
            role="specialist",
            tenant_id=sales_id,
            password_hash=auth_mod.hash_password("Sales#80"),
            is_active=True,
            token_version=1,
        )
        legal_user = session.query(User).filter_by(username="specialist").first()
        admin_user = session.query(User).filter_by(username="admin").first()
        session.add(sales_user)
        session.commit()

        legal_token = auth_mod.create_token(
            legal_user.username, legal_user.role, legal_id,
            user_id=legal_user.id, token_version=legal_user.token_version,
        )
        sales_token = auth_mod.create_token(
            sales_user.username, sales_user.role, sales_id,
            user_id=sales_user.id, token_version=sales_user.token_version,
        )
        admin_token = auth_mod.create_token(
            admin_user.username, admin_user.role, admin_user.tenant_id,
            user_id=admin_user.id, token_version=admin_user.token_version,
        )

    yield {
        "client": client,
        "worker": worker,
        "engine": engine,
        "SessionLocal": SessionLocal,
        "db_url": db_url,
        "upload_dir": upload_dir,
        "legal_id": legal_id,
        "sales_id": sales_id,
        "legal_headers": {"Authorization": f"Bearer {legal_token}"},
        "sales_headers": {"Authorization": f"Bearer {sales_token}"},
        "admin_headers": {"Authorization": f"Bearer {admin_token}"},
    }
    worker.shutdown(wait=True)
    engine.dispose()


def test_01_batch_upload_creates_distinct_projects_and_empty_project_id_tolerance(t80_env):
    """批量上传 3 份合同且传 project_id='' 空串容错 → 逐文件各自新建 3 个独立主任务（每份 V1）。"""
    client = t80_env["client"]
    worker = t80_env["worker"]
    files = [
        ("files", ("合同1.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain")),
        ("files", ("合同2.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain")),
        ("files", ("合同3.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain")),
    ]
    resp = client.post(
        "/api/tasks",
        data={
            "mode": "rules",
            "tenant_id": str(t80_env["legal_id"]),
            "project_id": "",  # multipart 空串容错
            "customer_name": "",
        },
        files=files,
        headers=t80_env["legal_headers"],
    )
    assert resp.status_code == 200, resp.text
    created = resp.json()
    assert len(created) == 3
    proj_ids = {item["project_id"] for item in created}
    assert None not in proj_ids
    assert len(proj_ids) == 3
    for item in created:
        assert item["version_no"] == 1
        assert item["version_label"] == "V1"
        assert item["is_final"] is False
    assert worker.wait_all(timeout=60) is True


def test_02_multi_version_iteration_final_mark_search_and_biz_status(t80_env):
    """同一主任务迭代 V1/V2/V3，标记非末版 V2 为最终生效版与取消，支持客户/销售/签署人搜索与闭环状态流转。"""
    client = t80_env["client"]
    worker = t80_env["worker"]

    # 1. 创建首版 V1（带业务归属）
    r1 = client.post(
        "/api/tasks",
        data={
            "mode": "rules",
            "tenant_id": str(t80_env["legal_id"]),
            "project_title": "星海智算年度算力合作协议",
            "customer_name": "星海智算科技有限公司",
            "sales_owner": "王小明",
            "signer_name": "张总",
            "version_label": "V1 · 初稿",
            "version_note": "销售首轮提审",
        },
        files=[("files", ("合同1.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain"))],
        headers=t80_env["legal_headers"],
    )
    assert r1.status_code == 200, r1.text
    t1 = r1.json()[0]
    proj_id = t1["project_id"]
    assert proj_id is not None
    assert t1["version_no"] == 1
    assert t1["version_label"] == "V1 · 初稿"
    assert t1["customer_name"] == "星海智算科技有限公司"
    assert t1["sales_owner"] == "王小明"

    # 2. 追加 V2（经 /api/projects/{id}/versions）
    r2 = client.post(
        f"/api/projects/{proj_id}/versions",
        data={"mode": "rules", "version_label": "V2 · 客户回传", "version_note": "客户调整付款账期"},
        files={"file": ("合同1_v2.txt", SAMPLE_CONTRACT_V2.encode("utf-8"), "text/plain")},
        headers=t80_env["legal_headers"],
    )
    assert r2.status_code == 200, r2.text
    t2 = r2.json()
    assert t2["project_id"] == proj_id
    assert t2["version_no"] == 2
    assert t2["version_label"] == "V2 · 客户回传"

    # 3. 追加 V3（经 /api/tasks 显式传 project_id）
    r3 = client.post(
        "/api/tasks",
        data={
            "mode": "rules",
            "tenant_id": str(t80_env["legal_id"]),
            "project_id": str(proj_id),
        },
        files=[("files", ("合同1_v3.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain"))],
        headers=t80_env["legal_headers"],
    )
    assert r3.status_code == 200, r3.text
    t3 = r3.json()[0]
    assert t3["project_id"] == proj_id
    assert t3["version_no"] == 3
    assert t3["version_label"] == "V3"
    assert worker.wait_all(timeout=60) is True

    # 4. 标记非最新的 V2 为最终生效版
    mark = client.post(
        f"/api/projects/{proj_id}/final-version",
        json={"task_id": t2["id"]},
        headers=t80_env["legal_headers"],
    )
    assert mark.status_code == 200, mark.text
    proj_data = mark.json()
    assert proj_data["version_count"] == 3
    assert proj_data["final_task_id"] == t2["id"]
    assert proj_data["final_task"]["id"] == t2["id"]
    assert proj_data["final_task"]["is_final"] is True
    assert proj_data["latest_task"]["id"] == t3["id"]
    assert proj_data["latest_task"]["is_final"] is False

    # GET /api/tasks/{id} 回显 is_final 与业务归属
    detail_v2 = client.get(f"/api/tasks/{t2['id']}", headers=t80_env["legal_headers"]).json()
    assert detail_v2["task"]["is_final"] is True
    assert detail_v2["task"]["customer_name"] == "星海智算科技有限公司"

    # 5. 非 done 任务或外项目任务标记最终版 → 422
    with t80_env["SessionLocal"]() as session:
        pending_t = ReviewTask(
            project_id=proj_id,
            version_no=4,
            version_label="V4",
            title="pending.txt",
            file_name="pending.txt",
            file_path=str(t80_env["upload_dir"] / "pending.txt"),
            status="pending",
            tenant_id=t80_env["legal_id"],
        )
        session.add(pending_t)
        session.commit()
        pending_id = pending_t.id
    bad_final = client.post(
        f"/api/projects/{proj_id}/final-version",
        json={"task_id": pending_id},
        headers=t80_env["legal_headers"],
    )
    assert bad_final.status_code == 422
    # 清掉构造的 pending 测试行，不影响后续测试
    with t80_env["SessionLocal"]() as session:
        session.query(ReviewTask).filter_by(id=pending_id).delete()
        session.commit()

    # 6. 按客户 / 销售 / 签署人搜索过滤
    for kw in ("星海智算", "王小明", "张总", "合同1_v2"):
        found = client.get(
            "/api/projects",
            params={"keyword": kw},
            headers=t80_env["legal_headers"],
        )
        assert found.status_code == 200
        ids = [p["id"] for p in found.json()["items"]]
        assert proj_id in ids, f"keyword={kw} 未检索到主任务"

    # 7. 业务闭环状态切换 in_review -> completed -> voided -> in_review & 非法状态 422
    for st in ("completed", "voided", "in_review"):
        upd = client.patch(
            f"/api/projects/{proj_id}",
            json={"biz_status": st, "remark": f"状态切换为 {st}"},
            headers=t80_env["legal_headers"],
        )
        assert upd.status_code == 200
        assert upd.json()["biz_status"] == st
    bad_st = client.patch(
        f"/api/projects/{proj_id}",
        json={"biz_status": "unknown_status"},
        headers=t80_env["legal_headers"],
    )
    assert bad_st.status_code == 422

    # 8. 取消最终生效版
    unmark = client.post(
        f"/api/projects/{proj_id}/final-version",
        json={"task_id": None},
        headers=t80_env["legal_headers"],
    )
    assert unmark.status_code == 200
    assert unmark.json()["final_task_id"] is None
    assert unmark.json()["final_task"] is None

    # 校验审计留痕
    with t80_env["SessionLocal"]() as session:
        actions = {
            a.action
            for a in session.query(AuditLog).filter_by(target=f"project:{proj_id}").all()
        }
        assert "set_final_version" in actions
        assert "update_project" in actions


def test_03_recheck_in_place_and_shared_file_protection(t80_env):
    """原地重审（方案 A）：不占版本号、不改 version_label/final_task_id、后续真 V2 不跳号、
    不被 worker 去重跳过、带勾选子集分享置 revoked=True（不改 []）；并验证共用 file_path 删单版防误删。"""
    client = t80_env["client"]
    worker = t80_env["worker"]

    r1 = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t80_env["legal_id"]), "version_label": "V1"},
        files=[("files", ("共享原件测试.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain"))],
        headers=t80_env["legal_headers"],
    )
    assert r1.status_code == 200
    t1 = r1.json()[0]
    proj_id = t1["project_id"]
    src_file = Path(t1["file_path"])
    assert src_file.is_file()
    # 模拟 T46 伴生 OCR 缓存文件
    ocr_txt = src_file.with_name(src_file.name + ".ocr.txt")
    ocr_json = src_file.with_name(src_file.name + ".ocr.json")
    ocr_txt.write_text("ocr text", encoding="utf-8", newline="\n")
    ocr_json.write_text('{"pages":[]}', encoding="utf-8", newline="\n")
    assert worker.wait_all(timeout=60) is True
    assert t1["id"] in worker._completed_ids
    assert worker.broadcaster.latest(t1["id"]).status == "done"

    # 标定 t1 为最终版，并分别创建 1 条“勾选子集分享”和 1 条“全量有效分享”
    client.post(
        f"/api/projects/{proj_id}/final-version",
        json={"task_id": t1["id"]},
        headers=t80_env["legal_headers"],
    )
    detail_before = client.get(f"/api/tasks/{t1['id']}", headers=t80_env["legal_headers"]).json()
    first_fid = detail_before["findings"][0]["id"]
    sh_subset = client.post(
        f"/api/tasks/{t1['id']}/shares",
        json={"finding_ids": [first_fid], "title": "勾选子集分享"},
        headers=t80_env["legal_headers"],
    )
    assert sh_subset.status_code == 200
    sh_full = client.post(
        f"/api/tasks/{t1['id']}/shares",
        json={"finding_ids": None, "title": "全量有效分享"},
        headers=t80_env["legal_headers"],
    )
    assert sh_full.status_code == 200

    with t80_env["SessionLocal"]() as session:
        proj_before = session.query(ContractProject).filter_by(id=proj_id).first()
        old_updated_at = proj_before.updated_at

    # 触发原地 recheck → 同一 task_id、版本号与标签不变、final_task_id 保持、勾选子集分享失效
    rc = client.post(f"/api/tasks/{t1['id']}/recheck", headers=t80_env["legal_headers"])
    assert rc.status_code == 200, rc.text
    re_out = rc.json()
    assert re_out["id"] == t1["id"]
    assert re_out["project_id"] == proj_id
    assert re_out["version_no"] == 1
    assert re_out["version_label"] == "V1"
    assert re_out["is_final"] is True
    assert re_out["status"] == "pending"
    assert re_out["current_step"] is None
    assert re_out["error_msg"] is None
    assert re_out["elapsed_sec"] is None
    assert re_out["cost"] == 0.0
    assert re_out["high_count"] == 0
    assert re_out["medium_count"] == 0
    assert re_out["low_count"] == 0

    with t80_env["SessionLocal"]() as session:
        sub_row = session.query(ReportShare).filter_by(id=sh_subset.json()["id"]).first()
        full_row = session.query(ReportShare).filter_by(id=sh_full.json()["id"]).first()
        assert sub_row.revoked is True
        assert sub_row.selected_finding_ids == [first_fid]  # 绝不置 []
        assert full_row.revoked is False
        proj_mid = session.query(ContractProject).filter_by(id=proj_id).first()
        assert proj_mid.final_task_id == t1["id"]
        assert proj_mid.updated_at >= old_updated_at
        assert session.query(ReviewTask).filter_by(project_id=proj_id).count() == 1
        assert session.query(AuditLog).filter_by(action="recheck_task", target=f"task:{t1['id']}").count() >= 1

    # 公开访问已失效的勾选子集分享应返回 410
    pub_sub = client.get(f"/api/shares/{sh_subset.json()['token']}")
    assert pub_sub.status_code == 410

    # 已完成任务原地重审不能被 worker._completed_ids 跳过，必须再次进入 done
    assert worker.wait_all(timeout=60) is True
    detail_after = client.get(f"/api/tasks/{t1['id']}", headers=t80_env["legal_headers"]).json()
    assert detail_after["task"]["status"] == "done"
    assert len(detail_after["findings"]) >= 1

    # 后续上传真 V2 修订版：版本号必须顺承为 V2（不跳到 V3）
    r_v2 = client.post(
        f"/api/projects/{proj_id}/versions",
        data={"mode": "rules"},
        files={"file": ("共享原件测试_v2.txt", SAMPLE_CONTRACT_V2.encode("utf-8"), "text/plain")},
        headers=t80_env["legal_headers"],
    )
    assert r_v2.status_code == 200, r_v2.text
    v2 = r_v2.json()
    assert v2["version_no"] == 2
    assert v2["version_label"] == "V2"
    assert worker.wait_all(timeout=60) is True

    # 删掉 V2 后，再构造同一 file_path 的共用任务测试 _cleanup_unreferenced_upload_files 防误删
    del_v2 = client.delete(f"/api/tasks/{v2['id']}", headers=t80_env["legal_headers"])
    assert del_v2.status_code == 200

    with t80_env["SessionLocal"]() as session:
        shared_twin = ReviewTask(
            project_id=proj_id,
            version_no=3,
            version_label="V3",
            title="同文件引用测试",
            file_name="共享原件测试.txt",
            file_path=str(src_file),
            mode="rules",
            status="done",
            tenant_id=t80_env["legal_id"],
        )
        session.add(shared_twin)
        session.commit()
        twin_id = shared_twin.id

    # 删掉 final 版本 t1：
    # 1) project.final_task_id 必须自动清空；
    # 2) 因 shared_twin 仍共用同一 file_path，原文件及 .ocr.txt/.ocr.json 必须保留！
    del1 = client.delete(f"/api/tasks/{t1['id']}", headers=t80_env["legal_headers"])
    assert del1.status_code == 200
    assert del1.json()["removed_files"] == []
    assert src_file.is_file()
    assert ocr_txt.is_file()
    assert ocr_json.is_file()

    proj_after_del1 = client.get(f"/api/projects/{proj_id}", headers=t80_env["legal_headers"]).json()
    assert proj_after_del1["final_task_id"] is None
    assert proj_after_del1["version_count"] == 1

    # 再删最后一条引用 shared_twin → 引用归零，原文件 + .ocr.txt + .ocr.json 全部清理，且空项目不崩溃
    del2 = client.delete(f"/api/tasks/{twin_id}", headers=t80_env["legal_headers"])
    assert del2.status_code == 200
    removed = del2.json()["removed_files"]
    assert src_file.name in removed
    assert ocr_txt.name in removed
    assert ocr_json.name in removed
    assert not src_file.exists()
    assert not ocr_txt.exists()
    assert not ocr_json.exists()

    proj_empty = client.get(f"/api/projects/{proj_id}", headers=t80_env["legal_headers"]).json()
    assert proj_empty["version_count"] == 0
    assert proj_empty["latest_task"] is None
    assert proj_empty["final_task"] is None


def test_04_delete_project_blocks_active_and_cascades_cleanly(t80_env):
    """有运行中版本时删主任务 422 阻断；终态后级联删 QaSession/ReportShare/ReviewFinding/ReviewTask/ContractProject 并清理磁盘文件。"""
    client = t80_env["client"]
    worker = t80_env["worker"]

    r1 = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t80_env["legal_id"])},
        files=[("files", ("待删主任务.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain"))],
        headers=t80_env["legal_headers"],
    )
    t1 = r1.json()[0]
    proj_id = t1["project_id"]
    src_file = Path(t1["file_path"])
    ocr_json = src_file.with_name(src_file.name + ".ocr.json")
    ocr_json.write_text('{"ok":true}', encoding="utf-8", newline="\n")
    assert worker.wait_all(timeout=60) is True

    # 标记最终版并挂载 QaSession、ReportShare 及一个 running 子版本
    client.post(
        f"/api/projects/{proj_id}/final-version",
        json={"task_id": t1["id"]},
        headers=t80_env["legal_headers"],
    )
    with t80_env["SessionLocal"]() as session:
        session.add(QaSession(
            task_id=t1["id"],
            tenant_id=t80_env["legal_id"],
            username="specialist",
            title="关联问答",
            messages=[{"role": "user", "text": "问"}],
        ))
        session.add(ReportShare(
            token="proj_del_share_01",
            task_id=t1["id"],
            tenant_id=t80_env["legal_id"],
            title="关联分享",
            expires_at=datetime.now() + timedelta(days=1),
        ))
        running_child = ReviewTask(
            project_id=proj_id,
            version_no=2,
            version_label="V2",
            title="运行中版本.txt",
            file_name="运行中版本.txt",
            file_path=str(t80_env["upload_dir"] / "running_tmp.txt"),
            status="running",
            tenant_id=t80_env["legal_id"],
        )
        session.add(running_child)
        session.commit()
        running_id = running_child.id

    # 运行中版本存在 → 422 阻断
    blocked = client.delete(f"/api/projects/{proj_id}", headers=t80_env["legal_headers"])
    assert blocked.status_code == 422

    # 将 running 置 failed 终态 → 允许级联删干净
    with t80_env["SessionLocal"]() as session:
        rt = session.query(ReviewTask).filter_by(id=running_id).first()
        rt.status = "failed"
        session.commit()

    deleted = client.delete(f"/api/projects/{proj_id}", headers=t80_env["legal_headers"])
    assert deleted.status_code == 200, deleted.text
    body = deleted.json()
    assert body["ok"] is True
    assert set(body["deleted_task_ids"]) == {t1["id"], running_id}
    assert src_file.name in body["removed_files"]
    assert ocr_json.name in body["removed_files"]
    assert not src_file.exists()
    assert not ocr_json.exists()

    with t80_env["SessionLocal"]() as session:
        assert session.query(ContractProject).filter_by(id=proj_id).first() is None
        assert session.query(ReviewTask).filter_by(project_id=proj_id).count() == 0
        assert session.query(QaSession).filter_by(task_id=t1["id"]).count() == 0
        assert session.query(ReportShare).filter_by(task_id=t1["id"]).count() == 0
        assert session.query(ReviewFinding).filter_by(task_id=t1["id"]).count() == 0


def test_05_tenant_isolation_and_admin_cross_tenant_export_zip(t80_env):
    """跨租户访问项目/重审/删版本一律 403；admin 跨部门批量 export-zip 放行且多版本归档防重名。"""
    client = t80_env["client"]
    worker = t80_env["worker"]

    # 法务部建 V1 & V2（相同文件名测 ZIP 去重）
    r_leg1 = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t80_env["legal_id"]), "version_label": "V1"},
        files=[("files", ("同文件名合同.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain"))],
        headers=t80_env["legal_headers"],
    )
    leg_t1 = r_leg1.json()[0]
    leg_proj_id = leg_t1["project_id"]

    r_leg2 = client.post(
        f"/api/projects/{leg_proj_id}/versions",
        data={"mode": "rules", "version_label": "V2"},
        files={"file": ("同文件名合同.txt", SAMPLE_CONTRACT_V2.encode("utf-8"), "text/plain")},
        headers=t80_env["legal_headers"],
    )
    leg_t2 = r_leg2.json()

    # 销售部建 1 个合同
    r_sal = client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t80_env["sales_id"])},
        files=[("files", ("销售合同.txt", SAMPLE_CONTRACT_V1.encode("utf-8"), "text/plain"))],
        headers=t80_env["sales_headers"],
    )
    sal_t1 = r_sal.json()[0]
    assert worker.wait_all(timeout=60) is True

    # 销售专员越权访问/修改/上传版本/设最终版/删主任务/重审/删单版本/查法务部列表 → 全部 403
    assert client.get(f"/api/projects/{leg_proj_id}", headers=t80_env["sales_headers"]).status_code == 403
    assert client.get("/api/projects", params={"tenant_id": t80_env["legal_id"]}, headers=t80_env["sales_headers"]).status_code == 403
    assert client.patch(f"/api/projects/{leg_proj_id}", json={"title": "越权改名"}, headers=t80_env["sales_headers"]).status_code == 403
    assert client.post(
        f"/api/projects/{leg_proj_id}/versions",
        data={"mode": "rules"},
        files={"file": ("越权.txt", b"hello", "text/plain")},
        headers=t80_env["sales_headers"],
    ).status_code == 403
    assert client.post(
        f"/api/projects/{leg_proj_id}/final-version",
        json={"task_id": leg_t1["id"]},
        headers=t80_env["sales_headers"],
    ).status_code == 403
    assert client.delete(f"/api/projects/{leg_proj_id}", headers=t80_env["sales_headers"]).status_code == 403
    assert client.post(f"/api/tasks/{leg_t1['id']}/recheck", headers=t80_env["sales_headers"]).status_code == 403
    assert client.post(f"/api/tasks/{leg_t1['id']}/retry", headers=t80_env["sales_headers"]).status_code == 403
    assert client.delete(f"/api/tasks/{leg_t1['id']}", headers=t80_env["sales_headers"]).status_code == 403
    assert client.post(
        "/api/tasks",
        data={"mode": "rules", "tenant_id": str(t80_env["legal_id"])},
        files=[("files", ("x.txt", b"abc", "text/plain"))],
        headers=t80_env["sales_headers"],
    ).status_code == 403

    # admin 跨部门打包法务 V1 + V2 + 销售 V1 → 全部放行且同文件名自动带版本标签区分
    zip_resp = client.post(
        "/api/reports/export-zip",
        json={"task_ids": [leg_t1["id"], leg_t2["id"], sal_t1["id"]], "formats": ["docx"]},
        headers=t80_env["admin_headers"],
    )
    assert zip_resp.status_code == 200, zip_resp.text
    with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
        names = zf.namelist()
    assert len(names) == 3
    assert "审查报告_同文件名合同.docx" in names
    assert "审查报告_同文件名合同_V2.docx" in names
    assert "审查报告_销售合同.docx" in names


def test_06_legacy_backfill_idempotency_orphan_null_safety_and_reset_ledger(tmp_path):
    """存量 project_id IS NULL 幂等回填、无 project_id 孤儿记录空安全，以及 reset_ledger 清库保账号规则。"""
    db_file = tmp_path / "legacy_t80.db"
    db_url = f"sqlite:///{db_file.as_posix()}"
    engine = init_db(db_url, seed=True)
    SessionLocal = get_session_factory(engine)

    # 1. 手工插入一条绕过主任务表的历史孤儿任务（project_id=None）
    with SessionLocal() as session:
        legal_t = session.query(Tenant).filter_by(code="dept_legal").first()
        orphan = ReviewTask(
            project_id=None,
            title="历史孤儿合同.docx",
            file_name="历史孤儿合同.docx",
            file_path="data/sample_contracts/测试服务合同-含风险样本.docx",
            mode="rules",
            status="done",
            tenant_id=legal_t.id,
        )
        session.add(orphan)
        session.commit()
        orphan_id = orphan.id

    # 未回填前直接经 API 读取孤儿任务，必须空安全不抛 AttributeError
    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)
    r_orphan = client.get(f"/api/tasks/{orphan_id}")
    assert r_orphan.status_code == 200
    assert r_orphan.json()["task"]["project_id"] is None
    assert r_orphan.json()["task"]["is_final"] is False
    r_list = client.get("/api/tasks")
    assert r_list.status_code == 200

    # 2. 执行幂等回填两次：第一次补 1 条，第二次补 0 条
    c1 = _backfill_legacy_projects(engine)
    c2 = _backfill_legacy_projects(engine)
    assert c1 == 1
    assert c2 == 0
    with SessionLocal() as session:
        refreshed = session.query(ReviewTask).filter_by(id=orphan_id).first()
        assert refreshed.project_id is not None
        assert refreshed.version_no == 1
        assert refreshed.version_label == "V1"
        proj_count_before_reset = session.query(ContractProject).count()
        assert proj_count_before_reset >= 5

    # 3. reset_ledger.py 清空全部业务表（含 contract_projects/report_shares），保留 tenants/users/rule_configs
    rc = reset_ledger_mod.main(["--db-url", db_url, "--yes"])
    assert rc == 0
    with SessionLocal() as session:
        assert session.query(ContractProject).count() == 0
        assert session.query(ReviewTask).count() == 0
        assert session.query(ReportShare).count() == 0
        assert session.query(ReviewFinding).count() == 0
        assert session.query(Tenant).count() == 3
        assert session.query(User).count() == 2
        assert session.query(RuleConfig).count() == 3

    worker.shutdown(wait=True)
    engine.dispose()
