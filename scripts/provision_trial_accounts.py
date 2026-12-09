# -*- coding: utf-8 -*-
"""T79 · Provision business department and 2 trial accounts idempotently (pure ASCII).

Usage:
    .venv\\Scripts\\python scripts/provision_trial_accounts.py
    .venv\\Scripts\\python scripts/provision_trial_accounts.py --dept-name "\\u5546\\u52a1\\u90e8" --users biz_trial_1 biz_trial_2
"""
import argparse
from datetime import datetime
import secrets
import string
import sys
from pathlib import Path
from typing import Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend import auth as auth_mod  # noqa: E402
from backend.database import _load_rules_yaml_bundle, get_session_factory, init_db  # noqa: E402
from backend.models import RuleConfig, Tenant, User  # noqa: E402

DEFAULT_BIZ_DEPT_NAME = "\u5546\u52a1\u90e8"


def _generate_strong_password(length: int = 12) -> str:
    alphabet = string.ascii_letters + string.digits
    return ''.join(secrets.choice(alphabet) for _ in range(max(8, length)))


def provision_trial_accounts(
    dept_name: str = DEFAULT_BIZ_DEPT_NAME,
    dept_code: str = 'dept_business',
    usernames: Optional[list[str]] = None,
    role: str = 'specialist',
    session_factory=None,
    database_url: Optional[str] = None,
) -> dict:
    """Idempotently ensure target department + RuleConfig exist and create missing trial users."""
    clean_dept = (dept_name or '').strip()
    if not clean_dept:
        raise ValueError("dept_name cannot be empty")
    if role not in ('specialist', 'dept_admin', 'admin'):
        raise ValueError(f"invalid role: {role}")

    target_users = [u.strip() for u in (usernames or ['biz_trial_1', 'biz_trial_2']) if u and u.strip()]
    if not target_users:
        raise ValueError("usernames cannot be empty")

    if session_factory is None:
        engine = init_db(database_url=database_url, seed=True)
        session_factory = get_session_factory(engine)

    created_pairs: list[tuple[str, str]] = []
    existing_names: list[str] = []

    session = session_factory()
    try:
        tenant = (
            session.query(Tenant)
            .filter((Tenant.name == clean_dept) | (Tenant.code == dept_code))
            .first()
        )
        if tenant is None:
            eff_code = dept_code
            idx = 1
            while session.query(Tenant).filter_by(code=eff_code).first() is not None:
                idx += 1
                eff_code = f"{dept_code}_{idx}"
            tenant = Tenant(
                code=eff_code,
                name=clean_dept,
                is_active=True,
                created_at=datetime.now(),
                updated_at=datetime.now(),
            )
            session.add(tenant)
            session.flush()

        rc = session.query(RuleConfig).filter_by(tenant_id=tenant.id).first()
        if rc is None:
            meta_vals, _ = _load_rules_yaml_bundle()
            session.add(RuleConfig(
                tenant_id=tenant.id,
                penalty_max_pct=float(meta_vals['penalty_max_pct']),
                deposit_max_pct=float(meta_vals['deposit_max_pct']),
                payment_max_days=int(meta_vals['payment_max_days']),
                overdue_max_wanfen=float(meta_vals['overdue_max_wanfen']),
                our_side=str(meta_vals['our_side']),
                our_company='',
                our_city=str(meta_vals['our_city']),
                disabled_rule_ids=[],
                custom_rules=[],
            ))

        now = datetime.now()
        for idx, uname in enumerate(target_users, start=1):
            u = session.query(User).filter_by(username=uname).first()
            if u is not None:
                existing_names.append(uname)
                continue
            raw_pw = _generate_strong_password(12)
            display = f"Trial User {idx}" if uname.startswith('biz_trial_') else uname
            session.add(User(
                username=uname,
                display_name=display,
                role=role,
                tenant_id=tenant.id,
                password_hash=auth_mod.hash_password(raw_pw),
                is_active=True,
                token_version=1,
                created_at=now,
                updated_at=now,
            ))
            created_pairs.append((uname, raw_pw))

        tenant_id = tenant.id
        tenant_code = tenant.code
        tenant_name = tenant.name
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    if created_pairs:
        auth_mod.record_audit(
            session_factory,
            user_name='system_cli',
            role='admin',
            tenant_id=tenant_id,
            action='provision_trial_accounts',
            target=f"tenant:{tenant_id}",
            detail=f"created={[u for u, _ in created_pairs]}",
        )

    return {
        'tenant_id': tenant_id,
        'tenant_code': tenant_code,
        'tenant_name': tenant_name,
        'created': created_pairs,
        'existing': existing_names,
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Provision business department and trial accounts (T79)")
    parser.add_argument("--dept-name", default=DEFAULT_BIZ_DEPT_NAME, help="Target department name")
    parser.add_argument("--dept-code", default="dept_business", help="Department code if creating new")
    parser.add_argument("--users", nargs="+", default=["biz_trial_1", "biz_trial_2"], help="Usernames to create")
    parser.add_argument("--role", default="specialist", choices=("specialist", "dept_admin", "admin"))
    parser.add_argument("--db-url", default=None, help="Optional database URL")
    args = parser.parse_args(argv)

    try:
        res = provision_trial_accounts(
            dept_name=args.dept_name,
            dept_code=args.dept_code,
            usernames=args.users,
            role=args.role,
            database_url=args.db_url,
        )
        print(f"[OK] Department ready: id={res['tenant_id']} code={res['tenant_code']}")
        for uname, pwd in res['created']:
            print(f"[CREATED] username={uname} initial_password={pwd} role={args.role}")
        for uname in res['existing']:
            print(f"[SKIP] username={uname} already exists")
        return 0
    except Exception as exc:
        print(f"[ERROR] Provision failed: {exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
