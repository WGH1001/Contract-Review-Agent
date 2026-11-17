# -*- coding: utf-8 -*-
"""T10 Streamlit 工作台 [Gemini-Flash] —— Web 端合同审查工作台（W3）

复刻演示原型《合同风险审查Agent-演示Demo-v2.html》的核心结构：
    上传合同 → st.status 逐节点运行（live 观察 orchestrator 状态机）→
    统计卡 + 流程节点卡 → 筛选（等级/来源）→ 左右分屏
    （左：条款原文，命中标红；右：风险卡片，展开看 quote/建议/依据）→
    下载 Word 报告（report_bytes）→ 侧边栏红线阈值（改后即生效）。

实现约定（不触碰 INTERFACE.md 红线）：
    - 不修改 core 任何签名与逻辑；单一事实源仍是 orchestrator.run_review。
    - 逐节点进度：运行期间对 core 模块函数做属性级包装，try/finally 保证还原，
      只是"观察"状态机，不复制编排逻辑。
    - 侧边栏阈值：写入临时 config_dir/rules.yaml 传给 run_review（其原生支持
      config_dir 参数）；原始 config/rules.yaml 仅在用户点"保存"时更新，
      用保注释的行级正则替换，不整文件重写。
    - Word 报告字节流在审查完成后构建一次，缓存于 session_state，
      避免每次控件交互都重建 docx。

运行：streamlit run app.py
"""
import html
import os
import re
import shutil
import sys
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.rule_engine import load_rules  # noqa: E402
from core.orchestrator import run_review  # noqa: E402
from core.report import report_bytes  # noqa: E402
from core.parser import parse_document  # noqa: E402

RULES_PATH = ROOT / 'config' / 'rules.yaml'
UPLOAD_TYPES = ['docx', 'pdf', 'txt']

MODE_RULES = '纯规则（零 token · 秒级）'
MODE_LLM = '规则 + AI 语义审查（约 1-3 分钟）'

SEV_LABEL = {'high': '高', 'medium': '中', 'low': '低'}
SEV_EMOJI = {'high': '🔴', 'medium': '🟠', 'low': '🟡'}
SEV_COLOR = {'high': '#dc2626', 'medium': '#ea580c', 'low': '#b45309'}
STEP_LABELS = {
    'PARSE': '📄 解析', 'SPLIT': '✂ 条款切分', 'LLM_EXTRACT': '🧠 全局定义',
    'RULE_CHECK': '⚖ 红线引擎', 'LLM_SEMANTIC': '🤖 语义审查', 'REPORT': '📋 报告',
}

DISCLAIMER = ('本工作台由合同风险审查 Agent 自动生成结果，仅作签约前初审参考；'
              '未标红条款不代表完全无风险，重要合同请以法务或律师审核为准。')

_CSS = """
<style>
.stat{background:#fff;border:1px solid #dde5ee;border-radius:12px;padding:14px 8px;text-align:center}
.stat .n{font-size:24px;font-weight:bold;line-height:1.3}
.stat .l{font-size:11.5px;color:#64748b;margin-top:4px}
.node{background:#fff;border:1px solid #dde5ee;border-radius:9px;padding:10px;text-align:center}
.node .nd{font-size:11px;color:#64748b;margin-top:3px}
.node .ns{display:inline-block;margin-top:5px;font-size:10.5px;padding:1px 9px;border-radius:99px;background:#dcfce7;color:#16a34a}
.clause{padding:7px 9px;border-radius:6px;border:1px solid transparent;margin-bottom:6px;font-size:12.5px}
.clause.hit{background:#fff7f7;border-color:#fecaca}
.clause .cn{font-weight:bold;color:#16324f}
.clause .cb{color:#f87171;margin-left:6px;font-size:11px}
.clause .body{color:#64748b;margin-top:2px}
</style>
"""


