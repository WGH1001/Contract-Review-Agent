# -*- coding: utf-8 -*-
"""T64 单元测试：法条库一键同步（白名单权威库 / 确定性正则切条 / 双账 diff 更新 / 离线包往返）。

覆盖任务卡 T64 全部验收要求：
    1. 切条函数 split_law_articles 用真实《民法典》多段条文、编/分编/章/节标题及行内交叉引用片段测试；
    2. diff_and_merge_law_articles 逻辑：新增入库、修订覆盖并保留 old_content/new_content 痕迹、未变化不刷时间戳；
    3. 离线底表包 export-package -> import-package round-trip 一致性验证，以及官方 .docx 法规文件降级导入验证；
    4. POST /api/knowledge/sync 与 GET /api/knowledge/sync/last 全分支验证（成功双账更新、部分成功 partial、
       flk.npc.gov.cn 返回 SPA HTML 显式报错不静默、非管理员 403）；
    5. 代码级零幻觉证明：静态断言 core/law_fetcher.py 零大模型/网关依赖。
"""
import io
import json
from pathlib import Path

import docx
from fastapi.testclient import TestClient
import pytest

from backend.auth import create_token
from backend.database import get_session_factory, init_db
from backend.main import create_app
import backend.routers.knowledge as knowledge_router_mod
from backend.worker import TaskWorker, reset_worker
import core.law_fetcher as law_fetcher_mod
from core.law_fetcher import (
    LawFetchError,
    build_download_request,
    build_search_request,
    diff_and_merge_law_articles,
    load_law_whitelist,
    parse_download_response,
    parse_official_law_file,
    parse_search_response,
    split_law_articles,
)
import core.rag as rag_mod
import core.statute_verifier as statute_verifier_mod

REAL_CIVIL_CODE_SNIPPET = """
中华人民共和国民法典
第一编 总则
第一章 基本规定
第六条 民事主体从事民事活动，应当遵循公平原则，合理确定各方的权利和义务。
第七条 民事主体从事民事活动，应当遵循诚信原则，秉持诚实，恪守承诺。
第六章 民事法律行为
第三节 民事法律行为的效力
第一百五十三条 违反法律、行政法规的强制性规定的民事法律行为无效。但是，该强制性规定不导致该民事法律行为无效的除外。
  违背公序良俗的民事法律行为无效。
第三编 合同
第一分编 通则
第一章 一般规定
第四百六十六条 当事人对合同条款的理解有争议的，应当依据本法第一百四十二条第一款的规定，确定争议条款的含义。
  合同文本采用两种以上文字订立并约定具有同等效力的，对各文本使用的词句推定具有相同含义。
第八章 违约责任
第五百八十五条 当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金，也可以约定因违约产生的损失赔偿额的计算方法。
  约定的违约金低于造成的损失的，人民法院或者仲裁机构可以根据当事人的请求予以增加；约定的违约金过分高于造成的损失的，人民法院或者仲裁机构可以根据当事人的请求予以适当减少。
  当事人就迟延履行约定违约金的，违约方支付违约金后，还应当履行债务。
第五百八十六条 当事人可以约定一方向对方给付定金作为债权的担保。定金合同自实际交付定金时成立。定金的数额由当事人约定；但是，不得超过主合同标的额的百分之二十，超过部分不产生定金的效力。实际交付的定金数额多于或者少于约定数额的，视为变更约定的定金数额。
"""


