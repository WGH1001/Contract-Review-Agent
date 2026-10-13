# -*- coding: utf-8 -*-
"""命令行审查入口。

用法:
    python run_review.py <合同文件> [--llm] [--out 输出目录]
    --llm  启用大模型语义审查（W2）
审查完成自动在输出目录生成 Word 报告（默认 output/）。
"""
import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description='合同风险审查 Agent')
    ap.add_argument('file', help='合同文件路径')
    ap.add_argument('--llm', action='store_true', help='启用 LLM 语义审查')
    ap.add_argument('--out', default=str(ROOT / 'output'))
    args = ap.parse_args()

    from core.orchestrator import run_review
    from core.report import save_report

    result = run_review(args.file, use_llm=args.llm)
    s = result.stats

    report_path = save_report(result, os.path.join(
        args.out, f"审查报告_{os.path.splitext(s['document_name'])[0]}.docx"))

    mode = '规则+LLM' if args.llm else '纯规则'
    print(f"审查完成[{mode}]: {s['clause_count']} 条款 / {s['high']}高 {s['medium']}中 {s['low']}低"
          f" / 耗时 {s['elapsed_sec']}s"
          + (f" / 成本 {s['cost']}元" if args.llm else ''))
    for f in result.findings:
        tag = 'AI' if f.rule_id.startswith('llm_') else '规则'
        print(f"  [{f.severity.upper():6}|{tag}] {f.clause_no or '?'} {f.rule_name}: {f.message[:52]}")
    print(f"共 {len(result.findings)} 条风险。Word 报告: {report_path}")


if __name__ == '__main__':
    main()
