# -*- coding: utf-8 -*-
"""T11 误报反馈记忆库单元测试（审查侧编写）。

全部用 tmp_path 隔离 db，绝不触碰 data/feedback.db。
"""
import pytest

from core.interfaces import Finding
from core import feedback as fb


def _finding(rule_id='penalty_over_limit',
             quote='约定违约金为合同金额的50%，超过公司红线20%'):
    return Finding(rule_id, '违约金比例过高', 'high', '违约责任',
                   '《民法典》第585条', '第五条', quote, '说明', '建议')


# ---------------------------------------------------------------- 建库与 CRUD
def test_init_db_idempotent(tmp_path):
    p = tmp_path / 'sub' / 'feedback.db'  # 父目录不存在也应自动创建
    path1 = fb.init_db(str(p))
    path2 = fb.init_db(str(p))
    assert path1 == path2 == str(p)
    assert p.exists()


def test_add_feedback_validation(tmp_path):
    db = str(tmp_path / 'feedback.db')
    with pytest.raises(ValueError):
        fb.add_feedback('r1', 'text', 'bogus', db_path=db)
    with pytest.raises(ValueError):
        fb.add_feedback('', 'text', 'false_positive', db_path=db)
    with pytest.raises(ValueError):
        fb.add_feedback('r1', '', 'false_positive', db_path=db)
    fid = fb.add_feedback('r1', 'text', 'false_positive', db_path=db)
    assert isinstance(fid, int) and fid > 0


def test_load_feedback_desc_and_fields(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fb.add_feedback('r1', 'a', 'false_positive', db_path=db)
    fb.add_feedback('r2', 'b', 'confirmed', db_path=db)
    rows = fb.load_feedback(db_path=db)
    assert [r['id'] for r in rows] == [2, 1]  # id 倒序
    # T18 schema 演进：feedback 表新增 tenant_id 列（默认 'default'），返回键集随之扩展
    assert set(rows[0]) == {'id', 'rule_id', 'clause_text', 'action', 'created_at', 'tenant_id'}


def test_delete_feedback(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fid = fb.add_feedback('r1', 'a', 'false_positive', db_path=db)
    assert fb.delete_feedback(fid, db_path=db) is True
    assert fb.delete_feedback(fid, db_path=db) is False  # 再删已不存在
    assert fb.delete_feedback(None, db_path=db) is False
    assert fb.delete_feedback(999, db_path=str(tmp_path / 'ghost.db')) is False  # 库不存在


# ---------------------------------------------------------------- 抑制判定
def test_is_suppressed_requires_same_rule_id(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fb.add_feedback('other_rule', '约定违约金为合同金额的50%，超过公司红线20%',
                    'false_positive', db_path=db)
    rows = fb.load_feedback(db_path=db)
    assert fb.is_suppressed(_finding(), rows) is False


def test_is_suppressed_exact_after_normalize(tmp_path):
    db = str(tmp_path / 'feedback.db')
    # 记忆文本用全角数字/标点，归一化后与 quote 完全一致 → 抑制并回写 feedback_id
    fb.add_feedback('penalty_over_limit', '约定违约金为合同金额的５０％，超过公司红线２０％',
                    'false_positive', db_path=db)
    rows = fb.load_feedback(db_path=db)
    f = _finding()
    assert fb.is_suppressed(f, rows) is True
    assert f.feedback_id == rows[0]['id']


def test_is_suppressed_similar_band(tmp_path):
    db = str(tmp_path / 'feedback.db')
    # 同款条款少了个尾巴（相似度约 0.91 ≥ 0.85）——"同类条款"应宽匹配
    fb.add_feedback('penalty_over_limit', '约定违约金为合同金额的50%，超过公司红线',
                    'false_positive', db_path=db)
    rows = fb.load_feedback(db_path=db)
    assert fb.is_suppressed(_finding(), rows) is True


def test_is_suppressed_confirmed_action_not_suppress(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fb.add_feedback('penalty_over_limit', '约定违约金为合同金额的50%，超过公司红线20%',
                    'confirmed', db_path=db)
    rows = fb.load_feedback(db_path=db)
    assert fb.is_suppressed(_finding(), rows) is False


def test_is_suppressed_dissimilar_text(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fb.add_feedback('penalty_over_limit', '双方应遵守保密义务，不得向任何第三方披露',
                    'false_positive', db_path=db)
    rows = fb.load_feedback(db_path=db)
    assert fb.is_suppressed(_finding(), rows) is False


def test_is_suppressed_empty_rows():
    assert fb.is_suppressed(_finding(), []) is False


# ---------------------------------------------------------------- 分级
def test_apply_feedback_split_and_order(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fb.add_feedback('penalty_over_limit', _finding().quote, 'false_positive', db_path=db)
    f_hit1 = _finding()
    f_clean = _finding(rule_id='deposit_over_limit')
    f_hit2 = _finding()
    active, suppressed = fb.apply_feedback([f_hit1, f_clean, f_hit2], db_path=db)
    assert active == [f_clean]
    assert suppressed == [f_hit1, f_hit2]           # 保序
    assert getattr(f_hit1, 'suppressed', False) is True
    assert hasattr(f_clean, 'suppressed') is False  # 未命中者不打标记


def test_apply_feedback_empty_db_all_active(tmp_path):
    db = str(tmp_path / 'feedback.db')
    fs = [_finding(), _finding(rule_id='deposit_over_limit')]
    active, suppressed = fb.apply_feedback(fs, db_path=db)
    assert active == fs
    assert suppressed == []