@pytest.fixture()
def t64_env(tmp_path, monkeypatch):
    """构建独立 tmp SQLite 库、隔离 knowledge/official 目录与白名单配置文件。"""
    db_file = tmp_path / "t64_test.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=True)
    SessionLocal = get_session_factory(engine)

    fake_knowledge = tmp_path / "knowledge"
    fake_templates = fake_knowledge / "templates"
    fake_backup = fake_knowledge / "backup"
    fake_official = fake_knowledge / "official"
    fake_last_sync = fake_knowledge / "last_sync.json"
    fake_whitelist = tmp_path / "law_whitelist.yaml"

    fake_knowledge.mkdir(parents=True, exist_ok=True)
    fake_templates.mkdir(parents=True, exist_ok=True)
    fake_backup.mkdir(parents=True, exist_ok=True)
    fake_official.mkdir(parents=True, exist_ok=True)

    whitelist_yaml = (
        "source:\n"
        '  name: "国家法律法规数据库"\n'
        '  search_url: "https://flk.npc.gov.cn/api/"\n'
        '  detail_url: "https://flk.npc.gov.cn/api/detail"\n'
        "  timeout_sec: 5.0\n"
        "  max_retries: 1\n"
        "laws:\n"
        '  - slug: "min-fa-dian"\n'
        '    law: "《中华人民共和国民法典》"\n'
        '    query: "中华人民共和国民法典"\n'
        '    official_file: "min-fa-dian.json"\n'
        "    enabled: true\n"
        '  - slug: "he-tong-bian-tong-ze-jie-shi"\n'
        '    law: "《最高人民法院关于适用〈中华人民共和国民法典〉合同编通则若干问题的解释》"\n'
        '    query: "最高人民法院关于适用中华人民共和国民法典合同编通则若干问题的解释"\n'
        '    official_file: "he-tong-bian-tong-ze-jie-shi.json"\n'
        "    enabled: true\n"
    )
    fake_whitelist.write_text(whitelist_yaml, encoding="utf-8", newline="\n")

    # 初始 official/min-fa-dian.json 含 2 条
    initial_official = {
        "law": "《中华人民共和国民法典》",
        "articles": [
            {
                "article": "第六条",
                "content": "民事主体从事民事活动，应当遵循公平原则，合理确定各方的权利和义务。",
            },
            {
                "article": "第五百八十五条",
                "content": "当事人可以约定一方违约时向对方支付一定数额的违约金（旧版待修订文本）。",
            },
        ],
    }
    (fake_official / "min-fa-dian.json").write_text(
        json.dumps(initial_official, ensure_ascii=False, indent=2),
        encoding="utf-8",
        newline="\n",
    )

    # 初始 statutes.json 含同样 2 条
    fake_statutes = fake_knowledge / "statutes.json"
    fake_statutes.write_text(
        json.dumps(
            {
                "meta": {"version": "2.0", "count": 2, "updated_at": "2026-10-20"},
                "articles": [
                    {
                        "law": "《中华人民共和国民法典》",
                        "article": "第六条",
                        "title": "公平原则",
                        "keywords": ["公平原则", "权利义务"],
                        "content": "民事主体从事民事活动，应当遵循公平原则，合理确定各方的权利和义务。",
                        "created_at": "2026-10-20 09:00:00",
                        "updated_at": "2026-10-20 09:00:00",
                    },
                    {
                        "law": "《中华人民共和国民法典》",
                        "article": "第五百八十五条",
                        "title": "违约金约定与过高调减",
                        "keywords": ["违约金", "请求调减"],
                        "content": "当事人可以约定一方违约时向对方支付一定数额的违约金（旧版待修订文本）。",
                        "created_at": "2026-10-20 09:00:00",
                        "updated_at": "2026-10-20 09:00:00",
                    },
                ],
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
        newline="\n",
    )

    monkeypatch.setattr(knowledge_router_mod, "_KNOWLEDGE_DIR", fake_knowledge)
    monkeypatch.setattr(knowledge_router_mod, "_STATUTES_PATH", fake_statutes)
    monkeypatch.setattr(knowledge_router_mod, "_TEMPLATES_DIR", fake_templates)
    monkeypatch.setattr(knowledge_router_mod, "_BACKUP_DIR", fake_backup)
    monkeypatch.setattr(knowledge_router_mod, "_OFFICIAL_DIR", fake_official)
    monkeypatch.setattr(knowledge_router_mod, "_LAST_SYNC_PATH", fake_last_sync)
    monkeypatch.setattr(knowledge_router_mod, "_WHITELIST_PATH", fake_whitelist)
    monkeypatch.setattr(law_fetcher_mod, "WHITELIST_PATH", fake_whitelist)
    monkeypatch.setattr(statute_verifier_mod, "OFFICIAL_DIR", fake_official)
    monkeypatch.setattr(rag_mod, "_STATUTES_PATH", str(fake_statutes))
    monkeypatch.setattr(rag_mod, "_TEMPLATES_DIR", str(fake_templates))
    rag_mod.reload_statutes_cache()

    worker = TaskWorker(session_factory=SessionLocal, max_workers=1)
    app = create_app(session_factory=SessionLocal, worker=worker, auto_init_db=False)
    client = TestClient(app)

    admin_token = create_token("admin", "admin", tenant_id=1)
    spec_token = create_token("specialist", "specialist", tenant_id=1)

    yield {
        "client": client,
        "SessionLocal": SessionLocal,
        "admin_headers": {"Authorization": f"Bearer {admin_token}"},
        "spec_headers": {"Authorization": f"Bearer {spec_token}"},
        "knowledge_dir": fake_knowledge,
        "official_dir": fake_official,
        "backup_dir": fake_backup,
        "statutes_path": fake_statutes,
        "last_sync_path": fake_last_sync,
        "whitelist_path": fake_whitelist,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()
    rag_mod.reload_statutes_cache()


def test_01_split_law_articles_with_real_civil_code_snippet():
    """① 切条函数用真实《民法典》片段测试：过滤编/分编/章/节，合并多款段落，且不误切行内引用“第一百四十二条第一款”。"""
    articles = split_law_articles(REAL_CIVIL_CODE_SNIPPET)
    art_nos = [a["article"] for a in articles]
    assert art_nos == [
        "第六条",
        "第七条",
        "第一百五十三条",
        "第四百六十六条",
        "第五百八十五条",
        "第五百八十六条",
    ]
    by_no = {a["article"]: a["content"] for a in articles}
    # 验证编/章标题未被拼入上一条末尾
    assert "第三编" not in by_no["第一百五十三条"]
    assert "违背公序良俗的民事法律行为无效。" in by_no["第一百五十三条"]
    # 验证第四百六十六条内部引用的“第一百四十二条第一款”未被误切为独立条文
    assert "第一百四十二条第一款" in by_no["第四百六十六条"]
    # 验证第五百八十五条三款完整合并
    assert by_no["第五百八十五条"].startswith("当事人可以约定一方违约时")
    assert by_no["第五百八十五条"].endswith("违约方支付违约金后，还应当履行债务。")


def test_02_diff_and_merge_logic_added_updated_unchanged():
    """② diff_and_merge_law_articles：新增入库、修订覆盖并保留痕迹（old_content/new_content）、无变化不改时间戳。"""
    existing = [
        {
            "law": "《中华人民共和国民法典》",
            "article": "第六条",
            "title": "公平原则",
            "keywords": ["公平原则"],
            "content": "民事主体从事民事活动，应当遵循公平原则，合理确定各方的权利和义务。",
            "created_at": "2026-10-01 08:00:00",
            "updated_at": "2026-10-01 08:00:00",
        },
        {
            "law": "《中华人民共和国民法典》",
            "article": "第五百八十六条",
            "title": "定金上限",
            "keywords": ["定金", "20%"],
            "content": "定金的数额由当事人约定；但是，不得超过主合同标的额的百分之十五。",
            "created_at": "2026-10-01 08:00:00",
            "updated_at": "2026-10-01 08:00:00",
        },
    ]
    incoming = [
        {
            "law": "《中华人民共和国民法典》",
            "articles": [
                {
                    "article": "第六条",
                    "content": "民事主体从事民事活动，应当遵循公平原则，合理确定各方的权利和义务。",
                },
                {
                    "article": "第五百八十六条",
                    "content": "定金的数额由当事人约定；但是，不得超过主合同标的额的百分之二十，超过部分不产生定金的效力。",
                },
                {
                    "article": "第五百九十条",
                    "content": "当事人一方因不可抗力不能履行合同的，根据不可抗力的影响，部分或者全部免除责任。",
                },
            ],
        }
    ]

    res = diff_and_merge_law_articles(existing, incoming, now_str="2026-10-30 12:00:00")
    assert res["added_count"] == 1
    assert res["updated_count"] == 1
    assert res["unchanged_count"] == 1
    assert res["added_items"][0]["article"] == "第五百九十条"
    assert res["updated_items"][0]["article"] == "第五百八十六条"
    assert "百分之十五" in res["updated_items"][0]["old_content"]
    assert "百分之二十" in res["updated_items"][0]["new_content"]

    merged_by_art = {r["article"]: r for r in res["merged_articles"]}
    # 未变化条文保留原时间戳
    assert merged_by_art["第六条"]["updated_at"] == "2026-10-01 08:00:00"
    # 修订条文保留 created_at 但刷新 updated_at 与正文
    assert merged_by_art["第五百八十六条"]["created_at"] == "2026-10-01 08:00:00"
    assert merged_by_art["第五百八十六条"]["updated_at"] == "2026-10-30 12:00:00"


def test_03_offline_package_round_trip_and_official_docx_import(t64_env, tmp_path):
    """③ 离线包导出 -> 异地导入 round-trip 两本账（statutes.json 与 official/）一致，且支持官方 .docx 直接导入。"""
    client = t64_env["client"]
    admin_headers = t64_env["admin_headers"]

    # 1. 导出当前官方底表包
    r_exp = client.get("/api/knowledge/sync/export-package", headers=admin_headers)
    assert r_exp.status_code == 200
    pkg = r_exp.json()
    assert pkg["total_laws"] == 1
    assert pkg["laws"][0]["law"] == "《中华人民共和国民法典》"
    assert len(pkg["laws"][0]["articles"]) == 2

    # 在离线包中修改第五百八十五条并新增第五百八十六条 + 新增司法解释一部
    pkg["laws"][0]["articles"][1]["content"] = (
        "当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金，也可以约定因违约产生的损失赔偿额的计算方法。"
    )
    pkg["laws"][0]["articles"].append({
        "article": "第五百八十六条",
        "title": "定金合同与定金上限20%",
        "keywords": ["定金", "百分之二十"],
        "content": "当事人可以约定一方向对方给付定金作为债权的担保。定金不得超过主合同标的额的百分之二十。",
    })
    pkg["laws"].append({
        "law": "《最高人民法院关于适用〈中华人民共和国民法典〉合同编通则若干问题的解释》",
        "slug": "he-tong-bian-tong-ze-jie-shi",
        "official_file": "he-tong-bian-tong-ze-jie-shi.json",
        "articles": [
            {
                "article": "第六十五条",
                "title": "违约金过分高于损失的30%裁量基准",
                "keywords": ["违约金过高", "百分之三十"],
                "content": "约定的违约金超过造成损失的百分之三十的，人民法院一般可以认定为民法典第五百八十五条第二款规定的过分高于造成的损失。",
            }
        ],
    })

    # 2. POST /api/knowledge/sync/import-package 导入该离线包
    r_imp = client.post("/api/knowledge/sync/import-package", json=pkg, headers=admin_headers)
    assert r_imp.status_code == 200
    imp_res = r_imp.json()
    assert imp_res["status"] == "ok"
    assert imp_res["mode"] == "offline_package"
    assert imp_res["added_count"] == 2
    assert imp_res["updated_count"] == 1
    assert imp_res["unchanged_count"] == 1

    # 3. 再次 export-package 验证 round-trip 完全一致
    r_exp2 = client.get("/api/knowledge/sync/export-package", headers=admin_headers)
    assert r_exp2.status_code == 200
    pkg2 = r_exp2.json()
    assert pkg2["total_laws"] == 2
    assert pkg2["total_articles"] == 4

    # 验证 official/he-tong-bian-tong-ze-jie-shi.json 与 statutes.json 两本账同步落盘
    jieshi_file = t64_env["official_dir"] / "he-tong-bian-tong-ze-jie-shi.json"
    assert jieshi_file.is_file()
    statutes_now = json.loads(t64_env["statutes_path"].read_text(encoding="utf-8"))
    assert len(statutes_now["articles"]) == 4

    # 4. 降级通道验证：构造真实官方 .docx 文件上传至 import-package
    doc = docx.Document()
    doc.add_paragraph("《最高人民法院关于适用〈中华人民共和国民法典〉总则编若干问题的解释》")
    doc.add_paragraph("第一条 为了正确审理民事案件，依法保护民事主体的合法权益，制定本解释。")
    doc.add_paragraph("第二条 一定地域通用的习惯，应当由主张该习惯的当事人承担举证责任。")
    buf = io.BytesIO()
    doc.save(buf)

    docx_tmp = tmp_path / "zongze.docx"
    docx_tmp.write_bytes(buf.getvalue())
    parsed_docx = parse_official_law_file(docx_tmp)
    assert len(parsed_docx["articles"]) == 2

    r_file_imp = client.post(
        "/api/knowledge/sync/import-package",
        data={"law": "《最高人民法院关于适用〈中华人民共和国民法典〉总则编若干问题的解释》"},
        files=[("file", ("zongze.docx", buf.getvalue(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
        headers=admin_headers,
    )
    assert r_file_imp.status_code == 200
    assert r_file_imp.json()["added_count"] == 2


def test_04_sync_endpoint_mock_fetch_branches_and_zero_llm_check(t64_env, monkeypatch):
    """④ POST /api/knowledge/sync 全分支测试（SPA HTML 显式报错、部分成功 partial、全成功 ok）+ 零 LLM 调用校验。"""
    client = t64_env["client"]
    admin_headers = t64_env["admin_headers"]
    spec_headers = t64_env["spec_headers"]

    # 权限校验：非 admin 调用四端点一律 403
    assert client.post("/api/knowledge/sync", headers=spec_headers).status_code == 403
    assert client.get("/api/knowledge/sync/last", headers=spec_headers).status_code == 403
    assert client.get("/api/knowledge/sync/export-package", headers=spec_headers).status_code == 403
    assert client.post("/api/knowledge/sync/import-package", json={"laws": []}, headers=spec_headers).status_code == 403

    # 分支 A：模拟 flk.npc.gov.cn 返回改版后的 SPA HTML 页面 -> parse_search_response 显式抛 LawFetchError
    spa_html = "<!DOCTYPE html><html lang='zh'><head><title>国家法律法规数据库</title></head><body><div id='app'></div></body></html>".encode("utf-8")
    with pytest.raises(LawFetchError) as exc_info:
        parse_search_response(spa_html, content_type="text/html; charset=utf-8", expected_law="《中华人民共和国民法典》")
    assert "SPA" in str(exc_info.value) or "HTML" in str(exc_info.value)

    real_fetch_single_law = law_fetcher_mod.fetch_single_law  # 先抓真函数，避免 lambda 自引用无限递归

    def fake_sender_spa(req_spec, timeout=10.0):
        return 200, {"content-type": "text/html"}, spa_html

    monkeypatch.setattr(
        law_fetcher_mod,
        "fetch_single_law",
        lambda entry, config=None, http_sender=None: real_fetch_single_law(
            entry, config=config, http_sender=fake_sender_spa
        ),
    )

    # Wait: avoid infinite recursion by monkeypatching request_with_retry directly
    monkeypatch.setattr(law_fetcher_mod, "fetch_single_law", law_fetcher_mod.fetch_single_law)
    monkeypatch.setattr(
        law_fetcher_mod,
        "request_with_retry",
        lambda req_spec, max_retries=2, timeout=10.0, http_sender=None: (200, {"content-type": "text/html"}, spa_html),
    )

    r_spa = client.post("/api/knowledge/sync", headers=admin_headers)
    assert r_spa.status_code == 200
    spa_body = r_spa.json()
    assert spa_body["status"] == "failed"
    assert len(spa_body["failed_laws"]) == 2
    assert any("HTML" in f["error"] or "SPA" in f["error"] for f in spa_body["failed_laws"])

    # 分支 B：模拟 1 部成功（民法典切出 6 条）+ 1 部失败（司法解释网络超时） -> status='partial'
    def fake_single_partial(entry, config=None, http_sender=None):
        if "民法典》" in entry["law"]:
            return {
                "law": entry["law"],
                "slug": entry["slug"],
                "official_file": entry["official_file"],
                "articles": split_law_articles(REAL_CIVIL_CODE_SNIPPET),
            }
        raise LawFetchError("上游详情接口连接超时")

    monkeypatch.setattr(law_fetcher_mod, "fetch_single_law", fake_single_partial)
    r_part = client.post("/api/knowledge/sync", headers=admin_headers)
    assert r_part.status_code == 200
    part_body = r_part.json()
    assert part_body["status"] == "partial"
    assert part_body["added_count"] == 4
    assert part_body["updated_count"] == 1
    assert part_body["unchanged_count"] == 1
    assert len(part_body["failed_laws"]) == 1

    # 验证 GET /api/knowledge/sync/last 返回刚刚持久化的同步清单，且备份已生成
    r_last = client.get("/api/knowledge/sync/last", headers=admin_headers)
    assert r_last.status_code == 200
    last_body = r_last.json()
    assert last_body["has_record"] is True
    assert last_body["added_count"] == 4
    assert last_body["updated_count"] == 1
    assert len(list(t64_env["backup_dir"].glob("statutes_sync_*.json"))) >= 1
    assert len(list(t64_env["backup_dir"].glob("official_min-fa-dian_*.json"))) >= 1

    # 代码级零幻觉证明：静态扫描 core/law_fetcher.py 源码，确认零大模型/网关引用
    fetcher_src = Path(law_fetcher_mod.__file__).read_text(encoding="utf-8")
    assert "llm_gateway" not in fetcher_src
    assert "get_llm_client" not in fetcher_src
    assert "LLMClient" not in fetcher_src


def test_05_parse_search_response_highsearch_exact_and_sxx_filter():
    """⑤（T65）flk 2026 版检索响应解析：剥离高亮标记、标题归一化精确匹配、同名多版本只取 sxx=3 有效版。"""
    payload = {
        "total": 12,
        "rows": [
            {
                "bbbs": "bbb-old-2017",
                "title": "中华人民共和国<em class='highlight'>反不正当竞争法</em>",
                "sxx": 2,
                "gbrq": "2017-11-04",
                "flxz": "法律",
            },
            {
                "bbbs": "bbb-cur-2025",
                "title": "中华人民共和国<em class='highlight'>反不正当竞争法</em>",
                "sxx": 3,
                "gbrq": "2025-06-27",
                "flxz": "法律",
            },
            {
                "bbbs": "bbb-other",
                "title": "某省实施《中华人民共和国反不正当竞争法》办法",
                "sxx": 3,
                "gbrq": "2020-01-01",
                "flxz": "地方性法规",
            },
        ],
    }
    raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")

    res = parse_search_response(
        raw, content_type="application/json", expected_law="《中华人民共和国反不正当竞争法》"
    )
    assert res["id"] == "bbb-cur-2025"
    assert res["title"] == "中华人民共和国反不正当竞争法"
    assert res["sxx"] == 3
    assert res["law_type"] == "法律"

    # 无 sxx=3 有效版本（仅已修改/已废止）→ 显式报错不静默
    payload_invalid = {
        "rows": [
            {"bbbs": "bbb-x", "title": "中华人民共和国合同法", "sxx": 1, "gbrq": "1999-03-15"},
        ]
    }
    with pytest.raises(LawFetchError) as exc_invalid:
        parse_search_response(
            json.dumps(payload_invalid, ensure_ascii=False).encode("utf-8"),
            content_type="application/json",
            expected_law="《中华人民共和国合同法》",
        )
    assert "有效" in str(exc_invalid.value)

    # 无精确同名命中 → 报错并附实际候选
    with pytest.raises(LawFetchError) as exc_noexact:
        parse_search_response(raw, content_type="application/json", expected_law="《不存在的法规》")
    assert "精确同名" in str(exc_noexact.value)

    # 司法解释标题含书名号 vs 白名单 query 不含 → 归一化后仍精确匹配
    payload_jieshi = {
        "rows": [
            {
                "bbbs": "bbb-jieshi",
                "title": "最高人民法院关于适用《中华人民共和国民法典》总则编若干问题的解释",
                "sxx": 3,
                "gbrq": "2022-02-25",
                "flxz": "司法解释",
            }
        ]
    }
    res_jieshi = parse_search_response(
        json.dumps(payload_jieshi, ensure_ascii=False).encode("utf-8"),
        content_type="application/json",
        expected_law="《最高人民法院关于适用〈中华人民共和国民法典〉总则编若干问题的解释》",
    )
    assert res_jieshi["id"] == "bbb-jieshi"


def test_06_flk_id_passthrough_and_download_chain():
    """⑥（T65）flk_id 白名单透传 + 新三步链路：flk_id 跳过搜索 -> download/pc 取直链 -> docx 切条。"""
    # 搜索请求体硬校验字段（缺 link / orderByParam 上游即"系统异常"）
    spec = build_search_request("中华人民共和国民法典")
    assert spec["method"] == "POST"
    body_obj = json.loads(spec["body"].decode("utf-8"))
    assert body_obj["dataList"][0]["fieldName"] == "title"
    assert body_obj["dataList"][0]["searchType"] == 1
    assert body_obj["dataList"][0]["link"] == 0
    assert "orderByParam" in body_obj

    dl_addr = build_download_request("bbb-123")
    assert dl_addr["method"] == "GET"
    assert "format=docx" in dl_addr["url"]
    assert "bbbs=bbb-123" in dl_addr["url"]

    # parse_download_response：提取 data.url；内网 urlIn 显式报错；SPA HTML 显式报错
    ok_payload = json.dumps(
        {"code": 200, "msg": "操作成功", "data": {"url": "https://flkoss.example.com/a.docx", "urlIn": "http://172.16.0.1/a.docx"}},
        ensure_ascii=False,
    ).encode("utf-8")
    assert parse_download_response(ok_payload)["download_url"] == "https://flkoss.example.com/a.docx"

    intranet_payload = json.dumps(
        {"code": 200, "msg": "操作成功", "data": {"urlIn": "http://172.16.0.1/a.docx"}}
    ).encode("utf-8")
    with pytest.raises(LawFetchError) as exc_intra:
        parse_download_response(intranet_payload)
    assert "内网" in str(exc_intra.value)

    spa_html = "<!DOCTYPE html><html><body><div id='app'></div></body></html>".encode("utf-8")
    with pytest.raises(LawFetchError) as exc_spa_dl:
        parse_download_response(spa_html, content_type="text/html")
    assert "SPA" in str(exc_spa_dl.value) or "HTML" in str(exc_spa_dl.value)

    # 白名单 flk_id 透传
    import tempfile as _tempfile

    with _tempfile.TemporaryDirectory() as td:
        wl = Path(td) / "law_whitelist.yaml"
        wl.write_text(
            "source:\n"
            "  name: \"国家法律法规数据库\"\n"
            "laws:\n"
            "  - slug: \"test\"\n"
            "    law: \"《测试法》\"\n"
            "    flk_id: \"bbb-fixed-id\"\n"
            "    enabled: true\n",
            encoding="utf-8",
            newline="\n",
        )
        entries = load_law_whitelist(wl, only_enabled=True)
        assert len(entries) == 1
        assert entries[0]["flk_id"] == "bbb-fixed-id"

    # fetch_single_law 全链路（flk_id 跳过搜索）：sender 按 URL 分流返回 download/pc JSON 与 docx 字节
    doc = docx.Document()
    doc.add_paragraph("《测试法》")
    doc.add_paragraph("第一条 为了测试新同步链路。")
    doc.add_paragraph("一、总则")
    doc.add_paragraph("第二条 法条正文必须完整。")
    buf = io.BytesIO()
    doc.save(buf)
    docx_bytes = buf.getvalue()

    dl_json = json.dumps(
        {"code": 200, "msg": "操作成功", "data": {"url": "https://flkoss.example.com/test.docx"}},
        ensure_ascii=False,
    ).encode("utf-8")

    def fake_sender(req_spec, timeout=10.0):
        url = str(req_spec.get("url") or "")
        if "/law-search/download/pc" in url:
            return 200, {"content-type": "application/json"}, dl_json
        if url.startswith("https://flkoss.example.com/"):
            return 200, {"content-type": "application/octet-stream"}, docx_bytes
        raise AssertionError(f"意外请求：{url}")

    res = law_fetcher_mod.fetch_single_law(
        {"law": "《测试法》", "slug": "test", "official_file": "test.json", "flk_id": "bbb-fixed-id"},
        http_sender=fake_sender,
    )
    assert res["law"] == "《测试法》"
    art_nos = [a["article"] for a in res["articles"]]
    assert art_nos == ["第一条", "第二条"]
    by_no = {a["article"]: a["content"] for a in res["articles"]}
    # “一、总则”节标题未被拼入上一条（T65 新增过滤规则）
    assert "总则" not in by_no["第一条"]
    assert by_no["第一条"] == "为了测试新同步链路。"