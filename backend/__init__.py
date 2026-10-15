# -*- coding: utf-8 -*-
"""backend · V2.0 企业级 FastAPI 后端包（W6 起）。

分层（HANDOVER_V2.md 第二节 ④ 层）：
    database.py   SQLAlchemy Engine / SessionLocal / 初始化与种子数据（T19）
    models.py     6 张核心 ORM 表定义（T19，表结构 = §4.7 接口契约）
    schemas.py    Pydantic v2 请求/响应契约（T21 起）
    auth.py       JWT 角色鉴权与审计（T23）
    worker.py     异步任务队列 + SSE 状态广播（T20）
    routers/      业务路由（T21~T23）

双驱动自适应（本地零门槛 / 生产高可用）：
    数据库：默认 sqlite:///data/enterprise.db（WAL 并发模式），
    生产经环境变量 DATABASE_URL 一键切换 PostgreSQL 16。
"""
