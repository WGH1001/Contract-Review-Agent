# -*- coding: utf-8 -*-
"""backend.main · FastAPI 应用入口（T21 装配，T22/T23 增量挂载其余路由，T33 单端口静态托管，T49 知识库管理，T50 平台适配，T53 生产加固，T54 演示/生产双模开关，T60 用户级模型配置）。

职责（HANDOVER_V2.md 第三节）：CORS、全局异常处理、路由挂载、启动建库、前端 SPA 静态托管；
T53 增量：版本单一源、/api/health/ready 深度探针、X-Request-ID 与安全响应头中间件、
ENABLE_API_DOCS 文档开关、manifest 版本与文档状态联动；
T54 增量：GET /api/config/ui 公开运行期 UI 配置端点（SHOW_DEMO_LOGIN / SHOW_ROADMAP 双模开关 + 演示账号下发）；
T60 增量：挂载 /api/model-config 用户级模型配置路由。
工厂模式：create_app(session_factory=None, worker=None, auto_init_db=True)
便于 TestClient 注入 tmp 隔离库；模块级 app = create_app() 供 uvicorn 生产。
"""
import os
import re
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.database import get_session_factory, init_db
from backend.routers.dashboard import create_dashboard_router
from backend.routers.tasks import create_tasks_router
from backend.version import APP_VERSION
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

# T54 演示快捷填入账号（仅当 SHOW_DEMO_LOGIN 开启时由 GET /api/config/ui 动态下发，消除前端 JS bundle 明文密码）
_DEMO_ACCOUNTS_UI = (
    {
        'key': 'specialist',
        'icon': '🧑‍💼',
        'title': '法务专员',
        'username': 'specialist',
        'password': '123456',
        'desc': '提交审查 · Redline批注导出 · 标记误报',
    },
    {
        'key': 'admin',
        'icon': '🛡️',
        'title': '系统管理员',
        'username': 'admin',
        'password': 'admin123',
        'desc': '全部权限 + 部门红线配置 + 审计日志',
    },
)