# ---------------------------------------------------------------- 状态机观察器
def _step_detail(step: str, out) -> str:
    """从各节点返回值提取一行人类可读的产出摘要（与 orchestrator trace 同口径）。"""
    if step == 'PARSE':
        return f"{out.pages}页 · {len(out.text):,}字符"
    if step == 'SPLIT':
        return f"{len(out)} 条款"
    if step == 'LLM_EXTRACT':
        return f"合同类型：{out.get('合同类型') or '未识别'}"
    if step == 'RULE_CHECK':
        return f"发现 {len(out)} 处规则风险"
    if step == 'LLM_SEMANTIC':
        return f"AI 新增 {len(out)} 条语义发现"
    return '完成'


@contextmanager
def progress_observer(rows: dict):
    """运行期间包装 core 模块函数，逐节点回写进度到 rows[step] 占位符。

    仅属性级临时替换，finally 必还原；不改变任何行为与返回值。
    orchestrator 内部以 `parser.parse_document(...)` 等模块属性方式调用，
    故该包装可被状态机在调用点感知到。
    """
    import core.parser as _parser
    import core.splitter as _splitter
    import core.rule_engine as _rule_engine
    import core.llm_review as _llm_review

    specs = [
        (_parser, 'parse_document', 'PARSE'),
        (_splitter, 'split_clauses', 'SPLIT'),
        (_llm_review, 'extract_global_context', 'LLM_EXTRACT'),
        (_rule_engine, 'run_rules', 'RULE_CHECK'),
        (_llm_review, 'review_clauses', 'LLM_SEMANTIC'),
    ]
    installed = []

    def _wrap(orig, step):
        label = STEP_LABELS[step]

        def wrapper(*args, **kwargs):
            rows[step].markdown(f"⏳ **{label}** 执行中…")
            t0 = time.perf_counter()
            try:
                out = orig(*args, **kwargs)
            except Exception:
                rows[step].markdown(f"❌ **{label}** 失败")
                raise
            rows[step].markdown(
                f"✅ **{label}** — {_step_detail(step, out)}（{time.perf_counter() - t0:.1f}s）")
            return out

        return wrapper

    try:
        for mod, attr, step in specs:
            orig = getattr(mod, attr)
            setattr(mod, attr, _wrap(orig, step))
            installed.append((mod, attr, orig))
        yield
    finally:
        for mod, attr, orig in installed:
            setattr(mod, attr, orig)


# ---------------------------------------------------------------- 配置：阈值
def _meta_defaults() -> dict:
    """当前 rules.yaml 的 meta（供侧边栏控件初始值）。"""
    return load_rules().get('meta', {})


def current_thresholds() -> dict:
    """读取侧边栏控件值，合成 meta 增量补丁。"""
    meta = _meta_defaults()
    ss = st.session_state
    city = (ss.get('cfg_city') or meta.get('our_city') or '北京市').strip()
    return {
        'penalty_max_pct': int(ss.get('cfg_penalty', meta.get('penalty_max_pct', 20))),
        'deposit_max_pct': int(ss.get('cfg_deposit', meta.get('deposit_max_pct', 20))),
        'payment_max_days': int(ss.get('cfg_days', meta.get('payment_max_days', 60))),
        'overdue_max_wanfen': int(ss.get('cfg_wanfen', meta.get('overdue_max_wanfen', 5))),
        'our_city': city,
        'our_side': ss.get('cfg_side') or meta.get('our_side') or '乙方',
    }


def build_config_dir(patch: dict) -> str:
    """把侧边栏阈值写入临时 config 目录（含 rules.yaml），返回目录路径。

    orchestrator.run_review(config_dir=...) 原生支持从该目录读取规则库，
    因此阈值变更无需触碰 core、也无需改动用户的 rules.yaml。
    """
    d = tempfile.mkdtemp(prefix='cra_cfg_')
    cfg = load_rules()
    cfg['meta'].update(patch)
    with open(os.path.join(d, 'rules.yaml'), 'w', encoding='utf-8') as f:
        yaml.safe_dump(cfg, f, allow_unicode=True, sort_keys=False)
    return d


