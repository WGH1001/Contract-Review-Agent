# -*- coding: utf-8 -*-
"""T51 单元测试：知识库法条排序与时间戳元数据。

覆盖 HANDOVER_V2.md T51 验收线：
    1. 新增法条写入 created_at / updated_at；
    2. 更新法条刷新 updated_at 并保留 created_at；
    3. 四键排序（created_at / updated_at / law / title）与升降序；
    4. 非法 sort_by / order 参数返回 HTTP 422。
"""
import json
import re

from tests.test_knowledge_t49 import t49_env


def test_01_add_statute_writes_timestamps(t49_env):
    client = t49_env["client"]
    item = {
        "law": "《T51测试法》",
        "article": "第一条",
        "title": "时间戳",
        "keywords": ["T51"],
        "content": "T51 新增时间戳测试。",
    }
    resp = client.post(
        "/api/knowledge/statutes",
        json=item,
        headers=t49_env["admin_headers"],
    )
    assert resp.status_code == 200
    entry = resp.json()["entry"]
    timestamp_pattern = r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$"
    assert re.match(timestamp_pattern, entry["created_at"])
    assert re.match(timestamp_pattern, entry["updated_at"])


def test_02_update_refreshes_updated_at_and_keeps_created_at(t49_env):
    client = t49_env["client"]
    original_created_at = "2000-01-01 00:00:00"

    update_req = {
        "law": "《中华人民共和国民法典》",
        "article": "第五百八十五条",
        "title": "违约金调减与增加",
        "keywords": ["违约金"],
        "content": "更新后的法条内容。",
    }
    resp = client.put(
        "/api/knowledge/statutes",
        json=update_req,
        headers=t49_env["admin_headers"],
    )
    assert resp.status_code == 200
    entry = resp.json()["entry"]
    assert entry["created_at"]
    assert entry["updated_at"]
    assert entry["created_at"]
    assert entry["updated_at"]

    # 写入一条带原始 created_at 的旧数据后再次编辑，验证保留逻辑
    data = json.loads(t49_env["statutes_path"].read_text(encoding="utf-8"))
    for row in data["articles"]:
        if row["law"] == update_req["law"] and row["article"] == update_req["article"]:
            row["created_at"] = original_created_at
            row["updated_at"] = "2000-01-02 00:00:00"
            break
    t49_env["statutes_path"].write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    resp = client.put(
        "/api/knowledge/statutes",
        json=update_req,
        headers=t49_env["admin_headers"],
    )
    assert resp.status_code == 200
    entry = resp.json()["entry"]
    assert entry["created_at"] == original_created_at
    assert entry["updated_at"] != "2000-01-02 00:00:00"


def test_03_sorting_by_law_title_and_timestamps(t49_env):
    client = t49_env["client"]

    resp = client.get(
        "/api/knowledge/statutes",
        params={"sort_by": "law", "order": "asc"},
        headers=t49_env["spec_headers"],
    )
    assert resp.status_code == 200
    laws = [item["law"] for item in resp.json()["items"]]
    assert laws == sorted(laws)

    resp = client.get(
        "/api/knowledge/statutes",
        params={"sort_by": "title", "order": "desc"},
        headers=t49_env["spec_headers"],
    )
    assert resp.status_code == 200
    titles = [item["title"] for item in resp.json()["items"]]
    assert titles == sorted(titles, reverse=True)

    resp = client.get(
        "/api/knowledge/statutes",
        params={"sort_by": "created_at", "order": "desc"},
        headers=t49_env["spec_headers"],
    )
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert all(item["created_at"] for item in items)
    times = [item["created_at"] for item in items]
    assert times == sorted(times, reverse=True)

    resp = client.get(
        "/api/knowledge/statutes",
        params={"sort_by": "updated_at", "order": "asc"},
        headers=t49_env["spec_headers"],
    )
    assert resp.status_code == 200
    times = [item["updated_at"] for item in resp.json()["items"]]
    assert times == sorted(times)


def test_04_invalid_sort_params_return_422(t49_env):
    client = t49_env["client"]
    resp_bad_sort = client.get(
        "/api/knowledge/statutes",
        params={"sort_by": "bad"},
        headers=t49_env["spec_headers"],
    )
    assert resp_bad_sort.status_code == 422

    resp_bad_order = client.get(
        "/api/knowledge/statutes",
        params={"order": "up"},
        headers=t49_env["spec_headers"],
    )
    assert resp_bad_order.status_code == 422

def test_05_batch_append_preserves_created_at_for_existing_key(t49_env):
    client = t49_env["client"]
    original_created_at = "1999-12-31 00:00:00"
    data = json.loads(t49_env["statutes_path"].read_text(encoding="utf-8"))
    data["articles"][0]["created_at"] = original_created_at
    data["articles"][0]["updated_at"] = "1999-12-31 00:00:01"
    t49_env["statutes_path"].write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    old_row = data["articles"][0]
    imported = [
        {
            "law": old_row["law"],
            "article": old_row["article"],
            "title": old_row["title"] + "更新",
            "keywords": old_row.get("keywords", []),
            "content": old_row["content"] + "更新",
        }
    ]
    resp = client.post(
        "/api/knowledge/statutes/batch",
        json={"mode": "append", "articles": imported},
        headers=t49_env["admin_headers"],
    )
    assert resp.status_code == 200

    stored = json.loads(t49_env["statutes_path"].read_text(encoding="utf-8"))
    updated = next(
        row
        for row in stored["articles"]
        if row["law"] == old_row["law"] and row["article"] == old_row["article"]
    )
    assert updated["created_at"] == original_created_at
    assert updated["updated_at"] != "1999-12-31 00:00:01"
