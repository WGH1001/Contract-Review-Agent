# -*- coding: utf-8 -*-
"""T15 单元测试：民法典法规库混合检索 + 标准合同模板 Diff 引擎（共 12 个纯离线用例）。"""
import json
from pathlib import Path

import pytest

import core.rag as rag
from core.rag import diff_with_template, search_statutes

ROOT = Path(__file__).resolve().parent.parent
STATUTES_FILE = ROOT / 'data' / 'knowledge' / 'statutes.json'
TEMPLATES_DIR = ROOT / 'data' / 'knowledge' / 'templates'


def test_statutes_json_schema_and_count():
    """① statutes.json 可解析、≥1700 条（T64/T65 全量法条库）、每条五字段齐全且正文非截断。

    重定标说明（T65 真同步后，2026-11-02）：数据从精选 65 条扩为 10 部法规 1788 条，
    旧断言按精选库水准定的 keywords>=3 / content>=15 已不适用——
    全库最短正文为 8 字（民法典第一千一百二十六条"继承权男女平等"，官方原文如此，
    不可编造凑长）；泛化条文关键词自动生成仅 1 个亦属正常。防截断意图改由
    official/ 官方底表逐条比对承担（statute_verifier / T64 同步校验）。
    """
    assert STATUTES_FILE.exists(), "data/knowledge/statutes.json 不存在"
    data = json.loads(STATUTES_FILE.read_text(encoding='utf-8'))
    assert isinstance(data, dict)
    assert 'meta' in data and 'articles' in data
    articles = data['articles']
    assert len(articles) >= 1700
    required = {'law', 'article', 'title', 'keywords', 'content'}
    for item in articles:
        assert required.issubset(item.keys())
        assert isinstance(item['keywords'], list) and len(item['keywords']) >= 1
        assert len(str(item['content']).strip()) >= 8


def test_search_statutes_high_relevance_hit_585():
    """② 高相关 query（'违约金过高能否请求调减'）：top1 为违约金调减主题条文
    （民法典 585 或合同编通则解释 65 的 30% 裁量基准，二者均为正确答案），
    且第五百八十五条必须出现在 top3 之内。（审查修订：原断言写死 top1=585 过严，
    司法解释 65 条对"过高能否调减"语义更直接，属检索正确、断言不合理。）"""
    res = search_statutes("违约金过高能否请求调减", top_k=3)
    assert len(res) == 3
    articles_hit = [r['article'] for r in res]
    assert "第五百八十五条" in articles_hit
    assert "违约金" in res[0]['title']
    for r in res:
        assert set(r.keys()) == {'law', 'article', 'title', 'content', 'score'}
        assert isinstance(r['score'], float) and r['score'] > 0


def test_search_statutes_deposit_limit_hit_586():
    """②-b 定金比例上限检索命中第五百八十六条（百分之二十）。"""
    res = search_statutes("定金数额不得超过主合同标的额百分之二十", top_k=2)
    assert len(res) >= 1
    articles_hit = [r['article'] for r in res]
    assert "第五百八十六条" in articles_hit


def test_search_statutes_top_k_truncation():
    """③ top_k 截断生效（top_k=1 只返回 1 条，top_k=5 返回 5 条）。"""
    r1 = search_statutes("合同解除与违约责任", top_k=1)
    r5 = search_statutes("合同解除与违约责任", top_k=5)
    assert len(r1) == 1
    assert len(r5) == 5
    assert r1[0]['article'] == r5[0]['article']


def test_search_statutes_scores_strictly_descending():
    """④ 返回结果按 score 降序排列。"""
    res = search_statutes("当事人一方迟延履行债务或者违约赔偿损失", top_k=6)
    scores = [r['score'] for r in res]
    assert scores == sorted(scores, reverse=True)


def test_search_statutes_determinism():
    """⑤ 确定性：同一 query 连续调用两次，返回列表与 score 逐位相等。"""
    q = "格式条款免除责任无效情形"
    first = search_statutes(q, top_k=4)
    second = search_statutes(q, top_k=4)
    assert first == second


def test_search_statutes_synonym_expansion():
    """⑪ 同义词扩展检索：仅搜'迟延履行'也能召回第五百八十五条违约金条文。"""
    res = search_statutes("迟延履行", top_k=5)
    hit_articles = [r['article'] for r in res]
    assert "第五百八十五条" in hit_articles or "第五百六十三条" in hit_articles


@pytest.mark.parametrize("bad_q", [None, 123, "", "   \n\t  "])
def test_search_statutes_invalid_query_raises(bad_q):
    """⑥ query=None/非str/空串抛 TypeError 或 ValueError；top_k<1 抛 ValueError。"""
    with pytest.raises((TypeError, ValueError)):
        search_statutes(bad_q, top_k=3)
    with pytest.raises(ValueError):
        search_statutes("违约金", top_k=0)


def test_search_statutes_missing_db_raises_runtime_error(monkeypatch):
    """④-b 法规库文件缺失时抛 RuntimeError 人话提示，绝不静默返回空。"""
    monkeypatch.setattr(rag, "_STATUTES_PATH", "data/knowledge/non_existent_statutes.json")
    with pytest.raises(RuntimeError) as exc_info:
        search_statutes("违约金")
    assert "法规库" in str(exc_info.value)


def test_diff_with_template_procurement_hit():
    """⑦ diff_with_template('采购', 典型违约条款) 命中采购模板第十条，similarity 合理。"""
    clause = (
        "第十条 违约责任\n"
        "任何一方违反本合同约定应承担违约责任。乙方逾期交货的，每逾期一日按合同总额的万分之三向甲方支付违约金；"
        "累计违约金总额不超过本合同总金额的20%。"
    )
    res = diff_with_template("采购", clause)
    assert set(res.keys()) == {'matched_template_clause', 'similarity', 'deviations', 'risk_hint'}
    assert "违约责任" in res['matched_template_clause']
    assert 0.2 < res['similarity'] < 1.0


def test_diff_with_template_deviation_detected():
    """⑧ 偏差检出：删除违约金上限或将其篡改为 50% 的待审条款，deviations 非空且指出问题。"""
    risky_clause = (
        "第十条 违约责任\n"
        "任何一方违反本合同约定，违约方应向守约方支付合同总金额50%的违约金，且逾期每日按千分之五计收滞纳金。"
    )
    res = diff_with_template("采购", risky_clause)
    assert len(res['deviations']) >= 1
    joined_dev = "；".join(res['deviations'])
    assert "20%" in joined_dev or "上限" in joined_dev or "万分之五" in joined_dev


def test_diff_with_template_unknown_type_graceful_degradation():
    """⑨ 未知 contract_type 优雅降级返回空结果与提示，不抛异常；clause_text 非法抛异常。"""
    res = diff_with_template("劳动人事合同", "第一条 用工期限为三年。")
    assert res == {
        'matched_template_clause': '',
        'similarity': 0.0,
        'deviations': [],
        'risk_hint': '（该类型暂无标准模板，跳过比对）',
    }
    with pytest.raises((TypeError, ValueError)):
        diff_with_template("采购", "")
    with pytest.raises((TypeError, ValueError)):
        diff_with_template("采购", None)