def persist_meta(patch: dict, path=RULES_PATH) -> list:
    """把阈值写回规则库文件的 meta 段（保留注释与结构），返回被改写的键列表。

    行级正则只替换 `键: 值` 的值部分，行尾 `# 注释` 原样保留；
    仅处理首个 `rules:` 之前的 meta 段，规则条目不受影响。
    """
    with open(path, 'r', encoding='utf-8') as f:
        lines = f.readlines()
    changed, in_meta = [], True
    for i, line in enumerate(lines):
        if line.rstrip() == 'rules:':
            in_meta = False
            continue
        if not in_meta or ':' not in line:
            continue
        key = line.strip().split(':', 1)[0].strip()
        if key not in patch:
            continue
        m = re.match(r'^(\s*' + re.escape(key) + r':\s*)(.*?)(\s{2,}#.*)?$', line.rstrip('\n'))
        if not m:
            continue
        val = str(patch[key])
        if re.search(r'[\s:#，]', val):  # 含特殊字符的值加引号，保证 YAML 合法
            val = '"' + val.replace('"', "'") + '"'
        lines[i] = f"{m.group(1)}{val}{m.group(3) or ''}\n"
        changed.append(key)
    with open(path, 'w', encoding='utf-8') as f:
        f.writelines(lines)
    return changed


# ---------------------------------------------------------------- 会话管理
def clear_review():
    """清空本轮审查会话状态并删除上传临时文件。"""
    p = st.session_state.pop('upload_path', None)
    for k in ('review_result', 'review_name', 'review_mode', 'report_docx',
              'suppressed_findings'):
        st.session_state.pop(k, None)
    if p:
        try:
            os.remove(p)
        except OSError:
            pass


def _ensure_upload_tmp(file_bytes: bytes, file_name: str) -> str:
  """上传内容落盘为临时文件（保留扩展名供 parser 识别），返回路径。"""
  sig = (file_name, len(file_bytes))
  old_path = st.session_state.get('upload_path')
  if old_path and os.path.exists(old_path):
    if st.session_state.get('_upload_sig') == sig:
      return old_path
    try:
      os.remove(old_path)
    except OSError:
      pass
  fd, path = tempfile.mkstemp(
      prefix='cra_', suffix=Path(file_name).suffix or '.txt'
  )
  with os.fdopen(fd, 'wb') as f:
    f.write(file_bytes)
  st.session_state['upload_path'] = path
  st.session_state['_upload_sig'] = sig
  return path


# ---------------------------------------------------------------- 审查执行
def execute_review(upload_path: str, use_llm: bool):
    """跑一次完整审查：st.status 逐节点渲染，成功则写会话并 rerun 进详情页。"""
    cfg_dir = build_config_dir(current_thresholds())
    try:
        with st.status('Agent 审查执行中…', expanded=True) as box:
            rows = {}
            for step in (
                    'PARSE',
                    'SPLIT',
                    'LLM_EXTRACT',
                    'RULE_CHECK',
                    'LLM_SEMANTIC',
                    'REPORT',
            ):
                ph = st.empty()
                if step in ('LLM_EXTRACT', 'LLM_SEMANTIC') and not use_llm:
                    ph.markdown(f'· **{STEP_LABELS[step]}** — 跳过（纯规则模式）')
                else:
                    ph.markdown(f'· **{STEP_LABELS[step]}** — 待执行')
                rows[step] = ph

            t0 = time.perf_counter()
            try:
                with progress_observer(rows):
                    result = run_review(upload_path, config_dir=cfg_dir, use_llm=use_llm)
            except Exception as e:
                box.update(label='审查失败', state='error', expanded=True)
                st.error(f'{e}')
                bad_path = st.session_state.pop('upload_path', None)
                st.session_state.pop('_upload_sig', None)
                if bad_path:
                    try:
                        os.remove(bad_path)
                    except OSError:
                        pass
                if use_llm:
                    st.info(
                        '提示：AI 语义审查需要环境变量 ZHIPU_API_KEY（智谱开放平台）。'
                        '可先切到"纯规则"模式验证链路，或检查 Key 后重试。'
                    )
                return
            total = time.perf_counter() - t0
            rows['REPORT'].markdown(f"✅ **{STEP_LABELS['REPORT']}** — 报告数据就绪（{total:.1f}s）")
            box.update(label=f'审查完成 ✓（{total:.1f}s）', state='complete', expanded=False)
    finally:
        shutil.rmtree(cfg_dir, ignore_errors=True)

    st.session_state['review_result'] = result
    st.session_state['review_mode'] = 'llm' if use_llm else 'rules'
    st.session_state.setdefault('review_name', Path(upload_path).stem)
    # T11 误报记忆：主列表 / 已忽略区分级；Word 报告只含 active
    from core.feedback import apply_feedback
    active, suppressed = apply_feedback(result.findings)
    result.findings = active  # 保序替换，编排器已排好序
    for f in suppressed:
        f.suppressed = True
    st.session_state['suppressed_findings'] = suppressed
    # 按 active 重算三级计数，保证报告统计与明细一致
    for k in ('high', 'medium', 'low'):
        result.stats[k] = sum(1 for x in active if x.severity == k)
    st.session_state['report_docx'] = report_bytes(result)  # 构建一次，缓存复用
    st.rerun()


