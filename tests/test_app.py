# -*- coding: utf-8 -*-
"""T10 工作台冒烟测试：AppTest 渲染无异常 + 筛选联动 + 阈值注入/持久化。

AppTest（streamlit.testing）在进程内模拟脚本运行，不启服务、不连网。
"""
from pathlib import Path

import pytest
import yaml

st = pytest.importorskip('streamlit')
from streamlit.testing.v1 import AppTest  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / 'data' / 'sample_contracts' / '测试服务合同-含风险样本.docx'


def _boot() -> AppTest:
    return AppTest.from_file(str(ROOT / 'app.py'), default_timeout=60)


def _widget(elements, key):
    """按 widget key 从 ElementList 中取元素。"""
    for el in elements:
        if getattr(el, 'key', None) == key:
            return el
    raise AssertionError(f'widget {key} not found')


# ---------------------------------------------------------------- 首页渲染
def test_phase_a_renders():
    at = _boot()
    at.run()
    assert not at.exception
    assert len(at.file_uploader) == 1
    assert any('合同风险审查 Agent' in (m.value or '') for m in at.markdown)


# ---------------------------------------------------------------- 详情页渲染 + 筛选
def test_phase_b_render_and_filter():
    from core.orchestrator import run_review
    from core.report import report_bytes

    result = run_review(str(SAMPLE))  # 纯规则，13 处埋点
    at = _boot()
    at.session_state['review_result'] = result
    at.session_state['review_name'] = SAMPLE.name
    at.session_state['review_mode'] = 'rules'
    at.session_state['report_docx'] = report_bytes(result)
    at.session_state['upload_path'] = str(SAMPLE)
    at.run()
    assert not at.exception

    # 统计卡与左栏条款列表渲染（条款正文以 markdown 注入）
    page_text = '\n'.join(m.value or '' for m in at.markdown)
    assert '首部' in page_text

    # 风险卡（expander 标签）渲染 13 条纯规则发现
    labels = [e.label for e in at.expander]
    assert any('违约金比例过高' in x for x in labels)
    assert any('存在未填写空白处' in x for x in labels)

    # 筛选联动：等级=高风险后，低风险规则从风险列表消失
    assert _widget(at.selectbox, 'f_sev').value == '全部等级'
    _widget(at.selectbox, 'f_sev').set_value('高风险')
    at.run()
    assert not at.exception
    captions = '\n'.join(c.value or '' for c in at.caption)
    assert '显示' in captions and '/ 16 条' in captions
    labels = [e.label for e in at.expander]
    assert any('违约金比例过高' in x for x in labels)
    assert not any('存在未填写空白处' in x for x in labels)


# ---------------------------------------------------------------- 端到端：执行审查
def test_execute_review_end_to_end(tmp_path, monkeypatch):
    """上传 → 点击开始审查（含状态机观察器与临时 config_dir）→ 自动进入详情页。"""
    import core.feedback as fb
    monkeypatch.setattr(fb, 'DB_PATH', tmp_path / 'feedback.db')  # 隔离：勿触碰真实记忆库
    at = _boot()
    at.run()
    data = SAMPLE.read_bytes()
    at.file_uploader[0].set_value(
        (SAMPLE.name, data,
         'application/vnd.openxmlformats-officedocument.wordprocessingml.document'))
    at.run()  # 本轮 btn_run 已随上传值启用
    _widget(at.button, 'btn_run').click()
    at.run()
    assert not at.exception

    result = at.session_state.get('review_result')
    assert result is not None
    assert at.session_state.get('review_mode') == 'rules'
    assert len(result.findings) == 16  # 主验收样本 13 处埋点 + 3 项全文级缺失（SLA/发票/数据合规）全召回
    assert at.session_state.get('report_docx')  # Word 报告字节流已缓存

    # 换一份 → 清空会话回到首页
    _widget(at.button, 'btn_new').click()
    at.run()
    assert at.session_state.get('review_result') is None
    assert len(at.file_uploader) == 1


