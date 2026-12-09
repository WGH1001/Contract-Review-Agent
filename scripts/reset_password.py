# -*- coding: utf-8 -*-
"""T42 · 生产运维密码重置与批量置密工具（scripts/reset_password.py）。

用法示例：
    1. 为指定账号重置/设置 bcrypt 密码哈希：
       .venv\\Scripts\\python scripts/reset_password.py --username specialist --password MyNewPass123
    2. 按预置密码批量为所有未置密账号初始化 bcrypt 哈希：
       .venv\\Scripts\\python scripts/reset_password.py --init-demo
    3. 清空指定账号的 password_hash（回退至演示免密模式）：
       .venv\\Scripts\\python scripts/reset_password.py --username specialist --clear

运维铁律提醒：
    若 Docker 容器正在运行且挂载同一 data/enterprise.db，请优先通过在线接口
    POST /api/auth/password 修改密码，或在 docker compose stop 停机窗口内运行本脚本。
"""
import argparse
from pathlib import Path
import sys
from typing import Optional

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from backend import auth as auth_mod  # noqa: E402
from backend.database import get_session_factory, init_db  # noqa: E402
from backend.models import User  # noqa: E402
from backend.routers.auth import DEMO_PASSWORDS  # noqa: E402


def reset_user_password(
    username: str,
    new_password: Optional[str],
    session_factory=None,
    database_url: Optional[str] = None,
    clear: bool = False,
) -> bool:
    """重置或清空指定用户的 bcrypt 密码哈希（支持单测注入 session_factory）。"""
    clean_user = (username or '').strip()
    if not clean_user:
        raise ValueError("username 不能为空")

    if not clear:
        if not isinstance(new_password, str) or len(new_password.strip()) < 6:
            raise ValueError("new_password 长度不能少于 6 位")
        target_hash = auth_mod.hash_password(new_password.strip())
    else:
        target_hash = None

    if session_factory is None:
        engine = init_db(database_url=database_url, seed=False)
        session_factory = get_session_factory(engine)

    session = session_factory()
    try:
        user = session.query(User).filter_by(username=clean_user).first()
        if user is None:
            raise ValueError(f"用户不存在: {clean_user}")
        user.password_hash = target_hash
        user.token_version = int(getattr(user, 'token_version', 1) or 1) + 1
        u_role = user.role
        u_tenant_id = user.tenant_id
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()

    auth_mod.record_audit(
        session_factory,
        user_name='system_cli',
        role=u_role,
        tenant_id=u_tenant_id,
        action='clear_password' if clear else 'reset_password',
        target=f'user:{clean_user}',
    )
    return True


def batch_init_demo_passwords(
    session_factory=None,
    database_url: Optional[str] = None,
) -> int:
    """将所有 password_hash 为空的预置账号按 DEMO_PASSWORDS 批量写入 bcrypt 哈希。"""
    if session_factory is None:
        engine = init_db(database_url=database_url, seed=True)
        session_factory = get_session_factory(engine)

    updated = 0
    for uname, plain_pwd in DEMO_PASSWORDS.items():
        session = session_factory()
        try:
            user = session.query(User).filter_by(username=uname).first()
            if user is not None and not user.password_hash:
                user.password_hash = auth_mod.hash_password(plain_pwd)
                session.commit()
                updated += 1
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
    return updated


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Contract-Review-Agent 运维改密工具 (T42)")
    parser.add_argument("-u", "--username", help="目标用户名（如 specialist 或 admin）")
    parser.add_argument("-p", "--password", help="新明文密码（不少于 6 位）")
    parser.add_argument("--clear", action="store_true", help="清空该用户的 password_hash（恢复演示免密兼容）")
    parser.add_argument("--init-demo", action="store_true", help="将未置密的演示账号按默认密码批量写入 bcrypt 哈希")
    parser.add_argument("--db-url", default=None, help="可选数据库连接串（默认读取 DATABASE_URL 或本地 enterprise.db）")
    args = parser.parse_args(argv)

    try:
        if args.init_demo:
            count = batch_init_demo_passwords(database_url=args.db_url)
            print(f"[OK] 已为 {count} 个账号批量初始化 bcrypt 密码哈希。")
            return 0

        if not args.username:
            parser.error("请指定 --username <用户名> 或使用 --init-demo")

        if args.clear:
            reset_user_password(args.username, None, database_url=args.db_url, clear=True)
            print(f"[OK] 用户 {args.username} 的 password_hash 已清空（已恢复演示兼容模式）。")
            return 0

        if not args.password:
            parser.error("重置密码时请提供 --password <新密码>（不少于 6 位）")

        reset_user_password(args.username, args.password, database_url=args.db_url)
        print(f"[OK] 用户 {args.username} 的 bcrypt 密码哈希已更新成功。")
        return 0
    except Exception as exc:
        print(f"[ERROR] 密码操作失败：{exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())