# ---------------------------------------------------------------- 页面渲染
def _stat_card(col, value, label: str, color: str):
    col.markdown(
        f"<div class='stat'><div class='n' style='color:{color}'>{value}</div>"
        f"<div class='l'>{label}</div></div>", unsafe_allow_html=True)


def render_phase_b(use_llm: bool):
    """审查详情页：统计卡 + 流程节点 + 筛选 + 左右分屏 + 下载。"""
    result = st.session_state['review_result']
    name = st.session_state.get('review_name', '未命名合同')
    mode = st.session_state.get('review_mode', 'rules')
    stats = result.stats
    if not st.session_state.get('report_docx'):
        st.session_state['report_docx'] = report_bytes(result)

    # -- 头部 --
    h1, h2, h3 = st.columns([6, 1, 1])
    h1.markdown(f"### 📑 {name}")
    h1.caption(f"审查方式：{'规则 + AI 语义审查' if mode == 'llm' else '纯规则'} · "
               f"双引擎：确定性红线（零 token）+ LLM 语义审查（quote 逐字溯源）")
    if h2.button('📤 换一份', key='btn_new', use_container_width=True):
        clear_review()
        st.rerun()
    if h3.button('🔄 重新审查', key='btn_rerun', use_container_width=True,
                 help='使用侧边栏当前阈值重新审查同一份文件'):
        execute_review(st.session_state['upload_path'], use_llm)

    # -- 统计卡 --
    sc = st.columns(5)
    _stat_card(sc[0], stats.get('high', 0), '高风险', SEV_COLOR['high'])
    _stat_card(sc[1], stats.get('medium', 0), '中风险', SEV_COLOR['medium'])
    _stat_card(sc[2], stats.get('low', 0), '低风险', SEV_COLOR['low'])
    _stat_card(sc[3], stats.get('clause_count', 0), f"条款 · {stats.get('chars', 0):,} 字", '#2563eb')
    if mode == 'llm':
        _stat_card(sc[4], f"¥{stats.get('cost', 0):.4f}",
                   f"成本 · 耗时 {stats.get('elapsed_sec', 0)}s", '#16a34a')
    else:
        _stat_card(sc[4], '¥0', f"零 token · 耗时 {stats.get('elapsed_sec', 0)}s", '#16a34a')

    # -- 流程节点卡（来自 orchestrator trace，与演示原型的 fstep 横排对应） --
    node_cols = st.columns(len(result.trace))
    for col, t in zip(node_cols, result.trace):
        col.markdown(
            f"<div class='node'><b>{STEP_LABELS.get(t['step'], t['step'])}</b>"
            f"<div class='nd'>{html.escape(str(t.get('detail', '')))}</div>"
            f"<span class='ns'>✓ {t.get('elapsed', 0)}s</span></div>", unsafe_allow_html=True)

    # -- T12 人工确认提示：与 Word 报告尾部「需人工确认清单」同口径 --
    n_confirm = sum(1 for f in result.findings
                    if f.severity == 'high'
                    and (f.rule_id.startswith('llm_') or '经验判断' in (f.legal_basis or '')))
    if n_confirm:
        st.info(f'⚖ 其中 {n_confirm} 条为 AI 语义/经验判断类高风险，已列入 Word 报告尾部'
                f'「需人工确认清单」，建议法务逐条复核后再决策。')

    # -- 下载 + 筛选 --
    dl, fc1, fc2 = st.columns([1.2, 1, 1])
    dl.download_button(
        '📥 下载 Word 审查报告', data=st.session_state['report_docx'],
        file_name=f"审查报告_{Path(name).stem}.docx",
        mime='application/vnd.openxmlformats-officedocument.wordprocessingml.document',
        key='btn_download', use_container_width=True)
    sev = fc1.selectbox('等级', ['全部等级', '高风险', '中风险', '低风险'], key='f_sev')
    src = fc2.selectbox('来源', ['全部来源', '规则引擎', 'AI 语义'], key='f_src')

    def _keep(f) -> bool:
        ok_sev = sev == '全部等级' or SEV_LABEL.get(f.severity) == sev[0]
        is_ai = f.rule_id.startswith('llm_')
        ok_src = src == '全部来源' or (src == 'AI 语义') == is_ai
        return ok_sev and ok_src

    findings = [f for f in result.findings if _keep(f)]
    n_ai = sum(1 for f in result.findings if f.rule_id.startswith('llm_'))
    st.caption(f"显示 {len(findings)} / {len(result.findings)} 条"
               f"（规则 {len(result.findings) - n_ai} + AI {n_ai}）")

    # -- 左右分屏 --
    left, right = st.columns(2, gap='medium')

    with left:
        st.markdown('#### 📖 合同原文（命中条款标红）')
        hits = {}
        for f in result.findings:  # 命中数始终按全量发现统计，不受筛选影响
            if f.clause_no and f.clause_no != '全篇':
                hits[f.clause_no] = hits.get(f.clause_no, 0) + 1
        # ReviewResult 只携带条款偏移量，不携带全文——UI 层按偏移量重读原文切片
        text = ''
        up_path = st.session_state.get('upload_path')
        if up_path and os.path.exists(up_path):
            try:
                text = parse_document(up_path).text
            except Exception:
                text = ''  # 原文不可得时降级为仅显示条款编号/标题
        for c in result.clauses:
            n = hits.get(c.no, 0)
            raw = text[c.start:c.end] if text else (c.title or '')
            body = ' '.join(raw.split())
            if len(body) > 160:
                body = body[:160] + '…'
            badge = f"<span class='cb'>●命中 {n} 处</span>" if n else ''
            st.markdown(
                f"<div class='clause{' hit' if n else ''}'>"
                f"<span class='cn'>{html.escape(c.no)}</span>{badge}"
                f"<div class='body'>{html.escape(body)}</div></div>", unsafe_allow_html=True)
        n_full = sum(1 for f in result.findings if f.clause_no == '全篇')
        if n_full:
            st.caption(f"另有 {n_full} 项全文级风险（如缺失条款），见右侧列表。")

    with right:
        st.markdown('#### 🚨 发现的风险（点击展开建议）')
        if not findings:
            st.success('未发现风险点（零风险对照合同属正常结果）。')
        for i, f in enumerate(findings):
            is_ai = f.rule_id.startswith('llm_')
            tag = ' 🟣 AI' if is_ai else ''
            label = (f"{SEV_EMOJI.get(f.severity, '⚪')} [{SEV_LABEL.get(f.severity, '?')}] "
                     f"{f.clause_no} · {f.rule_name}{tag}")
            with st.expander(label):
                quote = f.quote[:200] + ('…' if len(f.quote) > 200 else '')
                st.markdown(f"**📎 原文摘录**\n>\n> {html.escape(quote)}", unsafe_allow_html=True)
                st.markdown(f"**说明**：{html.escape(f.message)}")
                st.success(f"💡 {f.suggestion}")
                st.caption(f"⚖ 依据：{f.legal_basis} ｜ 类别：{f.category}")
                from core.feedback import add_feedback
                c1, c2 = st.columns(2)
                if c1.button('👎 误报', key=f'fb_fp_{i}', use_container_width=True):
                    try:
                        fid = add_feedback(f.rule_id, f.quote, 'false_positive')
                    except Exception as e:
                        st.error(f'写入反馈失败：{e}')
                    else:
                        f.suppressed = True
                        f.feedback_id = fid  # 供"恢复"按钮定位并删除记忆行
                        st.session_state.setdefault('suppressed_findings', []).append(f)
                        if f in result.findings:
                            result.findings.remove(f)
                        st.toast('已记录误报：下次同类条款不再打扰')
                        st.rerun()
                if c2.button('👍 确认', key=f'fb_ok_{i}', use_container_width=True):
                    try:
                        add_feedback(f.rule_id, f.quote, 'confirmed')
                    except Exception as e:
                        st.error(f'写入反馈失败：{e}')
                    else:
                        st.toast('已确认该风险')
                        st.rerun()

    # -- 审计轨迹 --
    from core.feedback import delete_feedback
    from core.rule_engine import SEVERITY_RANK
    suppressed = st.session_state.get('suppressed_findings') or []
    if suppressed:
        with st.expander(f'🗑 已忽略（误报记忆 {len(suppressed)} 条）'):
            for j, f in enumerate(suppressed):
                c_info, c_btn = st.columns([5, 1])
                is_ai = f.rule_id.startswith('llm_')
                tag = '🟣 AI' if is_ai else ''
                c_info.markdown(f"{SEV_EMOJI.get(f.severity, '⚪')} [{SEV_LABEL.get(f.severity, '?')}] "
                                f"{f.clause_no} · {f.rule_name} {tag}")
                if c_btn.button('↩ 恢复', key=f'fb_restore_{j}'):
                    delete_feedback(getattr(f, 'feedback_id', None))
                    suppressed.remove(f)
                    result.findings.append(f)
                    result.findings.sort(key=lambda x: (SEVERITY_RANK.get(x.severity, 3), x.pos))
                    st.rerun()

    with st.expander('🔍 Agent 审计轨迹（状态机 trace）'):
        st.table([{'步骤': STEP_LABELS.get(t['step'], t['step']),
                   '产出': t.get('detail', ''),
                   '耗时': f"{t.get('elapsed', 0)}s"} for t in result.trace])
        if mode == 'llm':
            st.caption(f"Token：输入 {stats.get('prompt_tokens', 0)} + 输出 "
                       f"{stats.get('completion_tokens', 0)} ｜ 预估成本 {stats.get('cost', 0):.4f} 元")


