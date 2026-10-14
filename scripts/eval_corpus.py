# -*- coding: utf-8 -*-
"""W4-① 批量回归评测：逐份跑审查管线 → 汇总召回/误报/成本/耗时 → 输出评测报告。

用法:
    python scripts/eval_corpus.py                 # 纯规则回归（秒级、零成本）
    python scripts/eval_corpus.py --llm           # 规则+AI 全量回归（15份约20-40分钟）
    python scripts/eval_corpus.py --dir data/real_contracts --gt none
                                                  # 真实合同盲测（无标注，只出清单与耗时，人工复核）

两种模式:
    ground-truth 模式（默认）: 对照 data/ground_truth/corpus_ground_truth.json 的 expected 规则集，
        统计 召回(expected 命中) / 误报(计划外规则) —— 与 generate_corpus.py 自检同口径。
    盲测模式(--gt none): 不判对错，逐份输出发现清单 + 成本/耗时，供人工复核确认。

输出（output/eval/，已 gitignore）:
    eval_<模式>_<时间戳>.md   —— 人读评测报告（汇总指标 + 逐份明细表）
    eval_<模式>_<时间戳>.csv  —— 逐份指标行（含 pages/chars/elapsed，供 W4-③ 页数-耗时曲线汇总用）

说明:
    - 召回/误报只按"规则引擎"口径统计；AI 发现（rule_id 前缀 llm_）单列计数，
      避免把语义审查的合理增量算成规则误报。
    - 单份失败（如扫描件解析不了）记 FAIL 行继续跑，不中断整场评测。
"""
import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.orchestrator import run_review  # noqa: E402

DEFAULT_CORPUS_DIR = ROOT / 'data' / 'sample_contracts' / 'corpus'
DEFAULT_GT = ROOT / 'data' / 'ground_truth' / 'corpus_ground_truth.json'
DEFAULT_OUT = ROOT / 'output' / 'eval'

CSV_FIELDS = ['file', 'pages', 'chars', 'clause_count', 'expected_n', 'hit_n',
              'missed', 'extra', 'n_rules', 'n_ai', 'high', 'medium', 'low',
              'cost', 'elapsed_sec', 'status']


def load_gt(path) -> dict:
    """读 ground truth，返回 {文件名: set(expected 规则id)}；path 为 None/不存在 → {}。"""
    if not path:
        return {}
    p = Path(path)
    if not p.exists():
        return {}
    data = json.loads(p.read_text(encoding='utf-8'))
    return {row['file']: set(row['expected']) for row in data.get('corpus', [])}


def eval_one(path: Path, expected: set, use_llm: bool) -> dict:
    """跑一份合同，返回该份的全部评测指标（含 result 引用）。"""
    result = run_review(str(path), use_llm=use_llm)
    findings = result.findings
    rule_f = [f for f in findings if not f.rule_id.startswith('llm_')]
    ai_f = [f for f in findings if f.rule_id.startswith('llm_')]
    found = {f.rule_id for f in rule_f}
    exp = set(expected or [])
    hit, miss, extra = exp & found, exp - found, found - exp
    s = result.stats
    return {
        'file': path.name, 'pages': s.get('pages', 0), 'chars': s.get('chars', 0),
        'clause_count': s.get('clause_count', 0), 'expected_n': len(exp),
        'hit_n': len(hit), 'missed': sorted(miss), 'extra': sorted(extra),
        'n_rules': len(rule_f), 'n_ai': len(ai_f),
        'high': s.get('high', 0), 'medium': s.get('medium', 0), 'low': s.get('low', 0),
        'cost': s.get('cost', 0.0), 'elapsed_sec': s.get('elapsed_sec', 0.0),
        'status': 'OK', '_result': result,
    }


def fmt_row(r: dict) -> str:
    """控制台逐份进度行（与 generate_corpus 自检同风格）。"""
    if r['status'] != 'OK':
        return f"[FAIL] {r['file']:22} {r.get('error', '')}"
    base = (f"[OK  ] {r['file']:22} 预期{r['expected_n']:2} 命中{r['hit_n']:2}"
            f" 规则{r['n_rules']:2} AI{r['n_ai']:2} 耗时{r['elapsed_sec']:6.1f}s")
    if r['expected_n']:
        base += (f" 漏:{r['missed']}" if r['missed'] else '')
        base += (f" 计划外:{r['extra']}" if r['extra'] else '')
    else:
        base += (f" 发现:{r['extra']}" if r['extra'] else ' 无发现')
    return base