def _env_flag_enabled(env_name: str, default: bool = True) -> bool:
    """T54 解析运行期布尔开关环境变量：缺省或空白返回 default(True)；0/false/no/off 返回 False。"""
    raw = os.environ.get(env_name, '').strip().lower()
    if not raw:
        return default
    return raw not in ('0', 'false', 'no', 'off')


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

    # T53 文档开关：显式 ENABLE_API_DOCS 优先（=1 强制开 / =0 强制关）；
    # 未设置时以 DEBUG 兜底（DEBUG=0 生产态 → 关闭 /docs /redoc /openapi.json）。
    _ead = os.environ.get('ENABLE_API_DOCS', '').strip().lower()
    _dbg = os.environ.get('DEBUG', '').strip().lower()
    if _ead:
        _enable_docs = _ead not in ('0', 'false', 'no')
    else:
        _enable_docs = _dbg not in ('0', 'false', 'no')

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if auto_init_db:
            init_db()   # 生产路径：启动即建表 + 幂等种子（开箱即有大盘数据）
        yield
        worker.shutdown(wait=False)   # 停机不再接新任务，在途任务不强杀

    app = FastAPI(
        title='合同风险审查 Agent · V2.0 企业级后端',
        version=APP_VERSION,
        lifespan=lifespan,
        **({} if _enable_docs else {
            'docs_url': None, 'redoc_url': None, 'openapi_url': None,
        }),
    )
    app.state.session_factory = session_factory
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
    # T57 挂载：双版本合同比对审查与谈判轮次防暗改引擎
    from backend.routers.diff import create_diff_router
    app.include_router(create_diff_router(session_factory))
    # T60 挂载：用户级模型页面配置（加密落库 + 连通测试 + 回退默认）
    from backend.routers.model_config import create_model_config_router
    app.include_router(create_model_config_router(session_factory))
    # T78 挂载：风险批注清单一键分享与免登录受控只读分享端点
    from backend.routers.shares import create_shares_router
    app.include_router(create_shares_router(session_factory))
    # T80 挂载：合同主任务多版本迭代、业务归属与最终生效版标记
    from backend.routers.projects import create_projects_router
    app.include_router(create_projects_router(session_factory, worker))

    # 审计 middleware：对全部写操作（POST/PUT/DELETE /api/*）自动留痕——
    # 身份从 Authorization Bearer token 解析（无 token 记 anonymous），
    # 失败静默（审计绝不阻断主流程）。login/sso 端点自身已写 'login'/'sso_login' 日志，
    # 此处记录的是请求级操作轨迹（如 POST /api/tasks）。
    from fastapi import Request

    @app.middleware('http')
    async def audit_write_operations(request: Request, call_next):
        response = await call_next(request)
        try:
            if request.method in ('POST', 'PUT', 'PATCH', 'DELETE') and \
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

    # T53 请求追踪与安全响应头 middleware：
    # - X-Request-ID：外部传入须 ^[A-Za-z0-9_-]{8,64}$，不合法/缺失则生成 UUID——
    #   防响应头注入；普通接口与 SSE 流式响应统一覆盖（排查问题按 ID 串联全链路）；
    # - 现代安全头：nosniff / Referrer-Policy / Permissions-Policy；
    #   Content-Security-Policy: frame-ancestors 由 FRAME_ANCESTORS 环境变量驱动
    #   （适配公司平台 iframe 内嵌；未配置时不注入 CSP，避免影响同源页面）。
    _REQID_RE = re.compile(r'^[A-Za-z0-9_-]{8,64}$')

    @app.middleware('http')
    async def request_id_and_security_headers(request: Request, call_next):
        rid = request.headers.get('x-request-id', '')
        if not _REQID_RE.fullmatch(rid or ''):
            rid = uuid.uuid4().hex
        response = await call_next(request)
        response.headers['X-Request-ID'] = rid
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
        frame_ancestors = os.environ.get('FRAME_ANCESTORS', '').strip()
        if frame_ancestors:
            response.headers['Content-Security-Policy'] = \
                f'frame-ancestors {frame_ancestors}'
        return response

    @app.get('/api/health')
    def health():
        # T53：既有响应键零改动（只增不改红线）；version 引用单一常量。
        return {'status': 'ok', 'service': 'contract-review-agent',
                'version': APP_VERSION}

    @app.get('/api/health/ready')
    def health_ready():
        """T53 深度就绪探针（Readiness）：只检查系统自身核心依赖，绝不把外部
        LLM 网关计入（模型抖动时规则审查/导出/知识库仍可用，不应判死整个容器）。

        检查项：DB（SELECT 1 实测连接）/ Redis（未配置时如实报 in_memory）/
        知识库 statutes.json 可读性。任一失败 → 503（detail 仅含组件级状态，
        不泄露异常堆栈与内部路径）。
        """
        import os as _os
        from sqlalchemy import text

        from backend import cache as _cache
        from core.rag import _STATUTES_PATH

        checks = {}
        try:
            _s = session_factory()
            _s.execute(text('SELECT 1'))
            _s.close()
            checks['database'] = 'ok'
        except Exception as exc:
            checks['database'] = f'error: {type(exc).__name__}'
        try:
            _r = _cache.get_redis()
            if _r is None:
                checks['redis'] = 'in_memory'
            else:
                checks['redis'] = 'ok' if _r.ping() else 'error'
        except Exception as exc:
            checks['redis'] = f'error: {type(exc).__name__}'
        try:
            _p = Path(_STATUTES_PATH)
            checks['knowledge'] = ('ok' if _p.is_file() and _os.access(_p, _os.R_OK)
                                   else 'missing')
        except Exception as exc:
            checks['knowledge'] = f'error: {type(exc).__name__}'

        if not all(v in ('ok', 'in_memory') for v in checks.values()):
            raise HTTPException(
                status_code=503,
                detail={'status': 'not_ready', 'checks': checks},
            )
        return {'status': 'ready', 'checks': checks, 'version': APP_VERSION}

    @app.get('/api/agent/manifest')
    def agent_manifest():
        """T50 公司智能体平台接入能力名片与健康探针（硬约束 4：严禁泄露内部路径、账号或密钥）。

        T53：version 引用单一常量；docs 端点与 ENABLE_API_DOCS 开关联动（关闭时置 None）。
        """
        return {
            'name': '合同风险审查 Agent',
            'service': 'contract-review-agent',
            'version': APP_VERSION,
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
                'ready': '/api/health/ready',
                'manifest': '/api/agent/manifest',
                'sso': '/api/auth/sso',
                'docs': '/docs' if _enable_docs else None,
            },
        }

    @app.get('/api/config/ui')
    def get_ui_config():
        """T54 公开运行期 UI 双模开关配置端点（无需登录，供前端登录门与侧栏初始化拉取）：

        - show_demo_login：由环境变量 SHOW_DEMO_LOGIN 控制（缺省 True）；
        - show_roadmap：由环境变量 SHOW_ROADMAP 控制（缺省 True）；
        - demo_accounts：仅当 show_demo_login=True 时下发演示账号卡片数据，False 时返回 []。
        """
        show_demo_login = _env_flag_enabled('SHOW_DEMO_LOGIN', default=True)
        show_roadmap = _env_flag_enabled('SHOW_ROADMAP', default=True)
        return {
            'show_demo_login': show_demo_login,
            'show_roadmap': show_roadmap,
            'demo_accounts': [dict(item) for item in _DEMO_ACCOUNTS_UI] if show_demo_login else [],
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