# ---------------------------------------------------------------- T11 误报记忆端到端
def test_feedback_flow_end_to_end(tmp_path, monkeypatch):
    """预置误报记忆 → 审查自动抑制 → UI 恢复 → 记忆行删除（整链路）。"""
    import core.feedback as fb
    from core.orchestrator import run_review

    # 隔离 db：接管模块级默认路径（apply_feedback/add_feedback 均读它）
    monkeypatch.setattr(fb, 'DB_PATH', tmp_path / 'feedback.db')

    # 取样本合同 penalty 发现的原文 quote 作为误报记忆文本
    base = run_review(str(SAMPLE))
    target = next(f for f in base.findings if f.rule_id == 'penalty_over_limit')
    fb.add_feedback(target.rule_id, target.quote, 'false_positive')

    # UI 端到端：上传 → 开始审查 → 主列表 12 条 + 已忽略区 1 条
    at = _boot()
    at.run()
    at.file_uploader[0].set_value(
        (SAMPLE.name, SAMPLE.read_bytes(),
         'application/vnd.openxmlformats-officedocument.wordprocessingml.document'))
    at.run()
    _widget(at.button, 'btn_run').click()
    at.run()
    assert not at.exception

    result = at.session_state.get('review_result')
    assert result is not None and len(result.findings) == 15
    sup = at.session_state.get('suppressed_findings') or []
    assert len(sup) == 1
    assert getattr(sup[0], 'suppressed', False) is True
    assert getattr(sup[0], 'feedback_id', None) is not None  # 审查侧修复项：恢复按钮依赖它
    stats = result.stats
    assert stats['high'] + stats['medium'] + stats['low'] == 15  # 统计与明细一致（Word 同源）

    labels = [e.label for e in at.expander]
    assert any('已忽略' in x for x in labels)
    assert not any('违约金比例过高' in x for x in labels)  # 主列表不再出现被抑制规则

    # 恢复 → 回到 13 条，且 SQLite 记忆行确已删除
    _widget(at.button, 'fb_restore_0').click()
    at.run()
    assert not at.exception
    assert len(at.session_state['review_result'].findings) == 16
    assert not (at.session_state.get('suppressed_findings') or [])
    assert fb.load_feedback() == []
    assert any('违约金比例过高' in e.label for e in at.expander)  # 主列表恢复显示


# ---------------------------------------------------------------- 阈值注入与持久化
def test_build_config_dir_patches_meta():
    from app import build_config_dir
    import shutil

    d = build_config_dir({'penalty_max_pct': 33, 'our_city': '上海市'})
    try:
        with open(Path(d) / 'rules.yaml', 'r', encoding='utf-8') as f:
            cfg = yaml.safe_load(f)
        assert cfg['meta']['penalty_max_pct'] == 33
        assert cfg['meta']['our_city'] == '上海市'
        assert len(cfg['rules']) == 23  # 规则条目不受影响
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_persist_meta_keeps_comments(tmp_path):
    import shutil
    from app import persist_meta

    dst = tmp_path / 'rules.yaml'
    shutil.copy(ROOT / 'config' / 'rules.yaml', dst)
    changed = persist_meta({'penalty_max_pct': 30, 'our_city': '上海市'}, path=dst)
    assert set(changed) == {'penalty_max_pct', 'our_city'}

    txt = dst.read_text(encoding='utf-8')
    assert '# 违约金上限' in txt  # 行尾注释保留
    data = yaml.safe_load(txt)
    assert data['meta']['penalty_max_pct'] == 30
    assert data['meta']['our_city'] == '上海市'
    assert len(data['rules']) == 23


def test_observer_restores_modules():
    """进度观察器退出后，core 模块函数必须还原为原函数（不被包装污染）。"""
    import core.parser
    import core.splitter
    import core.llm_review
    import core.rule_engine
    from app import progress_observer

    originals = {
        core.parser: 'parse_document',
        core.splitter: 'split_clauses',
        core.rule_engine: 'run_rules',
        core.llm_review: 'extract_global_context',
        core.llm_review: 'review_clauses',
    }
    before = {mod: getattr(mod, attr) for mod, attr in originals.items()}
    rows = {s: _FakePh() for s in
            ('PARSE', 'SPLIT', 'LLM_EXTRACT', 'RULE_CHECK', 'LLM_SEMANTIC')}
    with progress_observer(rows):
        assert core.parser.parse_document is not before[core.parser]  # 运行期间已包装
    after = {mod: getattr(mod, attr) for mod, attr in originals.items()}
    assert after == before  # 退出后逐一还原


class _FakePh:
    """AppTest 外替代 st.empty 的最小占位对象。"""

    def markdown(self, *args, **kwargs):
        pass
