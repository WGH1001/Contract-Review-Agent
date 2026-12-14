# -*- coding: utf-8 -*-
"""T40 · SQLite → PostgreSQL 16 一次性迁移脚本（scripts/migrate_sqlite_to_pg.py）。

用法:
    .venv\\Scripts\\python scripts/migrate_sqlite_to_pg.py \
        --sqlite sqlite:///data/enterprise.db \
        --pg postgresql+psycopg2://cra_user:cra_pass@localhost:5432/contract_review

    --verify-only   只做逐表行数与首末行抽样比对，不写入
    --truncate      导入前按外键逆序清空 PG 目标表（幂等可重跑）

特性:
    1. 11 张表按外键依赖序迁移（tenants -> users -> user_model_configs ->
       rule_configs -> contract_projects -> review_tasks -> diff_records ->
       report_shares -> review_findings -> qa_sessions -> audit_logs，
       并在 review_tasks 落库后两段回填 contract_projects.final_task_id）；
    2. ORM 直传（JSON/DateTime/Boolean 由 SQLAlchemy 双方言透明序列化），
       merge 按 PK upsert（幂等）；
    3. 导入后对全部 11 张表执行 setval(pg_get_serial_sequence(...), max(id))
       校正自增序列，防止后续新建任务/主任务/会话主键冲突（Gemini 硬约束 2）；
    4. 停机读库铁律（Gemini 硬约束 3）：读取宿主机 data/enterprise.db 前
       请先 `docker stop contract-review-agent` 确保 WAL 落盘一致——本脚本
       不代做该操作，由调用方保证。
"""
import argparse
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.database import Base
from backend.models import (AuditLog, ContractProject, DiffRecord, QaSession, ReportShare,
                            ReviewFinding, ReviewTask, RuleConfig, Tenant, User, UserModelConfig)

# 外键依赖序（Gemini 硬约束 1：按外键依赖序迁移；contract_projects 在 review_tasks 之前，report_shares 在其之后）
TABLE_ORDER = [
    ('tenants', Tenant),
    ('users', User),
    ('user_model_configs', UserModelConfig),
    ('rule_configs', RuleConfig),
    ('contract_projects', ContractProject),
    ('review_tasks', ReviewTask),
    ('diff_records', DiffRecord),
    ('report_shares', ReportShare),
    ('review_findings', ReviewFinding),
    ('qa_sessions', QaSession),
    ('audit_logs', AuditLog),
]
TABLE_ORDER_REVERSED = list(reversed(TABLE_ORDER))


def run_migration(src_engine, dst_engine, truncate: bool = False) -> dict:
    """核心迁移函数（方言无关，可单元测试）：按外键序全量导 11 张表 + final_task_id 两段回填 + 序列校正。

    返回 {表名: 迁移行数} 字典。dst 已有数据时配合 truncate=True 清空重导。
    """
    Base.metadata.create_all(dst_engine)
    src = sessionmaker(bind=src_engine)()
    dst = sessionmaker(bind=dst_engine)()
    counts = {}
    pending_final_refs: list[tuple[int, int]] = []
    try:
        if truncate:
            for name, model in TABLE_ORDER_REVERSED:
                dst.query(model).delete()
            dst.commit()
        for name, model in TABLE_ORDER:
            rows = src.query(model).all()
            if name == 'contract_projects':
                for r in rows:
                    if r.final_task_id is not None:
                        pending_final_refs.append((int(r.id), int(r.final_task_id)))
                    dst.merge(ContractProject(
                        id=r.id,
                        project_code=r.project_code,
                        title=r.title,
                        customer_name=r.customer_name,
                        sales_owner=r.sales_owner,
                        signer_name=r.signer_name,
                        biz_status=r.biz_status,
                        final_task_id=None,
                        tenant_id=r.tenant_id,
                        creator_id=r.creator_id,
                        our_side=r.our_side,
                        business_scene=r.business_scene,
                        remark=r.remark,
                        created_at=r.created_at,
                        updated_at=r.updated_at,
                    ))
                dst.commit()
                counts[name] = len(rows)
                continue
            for r in rows:
                dst.merge(r)
            dst.commit()
            counts[name] = len(rows)
            if name == 'review_tasks' and pending_final_refs:
                for proj_id, final_tid in pending_final_refs:
                    proj_row = dst.query(ContractProject).filter_by(id=proj_id).first()
                    if proj_row is not None:
                        proj_row.final_task_id = final_tid
                dst.commit()
        # PG 序列校正（Gemini 硬约束 2）：仅 postgresql 方言执行
        if dst_engine.dialect.name == 'postgresql':
            for name, _model in TABLE_ORDER:
                dst.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{name}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {name}), 1))"
                ))
            dst.commit()
    finally:
        src.close()
        dst.close()
    return counts


def verify(src_engine, dst_engine) -> bool:
    """逐表行数比对 + 每表首末行 id 抽样比对。全一致返回 True。"""
    src = sessionmaker(bind=src_engine)()
    dst = sessionmaker(bind=dst_engine)()
    ok = True
    try:
        for name, model in TABLE_ORDER:
            sc = src.query(model).count()
            dc = dst.query(model).count()
            mark = 'OK' if sc == dc else 'MISMATCH'
            if sc != dc:
                ok = False
            print(f'  [{mark}] {name}: sqlite={sc} pg={dc}')
        for name, model in TABLE_ORDER:
            s_ids = (
                getattr(src.query(model).order_by(model.id.asc()).first(), 'id', None),
                getattr(src.query(model).order_by(model.id.desc()).first(), 'id', None),
            )
            d_ids = (
                getattr(dst.query(model).order_by(model.id.asc()).first(), 'id', None),
                getattr(dst.query(model).order_by(model.id.desc()).first(), 'id', None),
            )
            if s_ids != d_ids:
                ok = False
                print(f'  [MISMATCH] {name} 首末行 id: sqlite={s_ids} pg={d_ids}')
    finally:
        src.close()
        dst.close()
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description='SQLite → PostgreSQL 一次性迁移（T40）')
    parser.add_argument('--sqlite', default='sqlite:///data/enterprise.db',
                        help='源 SQLite 连接串')
    parser.add_argument('--pg', default='postgresql+psycopg2://cra_user:cra_pass@localhost:5432/contract_review',
                        help='目标 PostgreSQL 连接串（本机跑脚本用 localhost；容器内用 postgres）')
    parser.add_argument('--verify-only', action='store_true', help='只对账不写入')
    parser.add_argument('--truncate', action='store_true', help='导入前清空 PG 目标表（幂等可重跑）')
    args = parser.parse_args(argv)

    src_engine = create_engine(args.sqlite)
    dst_engine = create_engine(args.pg, pool_pre_ping=True)

    # 源库先补齐待执行迁移（如 T42 的 users.password_hash）——ORM 按模型
    # 查询要求源库结构与当前模型一致，否则 no such column
    from backend.database import _run_lightweight_migrations
    _run_lightweight_migrations(src_engine)

    if args.verify_only:
        ok = verify(src_engine, dst_engine)
        print('校验结果:', '全部一致 ✓' if ok else '存在不一致 ✗')
        return 0 if ok else 1

    print('开始迁移（11 张表，外键序）...')
    counts = run_migration(src_engine, dst_engine, truncate=args.truncate)
    for name, n in counts.items():
        print(f'  {name}: {n} 行')
    print('迁移完成，开始对账校验...')
    ok = verify(src_engine, dst_engine)
    print('校验结果:', '全部一致 ✓' if ok else '存在不一致 ✗')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
