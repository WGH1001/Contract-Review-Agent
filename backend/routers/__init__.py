# -*- coding: utf-8 -*-
"""backend.routers · FastAPI 业务路由包（T21~T23 增量挂载）。

模块（HANDOVER_V2.md 第三节）：
    tasks.py      POST /api/tasks（单份/批量上传）、GET /api/tasks（列表）、
                  GET /api/tasks/{id}（详情）、GET /api/tasks/{id}/stream（SSE）、
                  POST .../findings/{fid}/feedback（误报/确认联动多租户记忆）【T21】
    dashboard.py  GET /api/dashboard/stats（大盘统计与提效计算）【T21】
    reports.py    报告/Redline/CSV 导出【T22】
    qa.py         ReAct 法务问答【T22】
    rules.py      部门级阈值与规则开关【T22】
    auth.py / audit.py  鉴权与审计【T23】

装配约定：每个路由模块暴露 create_xxx_router(...) 工厂（依赖注入
session_factory / worker），便于 TestClient 测试注入 tmp 隔离库；
backend/main.py 的 create_app 负责生产装配。
"""
