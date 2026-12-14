# -*- coding: utf-8 -*-
"""生产上线台账清空工具：清空合同审查业务数据，保留账号/部门/规则配置。

用法（在部署机执行，DATABASE_URL 缺省读环境变量或本地 enterprise.db）：
    python scripts/reset_ledger.py                # 交互确认后清空
    python scripts/reset_ledger.py --yes          # 跳过确认
    python scripts/reset_ledger.py --db-url postgresql+psycopg2://user:pass@host:5432/db --yes

清空范围：report_shares / review_findings / qa_sessions / diff_records / review_tasks / contract_projects / audit_logs
保留范围：tenants（部门）/ users（账号密码）/ rule_configs（部门红线配置）
"""
import argparse
import os
import sys

from sqlalchemy import create_engine, text

TABLES = [
    'report_shares',
    'review_findings',
    'qa_sessions',
    'diff_records',
    'review_tasks',
    'contract_projects',
    'audit_logs',
]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description='清空合同审查业务台账（保留账号/部门/规则）')
    ap.add_argument('--db-url', default=os.environ.get('DATABASE_URL') or 'sqlite:///data/enterprise.db')
    ap.add_argument('--yes', action='store_true', help='跳过交互确认')
    args = ap.parse_args(argv)

    if not args.yes:
        answer = input(f'将清空 {args.db_url} 的全部审查台账（分享/发现/会话/比对历史/任务/主任务/审计），'
                       '账号与规则配置保留。确认请输入 YES：')
        if answer.strip() != 'YES':
            print('已取消。')
            return 1

    engine = create_engine(args.db_url)
    total = 0
    with engine.begin() as conn:
        for t in TABLES:
            result = conn.execute(text(f'DELETE FROM {t}'))
            n = result.rowcount or 0
            total += n
            print(f'  {t}: 清除 {n} 行')
        if engine.dialect.name == 'postgresql':
            for t in TABLES:
                conn.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{t}', 'id'), 1, false)"))
            print('  序列已重置（新任务从 id=1 起）')
    print(f'台账清空完成（共 {total} 行）。系统将以全新台账对外服务。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
