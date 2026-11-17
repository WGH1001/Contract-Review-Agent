# -*- coding: utf-8 -*-
"""T52 单元测试：标准合同模板自定义上传与动态类型扩展（共 5 个纯离线用例）。

覆盖 HANDOVER_V2.md T52 验收线与架构侧 5 条硬约束：
    1. 上传 .md 与 .docx 范本文件：自动解析、切分条款、加上 '# 第X条' 标准头落盘 templates/标准{type}合同.md，
       返回条款数/总字数/前 3 条预览，且 GET /api/knowledge/templates 动态返回 is_builtin=False；
    2. type 参数防路径穿越与超限校验：含 /、\\、..、特殊字符或超 32 字符，以及上传超 5MB 文件一律返回 HTTP 422；
    3. 内置保护与自定义可删：内置 3 套（采购/销售/NDA）支持上传覆盖（自动备份）但 DELETE 返回 422 不可删；
       自定义模板（如租赁）DELETE 返回 200 且删除前自动写入 backup/ 备份；
    4. 动态发现、归一化精确匹配与优雅降级：diff_with_template 支持 '租赁' 与 '租赁合同'（剥离尾部'合同'精确匹配，
       严禁宽松子串包含匹配），删除自定义模板或未匹配类型时优雅降级返回'无模板可比对'而不抛异常；
    5. 非管理员权限拦截与审计留痕：非 admin 上传或删除模板返回 403，成功操作写入 action='knowledge_update' 审计记录。
"""
import io

import docx

from backend.models import AuditLog
from core.rag import diff_with_template
from tests.test_knowledge_t49 import t49_env


def _build_lease_template_docx_bytes() -> bytes:
    """动态构造一份含 4 条款的标准房屋租赁合同 .docx 字节流。"""
    doc = docx.Document()
    doc.add_paragraph("标准租赁合同（2026企业范本）")
    doc.add_paragraph("第一条 租赁标的与用途：出租方将位于北京市海淀区科技园区的办公用房交付承租方作为研发办公使用。")
    doc.add_paragraph("第二条 租赁期限：租赁期限为三年，合同期满前六十日内双方协商续租事宜，不得单方面自动顺延。")
    doc.add_paragraph("第三条 租金与押金上限：履约押金总额不得超过主合同年租金总额的20%，收到合规发票后60日内付款。")
    doc.add_paragraph("第四条 违约责任与争议管辖：任何一方违约赔偿总额上限不超过合同总额的20%，争议提交北京市人民法院诉讼解决。")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_01_upload_docx_and_md_templates_and_dynamic_listing(t49_env):
    """① 上传 .docx 与 .md 范本：自动解析切分入库，返回统计与前 3 条预览，且动态列表标记 is_builtin。"""
    client = t49_env["client"]
    admin_headers = t49_env["admin_headers"]

    # 1. 上传 .docx 格式的「租赁」标准模板
    docx_bytes = _build_lease_template_docx_bytes()
    r_docx = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "租赁"},
        files=[("file", ("公司房屋租赁范本.docx", docx_bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
        headers=admin_headers,
    )
    assert r_docx.status_code == 200
    body = r_docx.json()
    assert body["status"] == "ok"
    assert body["type"] == "租赁"
    assert body["filename"] == "标准租赁合同.md"
    assert body["is_builtin"] is False
    assert body["clause_count"] == 4
    assert body["char_count"] >= 80
    assert len(body["preview_clauses"]) == 3
    assert any("第一条" in p for p in body["preview_clauses"])

    # 验证落盘文件内容带 '# 第X条' 标准头
    saved_md_path = t49_env["templates_dir"] / "标准租赁合同.md"
    assert saved_md_path.is_file()
    saved_md_text = saved_md_path.read_text(encoding="utf-8")
    assert "# 第一条" in saved_md_text
    assert "# 第四条" in saved_md_text

    # 2. 上传 .md 格式的「技术开发合同」（尾部带“合同”二字自动归一化为“技术开发”）
    md_bytes = (
        "# 标准技术开发合同\n"
        "# 第一条 开发标的\n委托方委托研究开发方完成智能体系统开发。\n"
        "# 第二条 知识产权归属\n委托开发产生的全部源代码及知识产权归甲方所有。\n"
    ).encode("utf-8")
    r_md = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "技术开发合同"},
        files=[("file", ("tech_dev.md", md_bytes, "text/markdown"))],
        headers=admin_headers,
    )
    assert r_md.status_code == 200
    assert r_md.json()["type"] == "技术开发"
    assert r_md.json()["filename"] == "标准技术开发合同.md"

    # 3. GET /api/knowledge/templates 动态扫描返回内置 + 新增自定义模板，且包含 is_builtin 字段
    r_list = client.get("/api/knowledge/templates", headers=t49_env["spec_headers"])
    assert r_list.status_code == 200
    items_by_type = {item["type"]: item for item in r_list.json()["items"]}
    assert items_by_type["采购"]["is_builtin"] is True
    assert items_by_type["租赁"]["is_builtin"] is False
    assert items_by_type["租赁"]["exists"] is True
    assert items_by_type["技术开发"]["is_builtin"] is False

    # 4. 自定义模板支持在线查看详情与在线编辑保存
    r_det = client.get("/api/knowledge/templates/租赁", headers=t49_env["spec_headers"])
    assert r_det.status_code == 200
    assert "第一条" in r_det.json()["content"]


