# -*- coding: utf-8 -*-
"""backend.main · FastAPI 应用入口（T21 装配，T22/T23 增量挂载其余路由，T33 单端口静态托管，T49 知识库管理，T50 平台适配）。

职责（HANDOVER_V2.md 第三节）：CORS、全局异常处理、路由挂载、启动建库、前端 SPA 静态托管。
工厂模式：create_app(session_factory=None, worker=None, auto_init_db=True)
便于 TestClient 注入 tmp 隔离库；模块级 app = create_app() 供 uvicorn 生产。
"""
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.database import get_session_factory, init_db
from backend.routers.dashboard import create_dashboard_router
from backend.routers.tasks import create_tasks_router
from backend.worker import TaskWorker, get_worker

# 前端构建产物目录（基于 __file__ 推导，禁止依赖 cwd；支持测试 monkeypatch）
DIST_DIR = Path(__file__).resolve().parent.parent / 'frontend' / 'dist'

# 前端开发服务器跨域白名单（W7 Vite 默认端口；生产同源由单端口或 Nginx 反代不依赖此）
_CORS_ORIGINS = [
    'http://localhost:5173', 'http://127.0.0.1:5173',
    'http://localhost:3000', 'http://127.0.0.1:3000',
]

# 禁止被 SPA 兜底吞掉的后端保留路径前缀/名称
_RESERVED_PREFIXES = ('api/', 'docs/', 'redoc/')
_RESERVED_EXACT = {'api', 'docs', 'redoc', 'openapi.json'}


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
    # T44 挂载：问答历史会话（多轮持久化 + 历史侧栏数据源）
    from backend.routers.qa_sessions import create_qa_sessions_router
    app.include_router(create_qa_sessions_router(session_factory))
    # T23 挂载：auth / audit
    from backend import auth as auth_mod
    from backend.routers.audit import create_audit_router
    from backend.routers.auth import create_auth_router
    app.include_router(create_auth_router(session_factory))
    app.include_router(create_audit_router(session_factory))
    # T49 挂载：法规与标准模板知识库热管理（管理员守卫 + BM25 实时热刷新）
    from backend.routers.knowledge import create_knowledge_router
    app.include_router(create_knowledge_router(session_factory))

    # 审计 middleware：对全部写操作（POST/PUT/DELETE /api/*）自动留痕——
    # 身份从 Authorization Bearer token 解析（无 token 记 anonymous），
    # 失败静默（审计绝不阻断主流程）。login/sso 端点自身已写 'login'/'sso_login' 日志，
    # 此处记录的是请求级操作轨迹（如 POST /api/tasks）。
    from fastapi import Request

    @app.middleware('http')
    async def audit_write_operations(request: Request, call_next):
        response = await call_next(request)
        try:
            if request.method in ('POST', 'PUT', 'DELETE') and \
                    request.url.path.startswith('/api/') and \
                    not request.url.path.startswith(('/api/auth/login', '/api/auth/sso')):
                payload = auth_mod.verify_token(
                    (request.headers.get('authorization') or '')[7:].strip()
                    if (request.headers.get('authorization') or '').lower().startswith('bearer ')
                    else ''
                )
                auth_mod.record_audit(
                    session_factory,
                    user_name=(payload or {}).get('sub', 'anonymous'),
                    role=(payload or {}).get('role', 'anonymous'),
                    tenant_id=(payload or {}).get('tenant_id'),
                    action=f"{request.method} {request.url.path}",
                    target=request.url.path,
                    detail=f"HTTP {response.status_code}",
                )
        except Exception:
            pass
        return response

    @app.get('/api/health')
    def health():
        return {'status': 'ok', 'service': 'contract-review-agent', 'version': '2.0.0'}

    @app.get('/api/agent/manifest')
    def agent_manifest():
        """T50 公司智能体平台接入能力名片与健康探针（硬约束 4：严禁泄露内部路径、账号或密钥）。"""
        return {
            'name': '合同风险审查 Agent',
            'service': 'contract-review-agent',
            'version': '2.0.17',
            'status': 'ok',
            'description': '企业级 AI 合同风险审查与受控 ReAct 法务问答智能体',
            'capabilities': [
                'contract_review',
                'legal_qa',
                'redline_export',
                'custom_rules',
                'knowledge_hot_reload',
            ],
            'integration_modes': ['sso', 'embed', 'standalone'],
            'endpoints': {
                'health': '/api/health',
                'manifest': '/api/agent/manifest',
                'sso': '/api/auth/sso',
                'docs': '/docs',
            },
        }

    # T33 单端口静态托管：仅当 DIST_DIR/index.html 存在时启用（必须在所有 /api 路由之后注册）
    dist_dir = Path(DIST_DIR)
    index_file = dist_dir / 'index.html'
    if dist_dir.is_dir() and index_file.is_file():
        assets_dir = dist_dir / 'assets'
        if assets_dir.is_dir():
            app.mount(
                '/assets',
                StaticFiles(directory=str(assets_dir)),
                name='frontend_assets',
            )

        @app.get('/', include_in_schema=False)
        def serve_spa_root():
            return FileResponse(str(index_file))

        @app.get('/{full_path:path}', include_in_schema=False)
        def serve_spa_fallback(full_path: str):
            normalized = (full_path or '').lstrip('/')
            # 双保险：绝不吞掉 /api 或 OpenAPI 文档路径
            if normalized in _RESERVED_EXACT or normalized.startswith(_RESERVED_PREFIXES):
                raise HTTPException(status_code=404, detail='Not Found')

            # 若请求的是 dist 根目录下的真实静态文件（如 favicon.ico），直接返回该文件
            candidate = (dist_dir / normalized).resolve()
            if candidate.is_relative_to(dist_dir.resolve()) and candidate.is_file():
                return FileResponse(str(candidate))

            # Vue Router History 模式深链兜底：返回 index.html
            return FileResponse(str(index_file))

    return app


# 生产入口：uvicorn backend.main:app --port 8000
app = create_app()