def write_report(rows: list, mode: str, out_dir: Path, use_llm: bool,
                 corpus_dir: str = '') -> tuple:
    """汇总并落盘 md 报告 + csv 明细，返回 (md_path, csv_path)。"""
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime('%Y%m%d_%H%M%S')
    tag = ('llm' if use_llm else 'rule') + ('_blind' if mode == 'blind' else '')
    md_path = out_dir / f'eval_{tag}_{ts}.md'
    csv_path = out_dir / f'eval_{tag}_{ts}.csv'

    ok_rows = [r for r in rows if r['status'] == 'OK']
    fail_rows = [r for r in rows if r['status'] != 'OK']
    total_exp = sum(r['expected_n'] for r in ok_rows)
    total_hit = sum(r['hit_n'] for r in ok_rows)
    total_extra = sum(len(r['extra']) for r in ok_rows if r['expected_n'] > 0)
    recall = (total_hit / total_exp * 100) if total_exp else None
    total_cost = sum(r['cost'] for r in ok_rows)
    total_sec = sum(r['elapsed_sec'] for r in ok_rows)
    pages_list = [r['pages'] for r in ok_rows]

    lines = []
    ap = lines.append
    ap('# 批量回归评测报告')
    ap('')
    ap(f"- 模式：{'规则 + AI 语义' if use_llm else '纯规则'}"
       f"{' · 盲测（无标注，人工复核）' if mode == 'blind' else ' · ground truth 对照'}")
    ap(f"- 时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    ap(f"- 语料目录：{corpus_dir}")
    ap('')
    ap('| 指标 | 值 |')
    ap('|---|---|')
    ap(f"| 语料份数 | {len(rows)}（成功 {len(ok_rows)} / 失败 {len(fail_rows)}） |")
    if recall is not None:
        ap(f"| 规则召回率 | {total_hit}/{total_exp} = {recall:.1f}% |")
        ap(f"| 规则误报总数 | {total_extra} |")
    ap(f"| AI 语义发现总数 | {sum(r['n_ai'] for r in ok_rows)} |")
    ap(f"| 总成本 | {total_cost:.4f} 元 |")
    ap(f"| 总耗时 / 平均 | {total_sec:.1f}s / {total_sec / len(ok_rows):.1f}s |")
    if pages_list:
        ap(f"| 页数范围 | {min(pages_list)} ~ {max(pages_list)} 页 |")
    ap('')

    ap('## 逐份明细')
    ap('')
    ap('| 文件 | 页/字 | 条款 | 预期/命中 | 规则+AI | 高/中/低 | 成本(元) | 耗时(s) | 差异 |')
    ap('|---|---|---|---|---|---|---|---|---|')
    for r in ok_rows:
        diff = ''
        if r['expected_n'] or mode != 'blind':
            if r['missed']:
                diff += f"漏:{','.join(r['missed'])} "
            if r['extra'] and (r['expected_n'] or mode != 'blind'):
                diff += f"计划外:{','.join(r['extra'])}"
        ap(f"| {r['file']} | {r['pages']}/{r['chars']:,} | {r['clause_count']} "
           f"| {r['expected_n']}/{r['hit_n']} | {r['n_rules']}+{r['n_ai']} "
           f"| {r['high']}/{r['medium']}/{r['low']} | {r['cost']:.4f} | {r['elapsed_sec']:.1f} "
           f"| {diff or '—'} |")
    for r in fail_rows:
        ap(f"| {r['file']} | — | — | — | — | — | — | — | FAIL:{r.get('error', '')[:40]} |")
    ap('')

    if mode == 'blind':
        ap('> 盲测模式不判对错：请人工逐份复核"发现"列，确认的写入记忆（误报按钮），'
           '漏报的补充进 ground truth，作为下一轮回归基准。')

    # 逐份风险明细（人工复核用：每条含等级/来源/条款/风险点/说明/建议）
    ap('')
    ap('## 逐份风险明细（供人工复核）')
    for r in ok_rows:
        result = r.get('_result')
        if not result or not result.findings:
            continue
        ap(f'### {r["file"]}')
        for i, f in enumerate(result.findings, 1):
            src = 'AI' if f.rule_id.startswith('llm_') else '规则'
            sev = {'high': '高', 'medium': '中', 'low': '低'}.get(f.severity, '?')
            ap(f"{i}. **[{sev}|{src}]** {f.clause_no} · {f.rule_name} —— {f.message}")
            if f.suggestion:
                ap(f"   - 建议：{f.suggestion}")
            if src == 'AI' and f.quote:
                ap(f"   - 原文：{f.quote[:80]}")
        ap('')
    md_path.write_text('\n'.join(lines), encoding='utf-8')

    with open(csv_path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=CSV_FIELDS, extrasaction='ignore')
        w.writeheader()
        for r in rows:
            row = {k: r.get(k, '') for k in CSV_FIELDS}
            row['missed'] = ';'.join(r.get('missed', []))
            row['extra'] = ';'.join(r.get('extra', []))
            w.writerow(row)
    return md_path, csv_path


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description='合同审查批量回归评测（W4-①）')
    ap.add_argument('--dir', default=str(DEFAULT_CORPUS_DIR), help='语料目录')
    ap.add_argument('--gt', default=str(DEFAULT_GT),
                    help="ground truth json；传 'none' 进入盲测模式（不判对错）")
    ap.add_argument('--llm', action='store_true', help='启用规则+AI 全量审查')
    ap.add_argument('--out', default=str(DEFAULT_OUT), help='报告输出目录')
    args = ap.parse_args()

    corpus_dir = Path(args.dir)
    files = sorted([p for p in corpus_dir.iterdir()
                    if p.suffix.lower() in ('.docx', '.pdf', '.txt')])
    if not files:
        print(f'目录无合同文件：{corpus_dir}')
        return 1
    gt_map = {} if args.gt == 'none' else load_gt(args.gt)
    mode = 'blind' if args.gt == 'none' else 'gt'
    use_llm = args.llm

    print(f'评测开始：{len(files)} 份 · 模式={"规则+AI" if use_llm else "纯规则"}'
          f' · {"盲测" if mode == "blind" else "ground truth 对照"}')
    rows = []
    for p in files:
        expected = gt_map.get(p.name, set())
        try:
            r = eval_one(p, expected, use_llm)
        except Exception as e:  # 单份失败不中断整场评测
            r = {'file': p.name, 'status': 'FAIL', 'error': f'{type(e).__name__}: {e}',
                 'missed': [], 'extra': [], 'expected_n': len(expected), 'hit_n': 0,
                 'n_rules': 0, 'n_ai': 0, 'cost': 0.0, 'elapsed_sec': 0.0,
                 'pages': 0, 'chars': 0, 'clause_count': 0,
                 'high': 0, 'medium': 0, 'low': 0}
        rows.append(r)
        print(fmt_row(r), flush=True)

    md_path, csv_path = write_report(rows, mode, Path(args.out), use_llm, str(corpus_dir))
    ok_rows = [r for r in rows if r['status'] == 'OK']
    total_exp = sum(r['expected_n'] for r in ok_rows)
    total_hit = sum(r['hit_n'] for r in ok_rows)
    print('-' * 72)
    if total_exp:
        print(f'规则召回 {total_hit}/{total_exp} = {total_hit / total_exp * 100:.1f}%'
              f' ｜ 误报 {sum(len(r["extra"]) for r in ok_rows if r["expected_n"] > 0)} 处'
              f' ｜ 总成本 {sum(r["cost"] for r in ok_rows):.4f} 元'
              f' ｜ 平均耗时 {sum(r["elapsed_sec"] for r in ok_rows) / len(ok_rows):.1f}s')
    else:
        print(f'盲测完成：{len(ok_rows)} 份，共 {sum(r["n_rules"] + r["n_ai"] for r in ok_rows)} 条发现，'
              f'报告已生成，请人工复核')
    print(f'报告: {md_path.name} ｜ 明细: {csv_path.name}（含 pages/elapsed，供耗时曲线汇总）')
    return 0


if __name__ == '__main__':
    sys.exit(main())