def test_02_type_path_traversal_and_size_limit_rejected_with_422(t49_env):
    """② 硬约束 1 & 3：type 含路径穿越字符（/ \\ .. 等）或超长、不支持的扩展名、超 5MB 文件一律返回 422。"""
    client = t49_env["client"]
    admin_headers = t49_env["admin_headers"]
    valid_md = ("# 第一条 标的\n合法模板内容，长度充足。" * 5).encode("utf-8")

    for bad_type in ("../evil", "..\\evil", "a/b", "a\\b", "..", "合同", "a" * 33, "非法@符号!"):
        r_bad = client.post(
            "/api/knowledge/templates/upload",
            data={"type": bad_type},
            files=[("file", ("tpl.md", valid_md, "text/markdown"))],
            headers=admin_headers,
        )
        assert r_bad.status_code == 422, f"Expected 422 for bad_type={bad_type!r}, got {r_bad.status_code}"

    # 不支持的文件扩展名 (.exe) -> 422
    r_ext = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "租赁"},
        files=[("file", ("bad.exe", b"binary", "application/octet-stream"))],
        headers=admin_headers,
    )
    assert r_ext.status_code == 422

    # 超过 5MB 上限 -> 422
    oversized_bytes = b"a" * (5 * 1024 * 1024 + 10)
    r_big = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "租赁"},
        files=[("file", ("huge.txt", oversized_bytes, "text/plain"))],
        headers=admin_headers,
    )
    assert r_big.status_code == 422
    assert "5MB" in r_big.json()["detail"]


