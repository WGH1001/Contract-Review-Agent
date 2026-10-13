# -*- coding: utf-8 -*-
"""命令行审查入口（T4 完成后可用）。

用法:
    python run_review.py <合同文件> [--llm] [--out 输出目录]
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    ap = argparse.ArgumentParser(description='合同风险审查 Agent（W1 规则引擎版）')
    ap.add_argument('file', help='合同文件路径')
    ap.add_argument('--llm', action='store_true', help='启用 LLM 语义审查（W2）')
    ap.add_argument('--out', default=str(ROOT / 'output'))
    args = ap.parse_args()

    from core.orchestrator import run_review
    result = run_review(args.file, use_llm=args.llm)

    s = result.stats
    print(f"审查完成: {s['clause_count']} 条款 / {s['high']}高 {s['medium']}中 {s['low']}低 "
          f"/ 耗时 {s['elapsed_sec']}s")
    for f in result.findings:
        print(f"  [{f.severity.upper():6}] {f.clause_no} {f.rule_name}: {f.message}")
    print(f"共 {len(result.findings)} 条风险。报告生成将在 T4-REPORT 阶段接入。")


if __name__ == '__main__':
    main()