def render_phase_a(use_llm: bool):
    """首页：上传 + 开始审查。"""
    st.markdown('### ⚖ 合同风险审查 Agent')
    _n_rules = len(load_rules().get('rules', []))
    st.caption(f'双引擎：{_n_rules} 条红线规则（确定性 · 零 token · 可复现）+ 大模型语义审查'
               '（GLM · quote 逐字溯源防幻觉）· 内部试用')

    up = st.file_uploader('上传合同文件（Word / PDF / TXT）', type=UPLOAD_TYPES, key='uploader')
    if up is not None:
        st.session_state['review_name'] = up.name

    if st.button('🚀 开始审查', type='primary', disabled=up is None, key='btn_run'):
        path = _ensure_upload_tmp(up.getvalue(), up.name)
        execute_review(path, use_llm)

    with st.expander('ℹ️ 使用说明'):
        st.markdown(
            "- **纯规则**模式零 token、秒级完成，适合快速过一遍红线；\n"
            "- **规则 + AI** 模式叠加语义审查（跨条款关联推理），需环境变量 "
            "`ZHIPU_API_KEY`，单份成本约 0.01 元；\n"
            "- 每条 AI 发现都附**原文逐字摘录**（quote 溯源），编造内容会被自动丢弃；\n"
            "- 侧边栏可调整红线阈值（违约金/定金/付款周期/日利率/我方主体与城市），"
            "改后点击「重新审查」即生效。")


