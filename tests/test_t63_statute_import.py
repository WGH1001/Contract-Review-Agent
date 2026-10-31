# -*- coding: utf-8 -*-
"""T63 单元测试：法条库智能导入（POST /api/knowledge/statutes/parse）与真伪核验（core/statute_verifier.py）。

覆盖任务卡 T63 全部验收要求：
    1. 官方底表四类真伪判定（verified / tampered / mismatched_article / not_found）+ 法规不在底表降级 unverifiable；
    2. 专项红线断言：
       - “正文抄底表第五百八十六条但条文号写成第五百八十五条”必须命中 mismatched_article；
       - “第五百八十六条正文里改两个字”必须命中 tampered 且差异片段 diffs 正确定位；
    3. 格式校验三分支：条文号正则 ^第[一二三四五六七八九十百千零两]+条$、正文 >=10 字、禁含截断省略号（… / ...）；
    4. POST /api/knowledge/statutes/parse 端点 mock LLM 解析（不入库）、自动计算 verify_status 与 conflict、未配 Key 返 422；
    5. 单条手动添加 POST /api/knowledge/statutes 保存前执行同款校验：conflict、tampered、mismatched_article 及格式非法一律 422 阻断，unverifiable 放行并带提示。
"""
import json

from fastapi.testclient import TestClient
import pytest

from backend.auth import create_token
from backend.database import get_session_factory, init_db
from backend.main import create_app
import backend.routers.knowledge as knowledge_router_mod
from backend.worker import TaskWorker, reset_worker
from core.interfaces import LLMResponse
import core.llm_gateway as llm_gateway_mod
import core.rag as rag_mod
import core.statute_verifier as statute_verifier_mod
from core.statute_verifier import validate_statute_format, verify_statute

# 任务卡 T63 指定底表测试样例
SAMPLE_OFFICIAL_CIVIL_CODE = {
    "law": "《中华人民共和国民法典》",
    "articles": [
        {
            "article": "第五百八十六条",
            "content": (
                "当事人可以约定一方向对方给付定金作为债权的担保。"
                "定金合同自实际交付定金时成立。定金的数额由当事人约定；"
                "但是，不得超过主合同标的额的百分之二十，超过部分不产生定金的效力。"
            ),
        },
        {
            "article": "第五百八十五条",
            "content": (
                "当事人可以约定一方违约时应当根据违约情况向对方支付一定数额的违约金，"
                "也可以约定因违约产生的损失赔偿额的计算方法。"
                "约定的违约金低于造成的损失的，人民法院或者仲裁机构可以根据当事人的请求予以增加；"
                "约定的违约金过分高于造成的损失的，人民法院或者仲裁机构可以根据当事人的请求予以适当减少。"
                "当事人就迟延履行约定违约金的，违约方支付违约金后，还应当履行债务。"
            ),
        },
        {
            "article": "第一百五十三条",
            "content": (
                "违反法律、行政法规的强制性规定的民事法律行为无效。"
                "但是，该强制性规定不导致该民事法律行为无效的除外。"
                "违背公序良俗的民事法律行为无效。"
            ),
        },
    ],
}


class FakeParseLLMClient:
    """离线 Mock LLM 客户端：供 POST /api/knowledge/statutes/parse 测试注入。"""

    def __init__(self, payload):
        self.payload = payload
        self.calls = []

    def chat(self, messages, model_tier="flash", max_tokens=None, reasoning_effort=None):
        self.calls.append({"messages": list(messages), "model_tier": model_tier})
        content = (
            json.dumps(self.payload, ensure_ascii=False)
            if isinstance(self.payload, (dict, list))
            else str(self.payload)
        )
        return LLMResponse(
            content=content,
            model="fake-glm-flash",
            prompt_tokens=100,
            completion_tokens=80,
            cost_estimate=0.0002,
        )