def test_03_builtin_protected_from_delete_422_and_custom_deletable_with_backup(t49_env):
    """③ 硬约束 2：内置 3 套（采购/销售/NDA）可上传覆盖（带备份）但 DELETE 返 422；自定义模板可删且删前自动备份。"""
    client = t49_env["client"]
    admin_headers = t49_env["admin_headers"]

    # 1. 内置 3 套尝试删除 -> 一律 422 不可删
    for builtin_key in ("采购", "销售", "NDA"):
        r_del_builtin = client.delete(
            f"/api/knowledge/templates/{builtin_key}",
            headers=admin_headers,
        )
        assert r_del_builtin.status_code == 422

    # 2. 内置「采购」允许上传新版本覆盖，且在 backup/ 生成备份
    override_md = "# 标准采购合同\n# 第一条 采购标的\n2026新版采购标准条款，违约金不超过20%。\n".encode("utf-8")
    r_over = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "采购"},
        files=[("file", ("new_proc.md", override_md, "text/markdown"))],
        headers=admin_headers,
    )
    assert r_over.status_code == 200
    assert r_over.json()["is_builtin"] is True
    assert len(list(t49_env["backup_dir"].glob("template_*标准采购合同*.md"))) >= 1

    # 3. 上传自定义「劳务外包」模板，随后删除 -> 200 且 backup/ 产生删除前备份
    custom_md = "# 标准劳务外包合同\n# 第一条 外包服务范围\n乙方指派合格人员提供驻场服务。\n".encode("utf-8")
    client.post(
        "/api/knowledge/templates/upload",
        data={"type": "劳务外包"},
        files=[("file", ("outsource.md", custom_md, "text/markdown"))],
        headers=admin_headers,
    )
    assert (t49_env["templates_dir"] / "标准劳务外包合同.md").exists()

    r_del_custom = client.delete("/api/knowledge/templates/劳务外包", headers=admin_headers)
    assert r_del_custom.status_code == 200
    assert not (t49_env["templates_dir"] / "标准劳务外包合同.md").exists()
    assert len(list(t49_env["backup_dir"].glob("template_delete_*标准劳务外包合同*.md"))) >= 1


def test_04_dynamic_diff_normalization_and_graceful_degradation(t49_env):
    """④ 硬约束 1 & 4：diff_with_template 动态感知新上传模板，支持 '租赁合同'->'租赁' 精确归一化，
    拒绝宽松包含匹配（如'融资租赁补充'不误匹配'租赁'），且模板删除后优雅降级不抛异常。"""
    client = t49_env["client"]
    admin_headers = t49_env["admin_headers"]

    docx_bytes = _build_lease_template_docx_bytes()
    client.post(
        "/api/knowledge/templates/upload",
        data={"type": "租赁"},
        files=[("file", ("lease.docx", docx_bytes, "application/octet-stream"))],
        headers=admin_headers,
    )

    # 1. 传入 '租赁' 与 '租赁合同' 均可精确命中新上传的《标准租赁合同》，并检出违约金 50%>20% 偏差
    clause_under_review = "第四条 违约责任：任何一方违约应向对方支付合同总额50%的违约金，争议提交上海市法院管辖。"
    res_exact = diff_with_template("租赁", clause_under_review)
    res_norm = diff_with_template("租赁合同", clause_under_review)
    assert res_exact["matched_template_clause"] != ""
    assert res_exact["matched_template_clause"] == res_norm["matched_template_clause"]
    assert len(res_norm["deviations"]) >= 1
    assert "标准租赁合同" in res_norm["risk_hint"]

    # 2. 严禁宽松包含匹配：传入 '融资租赁补充'（剥离后不等于'租赁'）应走无模板降级
    res_no_loose = diff_with_template("融资租赁补充", clause_under_review)
    assert res_no_loose["matched_template_clause"] == ""
    assert res_no_loose["similarity"] == 0.0

    # 3. 删除「租赁」自定义模板后，再次调用 diff_with_template 优雅降级不抛异常
    client.delete("/api/knowledge/templates/租赁", headers=admin_headers)
    res_after_del = diff_with_template("租赁合同", clause_under_review)
    assert res_after_del == {
        "matched_template_clause": "",
        "similarity": 0.0,
        "deviations": [],
        "risk_hint": "（该类型暂无标准模板，跳过比对）",
    }


def test_05_template_upload_and_delete_rbac_403_and_audit_log(t49_env):
    """⑤ 权限守卫与审计：非管理员上传/删除模板返 403；管理员操作写入 action='knowledge_update' 审计记录。"""
    client = t49_env["client"]
    SessionLocal = t49_env["SessionLocal"]
    spec_headers = t49_env["spec_headers"]
    admin_headers = t49_env["admin_headers"]

    md_bytes = "# 标准咨询合同\n# 第一条 咨询内容\n乙方提供管理咨询服务。\n".encode("utf-8")

    # 法务专员上传 -> 403
    r_403_up = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "咨询"},
        files=[("file", ("consult.md", md_bytes, "text/markdown"))],
        headers=spec_headers,
    )
    assert r_403_up.status_code == 403

    # 管理员上传 -> 200
    r_ok = client.post(
        "/api/knowledge/templates/upload",
        data={"type": "咨询"},
        files=[("file", ("consult.md", md_bytes, "text/markdown"))],
        headers=admin_headers,
    )
    assert r_ok.status_code == 200

    # 法务专员删除 -> 403
    assert client.delete("/api/knowledge/templates/咨询", headers=spec_headers).status_code == 403

    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter_by(action="knowledge_update", target="template:咨询")
            .all()
        )
        assert len(logs) >= 1