# ---------------------------------------------------------------- 侧边栏
def render_sidebar() -> bool:
    """渲染侧边栏（审查方式 + 红线阈值 + 持久化），返回是否启用 LLM。"""
    meta = _meta_defaults()
    with st.sidebar:
        st.markdown('## ⚙ 审查配置')
        mode = st.radio('审查方式', [MODE_RULES, MODE_LLM], key='mode_radio', index=0,
                        help='纯规则零 token 秒级；AI 语义审查需 ZHIPU_API_KEY')

        st.divider()
        st.markdown('### 红线阈值')
        st.caption('调整后点击「开始审查 / 重新审查」即生效')
        st.session_state.setdefault('cfg_penalty', int(meta.get('penalty_max_pct', 20)))
        st.session_state.setdefault('cfg_deposit', int(meta.get('deposit_max_pct', 20)))
        st.session_state.setdefault('cfg_days', int(meta.get('payment_max_days', 60)))
        st.session_state.setdefault('cfg_wanfen', int(meta.get('overdue_max_wanfen', 5)))
        st.session_state.setdefault('cfg_side', str(meta.get('our_side', '乙方')))
        st.session_state.setdefault('cfg_city', str(meta.get('our_city', '北京市')))

        st.slider('违约金上限（%）', 5, 50, key='cfg_penalty',
                  help='对应规则 penalty_over_limit（民法典第585条）')
        st.slider('定金上限（%）', 5, 50, key='cfg_deposit',
                  help='对应规则 deposit_over_limit（民法典第586条）')
        st.slider('付款周期上限（天）', 15, 180, key='cfg_days')
        st.slider('逾期日利率上限（万分之）', 1, 15, key='cfg_wanfen')
        st.selectbox('我方合同主体', ['乙方', '甲方'], key='cfg_side',
                     help='用于知识产权归属判定')
        st.text_input('我方所在城市', key='cfg_city', help='用于管辖法院判定')

        with st.expander('💾 保存到规则库文件'):
            st.caption('写入 config/rules.yaml 的 meta 段（保留注释），'
                       '对工作台与 CLI 的全部后续审查生效。')
            if st.button('保存当前阈值', key='btn_save'):
                changed = persist_meta(current_thresholds())
                if changed:
                    st.success(f"已写入：{', '.join(changed)}")
                else:
                    st.warning('未匹配到任何配置键，未写入')

        st.divider()
        n_rules = len(load_rules().get('rules', []))
        key_ok = '✓' if os.environ.get('ZHIPU_API_KEY') else '✗ 未配置'
        _meta_ver = load_rules().get('meta', {}).get('version', '')
        st.caption(f"规则库 {_meta_ver} · {n_rules} 条红线")
        st.caption(f"模型环境：demo=智谱开放平台（Key {key_ok}）")
        st.caption('商用形态：私有化 GLM——改 config/models.yaml 即切换，合同数据不出内网。')
    return mode == MODE_LLM


# ---------------------------------------------------------------- 入口
def main():
    st.set_page_config(page_title='合同风险审查 Agent', page_icon='⚖', layout='wide')
    st.markdown(_CSS, unsafe_allow_html=True)

    use_llm = render_sidebar()

    if st.session_state.get('review_result') is not None:
        render_phase_b(use_llm)
    else:
        render_phase_a(use_llm)

    st.divider()
    st.caption(DISCLAIMER)


if __name__ == '__main__':
    main()