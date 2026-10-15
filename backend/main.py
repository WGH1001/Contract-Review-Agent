# -*- coding: utf-8 -*-
"""backend.main · FastAPI 应用入口（T21 装配，T22/T23 增量挂载其余路由）。

职责（HANDOVER_V2.md 第三节）：CORS、全局异常处理、路由挂载、启动建库。
工厂模式：create_app(session_factory=None, worker=None, auto_init_db=True)
便于 TestClient 注入 tmp 隔离库；模块级 app = create_app() 供 uvicorn 生产。
"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.database import get_session_factory, init_db
from backend.routers.dashboard import create_dashboard_router
from backend.routers.tasks import create_tasks_router
from backend.worker import TaskWorker, get_worker

# 前端开发服务器跨域白名单（W7 Vite 默认端口；生产同源由 Nginx 反代不依赖此）
_CORS_ORIGINS = [
    'http://localhost:5173', 'http://127.0.0.1:5173',
    'http://localhost:3000', 'http://127.0.0.1:3000',
]


def create_app(session_factory=None, worker: TaskWorker = None,
               auto_init_db: bool = True) -> FastAPI:
    """构建 FastAPI 应用（依赖注入工厂）。

    参数:
        session_factory: T19 SessionLocal 工厂；None 用默认（生产）。
        worker:          TaskWorker 实例；None 用 get_worker() 单例。
        auto_init_db:    True 时在 lifespan 启动阶段 init_db()（建表+种子）；
                         测试注入 tmp 库时传 False（由测试自管建库）。
    """
    session_factory = session_factory or get_session_factory()
    worker = worker or get_worker()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_init_db:
            init_db()   # 生产路径：启动即建表 + 幂等种子（开箱即有大盘数据）
        yield
        worker.shutdown(wait=False)   # 停机不再接新任务，在途任务不强杀

    app = FastAPI(
        title='合同风险审查 Agent · V2.0 企业级后端',
        version='2.0.0',
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=_CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=['*'],
        allow_headers=['*'],
    )

    app.include_router(create_tasks_router(session_factory, worker))
    app.include_router(create_dashboard_router(session_factory))
    # T22 挂载：reports / qa / rules
    from backend.routers.qa import create_qa_router
    from backend.routers.reports import create_reports_router
    from backend.routers.rules import create_rules_router
    app.include_router(create_reports_router(session_factory))
    app.include_router(create_qa_router(session_factory))
    app.include_router(create_rules_router(session_factory))
    # T23 挂载：auth / audit

    @app.get('/api/health')
    def health():
        return {'status': 'ok', 'service': 'contract-review-agent', 'version': '2.0.0'}

    return app


# 生产入口：uvicorn backend.main:app --port 8000
app = create_app()