@pytest.fixture()
def t63_env(tmp_path, monkeypatch):
    """构建独立 tmp SQLite 库、隔离 knowledge 目录与小底表 official/minfadian.json。"""
    db_file = tmp_path / "t63_test.db"
    engine = init_db(f"sqlite:///{db_file.as_posix()}", seed=True)
    SessionLocal = get_session_factory(engine)

    fake_knowledge = tmp_path / "knowledge"
    fake_templates = fake_knowledge / "templates"
    fake_backup = fake_knowledge / "backup"
    fake_official = fake_knowledge / "official"
    fake_knowledge.mkdir(parents=True, exist_ok=True)
    fake_templates.mkdir(parents=True, exist_ok=True)
    fake_backup.mkdir(parents=True, exist_ok=True)
    fake_official.mkdir(parents=True, exist_ok=True)

    # 写入任务卡指定的官方底表测试样例
    official_file = fake_official / "minfadian.json"
    official_file.write_text(
        json.dumps(SAMPLE_OFFICIAL_CIVIL_CODE, ensure_ascii=False, indent=2),
        encoding="utf-8",
        newline="\n",
    )

    # 初始 statutes.json 仅预置第五百八十五条（用于测试 conflict 查重）
    fake_statutes = fake_knowledge / "statutes.json"
    fake_statutes.write_text(
        json.dumps(
            {
                "meta": {"version": "2.0", "count": 1, "updated_at": "2026-10-30"},
                "articles": [
                    {
                        "law": "《中华人民共和国民法典》",
                        "article": "第五百八十五条",
                        "title": "违约金约定与过高调减",
                        "keywords": ["违约金", "请求调减"],
                        "content": SAMPLE_OFFICIAL_CIVIL_CODE["articles"][1]["content"],
                    }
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
        "official_dir": fake_official,
        "statutes_path": fake_statutes,
    }

    worker.shutdown(wait=True)
    reset_worker()
    engine.dispose()
    rag_mod.reload_statutes_cache()


def test_01_verifier_four_verdicts_and_unverifiable(t63_env):
    """① 底表比对四类判定各一例 + 法规不在底表降级 unverifiable。"""
    official_dir = t63_env["official_dir"]
    art_586_exact = SAMPLE_OFFICIAL_CIVIL_CODE["articles"][0]["content"]

    # 1. verified：条文号+正文都与底表一致（含全半角标点/空格归一化容忍）
    res_verified = verify_statute(
        law="《中华人民共和国民法典》",
        article="第五百八十六条",
        content=art_586_exact.replace("；", "; "),
        official_dir=official_dir,
    )
    assert res_verified["verify_status"] == "verified"
    assert res_verified["similarity"] == 1.0
    assert res_verified["diffs"] == []
    assert res_verified["format_valid"] is True

    # 2. tampered：第五百八十六条正文里改两个字（将“百分之二十”改为“百分之五十”）
    tampered_text = art_586_exact.replace("百分之二十", "百分之五十")
    res_tampered = verify_statute(
        law="《中华人民共和国民法典》",
        article="第五百八十六条",
        content=tampered_text,
        official_dir=official_dir,
    )
    assert res_tampered["verify_status"] == "tampered"
    assert 0.85 <= res_tampered["similarity"] < 1.0
    assert len(res_tampered["diffs"]) >= 1
    diff0 = res_tampered["diffs"][0]
    assert "二十" in diff0["official"] or "二十" in diff0["detail"]
    assert "五十" in diff0["input"] or "五十" in diff0["detail"]

    # 3. mismatched_article：正文抄底表第五百八十六条，但条文号写成第五百八十五条
    res_mismatch = verify_statute(
        law="《中华人民共和国民法典》",
        article="第五百八十五条",
        content=art_586_exact,
        official_dir=official_dir,
    )
    assert res_mismatch["verify_status"] == "mismatched_article"
    assert res_mismatch["matched_article"] == "第五百八十六条"
    assert "正文与底表第五百八十六条一致" in res_mismatch["verify_message"]
    assert "条文号疑似有误" in res_mismatch["verify_message"]

    # 4. not_found：所属法规在底表中，但底表中无此条文号
    res_not_found = verify_statute(
        law="《中华人民共和国民法典》",
        article="第九百九十九条",
        content="当事人应当按照约定全面履行自己的合同义务并遵守诚实信用原则。",
        official_dir=official_dir,
    )
    assert res_not_found["verify_status"] == "not_found"

    # 5. unverifiable：法规不在底表中（降级允许入库，标注未核验）
    res_unverifiable = verify_statute(
        law="《中华人民共和国招标投标法》",
        article="第四十六条",
        content="招标人和中标人应当自中标通知书发出之日起三十日内订立书面合同。",
        official_dir=official_dir,
    )
    assert res_unverifiable["verify_status"] == "unverifiable"
    assert res_unverifiable["format_valid"] is True


def test_02_format_validation_branches():
    """② 格式校验三分支：条文号正则、正文不少于 10 字、禁含截断省略号。"""
    ok, errs = validate_statute_format(
        "第五百八十六条",
        "当事人可以约定一方向对方给付定金作为债权的担保。",
    )
    assert ok is True
    assert errs == []

    # 分支 1：条文号含阿拉伯数字或非“第…条”
    for bad_art in ("第586条", "五百八十六条", "第五百八十六章", "第1条"):
        valid, errors = validate_statute_format(bad_art, "这是一段长度超过十个字符的合法法条正文。")
        assert valid is False
        assert any("条文号" in e for e in errors)

    # 分支 2：正文少于 10 字
    valid_short, errs_short = validate_statute_format("第一条", "太短的正文")
    assert valid_short is False
    assert any("10" in e for e in errs_short)

    # 分支 3：正文包含截断省略号（… 或 ...）
    for truncated in (
        "当事人可以约定一方向对方给付定金作为债权的担保……",
        "当事人可以约定一方向对方给付定金作为债权的担保...",
    ):
        valid_trunc, errs_trunc = validate_statute_format("第五百八十六条", truncated)
        assert valid_trunc is False
        assert any("省略号" in e for e in errs_trunc)


def test_03_parse_endpoint_mock_llm_and_missing_key_422(t63_env, monkeypatch):
    """③ POST /api/knowledge/statutes/parse：mock LLM 返回候选列表（不入库），校验 verify_status 与 conflict；未配 Key 返 422。"""
    client = t63_env["client"]
    admin_headers = t63_env["admin_headers"]

    art_153 = SAMPLE_OFFICIAL_CIVIL_CODE["articles"][2]["content"]
    art_585 = SAMPLE_OFFICIAL_CIVIL_CODE["articles"][1]["content"]
    art_586 = SAMPLE_OFFICIAL_CIVIL_CODE["articles"][0]["content"]

    fake_llm_output = {
        "articles": [
            {
                "law": "《中华人民共和国民法典》",
                "article": "第一百五十三条",
                "title": "违法背俗无效",
                "keywords": ["合同无效", "强制性规定"],
                "content": art_153,
            },
            {
                "law": "《中华人民共和国民法典》",
                "article": "第五百八十五条",
                "title": "违约金调减",
                "keywords": ["违约金"],
                "content": art_585,
            },
            {
                "law": "《中华人民共和国民法典》",
                "article": "第五百八十六条",
                "title": "定金上限篡改测试",
                "keywords": ["定金"],
                "content": art_586.replace("百分之二十", "百分之三十"),
            },
        ]
    }
    fake_client = FakeParseLLMClient(fake_llm_output)
    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", lambda env=None: fake_client)

    resp = client.post(
        "/api/knowledge/statutes/parse",
        json={
            "raw_text": "第一百五十三条 违反法律...\n第五百八十五条...\n第五百八十六条...",
            "law_hint": "中华人民共和国民法典",
        },
        headers=admin_headers,
    )
    assert resp.status_code == 200
    body = resp.json()
    items = body["items"]
    assert len(items) == 3

    # 第 1 条：第一百五十三条 -> verified 且 conflict=False（库内尚未存）
    assert items[0]["article"] == "第一百五十三条"
    assert items[0]["verify_status"] == "verified"
    assert items[0]["conflict"] is False

    # 第 2 条：第五百八十五条 -> verified 但 conflict=True（库内已存在第五百八十五条）
    assert items[1]["article"] == "第五百八十五条"
    assert items[1]["verify_status"] == "verified"
    assert items[1]["conflict"] is True

    # 第 3 条：第五百八十六条（二十改为三十）-> tampered 且带 diffs
    assert items[2]["article"] == "第五百八十六条"
    assert items[2]["verify_status"] == "tampered"
    assert items[2]["conflict"] is False
    assert len(items[2]["diffs"]) >= 1

    # 确认 parse 端点绝不静默写入 statutes.json（库内仍只有初始 1 条）
    stored = json.loads(t63_env["statutes_path"].read_text(encoding="utf-8"))
    assert len(stored["articles"]) == 1

    # 未配 API Key 场景 -> 清晰返回 HTTP 422
    def raise_missing_key(env=None):
        raise RuntimeError("未配置环境变量 ZHIPU_API_KEY，禁止将 Key 硬编码进代码")

    monkeypatch.setattr(llm_gateway_mod, "get_llm_client", raise_missing_key)
    r_no_key = client.post(
        "/api/knowledge/statutes/parse",
        json={"raw_text": "第一百五十三条 违反法律、行政法规的强制性规定的民事法律行为无效。"},
        headers=admin_headers,
    )
    assert r_no_key.status_code == 422
    assert "API Key" in r_no_key.json()["detail"] or "未配置" in r_no_key.json()["detail"]


def test_04_manual_add_statute_blocks_conflict_tampered_mismatched_and_allows_unverifiable(t63_env):
    """④ 手动单条添加 POST /api/knowledge/statutes 保存前校验：
    conflict / tampered / mismatched_article / 格式错误 一律 422 阻断；verified 与 unverifiable 允许保存。
    """
    client = t63_env["client"]
    admin_headers = t63_env["admin_headers"]
    art_586 = SAMPLE_OFFICIAL_CIVIL_CODE["articles"][0]["content"]
    art_153 = SAMPLE_OFFICIAL_CIVIL_CODE["articles"][2]["content"]

    # 1. conflict 阻断：第五百八十五条已在库中 -> 422
    r_conflict = client.post(
        "/api/knowledge/statutes",
        json={
            "law": "《中华人民共和国民法典》",
            "article": "第五百八十五条",
            "title": "重复法条",
            "keywords": ["违约金"],
            "content": SAMPLE_OFFICIAL_CIVIL_CODE["articles"][1]["content"],
        },
        headers=admin_headers,
    )
    assert r_conflict.status_code == 422
    assert "已存在" in r_conflict.json()["detail"]

    # 2. tampered 阻断：第五百八十六条改两个字 -> 422
    r_tampered = client.post(
        "/api/knowledge/statutes",
        json={
            "law": "《中华人民共和国民法典》",
            "article": "第五百八十六条",
            "title": "定金上限篡改",
            "keywords": ["定金"],
            "content": art_586.replace("百分之二十", "百分之五十"),
        },
        headers=admin_headers,
    )
    assert r_tampered.status_code == 422
    assert "tampered" in r_tampered.json()["detail"]

    # 3. mismatched_article 阻断：抄第五百八十六条正文但条文号写成第一百五十三条 -> 422
    r_mismatch = client.post(
        "/api/knowledge/statutes",
        json={
            "law": "《中华人民共和国民法典》",
            "article": "第一百五十三条",
            "title": "张冠李戴条文",
            "keywords": ["定金"],
            "content": art_586,
        },
        headers=admin_headers,
    )
    assert r_mismatch.status_code == 422
    assert "mismatched_article" in r_mismatch.json()["detail"]
    assert "第五百八十六条" in r_mismatch.json()["detail"]

    # 4. 格式非法阻断（含阿拉伯数字条文号）-> 422
    r_bad_fmt = client.post(
        "/api/knowledge/statutes",
        json={
            "law": "《中华人民共和国招标投标法》",
            "article": "第46条",
            "title": "格式错误条文",
            "keywords": ["招投标"],
            "content": "招标人和中标人应当自中标通知书发出之日起三十日内订立书面合同。",
        },
        headers=admin_headers,
    )
    assert r_bad_fmt.status_code == 422

    # 5. unverifiable 放行但提示：不在官方底表中的法规 -> 200 OK 且返回 verify_status='unverifiable'
    r_unverifiable = client.post(
        "/api/knowledge/statutes",
        json={
            "law": "《中华人民共和国招标投标法》",
            "article": "第四十六条",
            "title": "按招标文件订立书面合同",
            "keywords": ["招标投标", "三十日"],
            "content": "招标人和中标人应当自中标通知书发出之日起三十日内，按照招标文件和中标人的投标文件订立书面合同。",
        },
        headers=admin_headers,
    )
    assert r_unverifiable.status_code == 200
    assert r_unverifiable.json()["verify_status"] == "unverifiable"
    assert "未核验" in r_unverifiable.json()["message"]

    # 6. verified 放行：第一百五十三条与官方底表一致 -> 200 OK 且 verify_status='verified'
    r_verified = client.post(
        "/api/knowledge/statutes",
        json={
            "law": "《中华人民共和国民法典》",
            "article": "第一百五十三条",
            "title": "违法背俗无效",
            "keywords": ["强制性规定", "公序良俗"],
            "content": art_153,
        },
        headers=admin_headers,
    )
    assert r_verified.status_code == 200
    assert r_verified.json()["verify_status"] == "verified"