def test_06_rename_custom_template_success_and_guards(t49_env):
    """⑥ T68 模板改名：自定义模板改名成功（文件重命名+动态列表更新）；内置改名 422；改为内置类型 422；同名冲突 409；非管理员 403；不存在 404。"""
    client = t49_env["client"]
    spec_headers = t49_env["spec_headers"]
    admin_headers = t49_env["admin_headers"]

    md_bytes = "# 标准外包服务合同\n# 第一条 服务内容\n乙方提供数据标注外包服务。\n".encode("utf-8")

    # 上传两个自定义模板
    for t in ("劳务外包", "数据服务"):
        r_up = client.post(
            "/api/knowledge/templates/upload",
            data={"type": t},
            files=[("file", (f"{t}范本.md", md_bytes, "text/markdown"))],
            headers=admin_headers,
        )
        assert r_up.status_code == 200

    # 1) 内置模板改名 -> 422
    r_builtin = client.put(
        "/api/knowledge/templates/采购/rename", json={"new_type": "外包"}, headers=admin_headers
    )
    assert r_builtin.status_code == 422

    # 2) 改为内置类型 -> 422
    r_to_builtin = client.put(
        "/api/knowledge/templates/劳务外包/rename", json={"new_type": "NDA"}, headers=admin_headers
    )
    assert r_to_builtin.status_code == 422

    # 3) 同名冲突 -> 409
    r_conflict = client.put(
        "/api/knowledge/templates/劳务外包/rename", json={"new_type": "数据服务"}, headers=admin_headers
    )
    assert r_conflict.status_code == 409

    # 4) 非管理员 -> 403
    assert (
        client.put(
            "/api/knowledge/templates/劳务外包/rename", json={"new_type": "外包服务"}, headers=spec_headers
        ).status_code
        == 403
    )

    # 5) 不存在的模板 -> 404
    assert (
        client.put(
            "/api/knowledge/templates/不存在类型/rename", json={"new_type": "外包服务"}, headers=admin_headers
        ).status_code
        == 404
    )

    # 6) 正常改名：劳务外包 -> 外包服务
    r_ok = client.put(
        "/api/knowledge/templates/劳务外包/rename", json={"new_type": "外包服务"}, headers=admin_headers
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["status"] == "ok"
    assert body["old_type"] == "劳务外包"
    assert body["new_type"] == "外包服务"
    assert body["filename"] == "标准外包服务合同.md"

    # 动态列表：旧类型消失、新类型出现；详情可按新类型读取
    items = client.get("/api/knowledge/templates", headers=admin_headers).json()["items"]
    keys = [t["type"] for t in items]
    assert "劳务外包" not in keys
    assert "外包服务" in keys
    r_detail = client.get("/api/knowledge/templates/外包服务", headers=admin_headers)
    assert r_detail.status_code == 200
    assert "第一条" in r_detail.json()["content"]

    # 7) 改名为当前同名 -> 422
    r_same = client.put(
        "/api/knowledge/templates/外包服务/rename", json={"new_type": "外包服务"}, headers=admin_headers
    )
    assert r_same.status_code == 422

    # 8) 审计留痕
    SessionLocal = t49_env["SessionLocal"]
    with SessionLocal() as session:
        logs = (
            session.query(AuditLog)
            .filter_by(action="knowledge_update", target="template:劳务外包")
            .all()
        )
        assert any("rename" in (l.detail or "") for l in logs)
