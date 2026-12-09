# -*- coding: utf-8 -*-
"""T21 · 核心业务路由：审查任务全生命周期 + SSE 实时进度流 + 误报反馈联动。

端点清单（HANDOVER_V2.md W6 Day 8；SSE 帧协议 = §4.6）：
    POST   /api/tasks                                单份/批量上传并入队
    GET    /api/tasks                                分页列表（租户/状态/关键字过滤）
    GET    /api/tasks/{task_id}                      详情（台账 + 全部发现明细）
    GET    /api/tasks/{task_id}/stream               SSE 实时进度流（text/event-stream）
    POST   /api/tasks/{task_id}/findings/{finding_id}/feedback
                                                     误报/确认/重置，联动多租户记忆库

装配模式：create_tasks_router(session_factory, worker) 工厂（依赖注入，
TestClient 测试可注入 tmp 隔离库与独立 worker；生产由 main.create_app 装配）。
"""
from datetime import datetime
import json
import os
from pathlib import Path
import queue
import tempfile
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy import func, or_

from backend import worker as worker_mod
from backend.auth import get_optional_user
from backend.database import get_session_factory
from backend.models import (
    ContractProject,
    QaSession,
    ReportShare,
    ReviewFinding,
    ReviewTask,
    RuleConfig,
    Tenant,
    User,
)
from backend.pathing import resolve_task_file_path
from backend.schemas import (
    BUSINESS_SCENES,
    FINDING_STATUSES,
    STANCE_CHOICES,
    TASK_MODES,
    TASK_STATUSES,
    FindingOut,
    ResolveStanceResponse,
    TaskDetailResponse,
    TaskListResponse,
    TaskOut,
    TaskProgressMessage,
)
from backend import cache as cache_mod
from backend.utils.user_llm import resolve_user_llm_client
from backend.worker import TaskWorker
from core.domain_classifier import classify_finding_domain
from core.feedback import add_feedback as fb_add_feedback, remove_feedback as fb_remove_feedback
from core.parser import parse_document
from core.stance_resolver import VALID_ROLES, resolve_stance

# 上传文件保存目录（项目根推导，禁 cwd；.gitignore 已忽略）
_UPLOAD_DIR = Path(__file__).resolve().parent.parent.parent / 'data' / 'uploads'

_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}
_VALID_FEEDBACK_ACTIONS = ('false_positive', 'confirmed', 'reset')


def _save_upload_file(upload: UploadFile, upload_dir: Path) -> tuple[str, Path]:
    """将上传文件保存到 data/uploads/，保留原扩展名，重名自动追加序号后缀防覆盖。"""
    upload_dir.mkdir(parents=True, exist_ok=True)
    raw_name = Path(upload.filename or 'contract.docx').name
    stem = Path(raw_name).stem or 'contract'
    suffix = Path(raw_name).suffix

    candidate = upload_dir / f"{stem}{suffix}"
    seq = 1
    while candidate.exists():
        candidate = upload_dir / f"{stem}_{seq}{suffix}"
        seq += 1

    content = upload.file.read()
    candidate.write_bytes(content)
    return raw_name, candidate


def _normalize_role_token(raw: Optional[str]) -> str:
    """将立场描述或租户配置（如'我方为采购方（甲方）'）归一化为标准角色词（甲方/乙方/居间）。"""
    s = (raw or '').strip()
    if not s:
        return ''
    if s in VALID_ROLES:
        return s
    if '居间' in s:
        return '居间'
    if '甲方' in s or '采购方' in s or '买方' in s or '委托方' in s or '需方' in s:
        return '甲方'
    if '乙方' in s or '服务方' in s or '卖方' in s or '平台方' in s or '供方' in s or '受托方' in s:
        return '乙方'
    return ''


def _build_meta_overrides(rule_cfg: Optional[RuleConfig]) -> Optional[dict]:
    """从部门级 RuleConfig 提取注入审查内核的阈值、城市与立场覆盖字典。"""
    if rule_cfg is None:
        return None
    overrides: dict = {
        'penalty_max_pct': float(rule_cfg.penalty_max_pct),
        'deposit_max_pct': float(rule_cfg.deposit_max_pct),
        'payment_max_days': int(rule_cfg.payment_max_days),
        'overdue_max_wanfen': float(rule_cfg.overdue_max_wanfen),
    }
    if rule_cfg.our_side and str(rule_cfg.our_side).strip():
        raw_side = str(rule_cfg.our_side).strip()
        overrides['our_side'] = _normalize_role_token(raw_side) or raw_side
    if getattr(rule_cfg, 'our_company', None) and str(rule_cfg.our_company).strip():
        overrides['our_company'] = str(rule_cfg.our_company).strip()
    if rule_cfg.our_city and str(rule_cfg.our_city).strip():
        overrides['our_city'] = str(rule_cfg.our_city).strip()
    return overrides


def _assert_tenant_access(target_tenant_id: int, user_payload: Optional[dict], detail: str) -> None:
    """T79/T80 租户归属校验：无 Token 兼容老测试（REQUIRE_AUTH=1 已在 get_optional_user 拦 401）；
    携带有效 Token 时 admin 放行全部，非 admin 仅限本部门（跨部门 403）。"""
    if user_payload is None:
        return
    if str(user_payload.get('role') or '') == 'admin':
        return
    user_tid = user_payload.get('tenant_id')
    if user_tid is None or int(user_tid) != int(target_tenant_id):
        raise HTTPException(status_code=403, detail=detail)


def _resolve_creator_id(session, user_payload: Optional[dict]) -> Optional[int]:
    """从 Bearer Token 安全解析 users.id；虚拟测试 Token 查无此人时返回 None 防外键报错。"""
    if user_payload is None:
        return None
    uid = user_payload.get('uid')
    if uid is not None:
        try:
            uid_int = int(uid)
            if session.query(User.id).filter_by(id=uid_int).first() is not None:
                return uid_int
        except (TypeError, ValueError):
            pass
    sub = str(user_payload.get('sub') or '').strip()
    if sub:
        row = session.query(User.id).filter_by(username=sub).first()
        if row is not None:
            return int(row[0])
    return None


def _cleanup_unreferenced_upload_files(
    session,
    candidate_paths: list[str],
    upload_dir: Optional[Path] = None,
) -> list[str]:
    """T80 共享引用安全清理：删库提交后校验剩余 ReviewTask 已无任何记录引用同一规范化路径，
    且文件位于 data/uploads/ 内，才连带清理原合同文件及 .ocr.txt / .ocr.json 伴生缓存。"""
    upload_root = (upload_dir if upload_dir is not None else _UPLOAD_DIR).resolve()
    targets: list[Path] = []
    seen_targets: set[Path] = set()
    for raw_fp in candidate_paths:
        if not raw_fp or not str(raw_fp).strip():
            continue
        try:
            resolved = resolve_task_file_path(str(raw_fp)).resolve()
        except OSError:
            continue
        if resolved in seen_targets:
            continue
        if resolved.is_file() and upload_root in resolved.parents:
            seen_targets.add(resolved)
            targets.append(resolved)

    if not targets:
        return []

    still_referenced: set[Path] = set()
    for (rem_fp,) in session.query(ReviewTask.file_path).all():
        if not rem_fp or not str(rem_fp).strip():
            continue
        try:
            still_referenced.add(resolve_task_file_path(str(rem_fp)).resolve())
        except OSError:
            continue

    removed_files: list[str] = []
    for src in targets:
        if src in still_referenced:
            continue
        try:
            if src.is_file():
                src.unlink()
                removed_files.append(src.name)
            for cache_suffix in ('.ocr.txt', '.ocr.json'):
                cache_path = src.with_name(src.name + cache_suffix)
                if cache_path.is_file():
                    cache_path.unlink()
                    removed_files.append(cache_path.name)
        except OSError:
            pass
    return removed_files


def _task_to_out(task: ReviewTask, project: Optional[ContractProject] = None) -> TaskOut:
    """ORM 行 → TaskOut（created_at 转 ISO 字符串；对无 project_id 历史记录完全空安全）。"""
    created_iso = (
        task.created_at.isoformat()
        if getattr(task, 'created_at', None) is not None
        else None
    )
    proj = project
    ver_no = int(getattr(task, 'version_no', None) or 1)
    ver_label = (getattr(task, 'version_label', None) or '').strip() or f"V{ver_no}"
    is_final = bool(
        proj is not None
        and proj.final_task_id is not None
        and task.id is not None
        and int(proj.final_task_id) == int(task.id)
    )
    return TaskOut(
        id=task.id,
        title=task.title,
        file_name=task.file_name,
        file_path=task.file_path,
        contract_type=task.contract_type,
        our_side=getattr(task, 'our_side', None),
        business_scene=getattr(task, 'business_scene', None) or 'general',
        stance_input=getattr(task, 'stance_input', None),
        stance_parsed=getattr(task, 'stance_parsed', None),
        mode=task.mode or 'rules',
        status=task.status or 'pending',
        current_step=task.current_step,
        pages=task.pages,
        chars=task.chars,
        high_count=int(task.high_count or 0),
        medium_count=int(task.medium_count or 0),
        low_count=int(task.low_count or 0),
        cost=float(task.cost or 0.0),
        elapsed_sec=task.elapsed_sec,
        error_msg=task.error_msg,
        tenant_id=task.tenant_id,
        creator_id=task.creator_id,
        created_at=created_iso,
        project_id=getattr(task, 'project_id', None),
        version_no=ver_no,
        version_label=ver_label,
        version_note=getattr(task, 'version_note', None),
        is_final=is_final,
        customer_name=getattr(proj, 'customer_name', None) if proj is not None else None,
        sales_owner=getattr(proj, 'sales_owner', None) if proj is not None else None,
        signer_name=getattr(proj, 'signer_name', None) if proj is not None else None,
    )


def create_tasks_router(session_factory, worker: TaskWorker) -> APIRouter:
    """构建任务路由（依赖注入版）。session_factory 为 T19 SessionLocal 工厂，
    worker 为 TaskWorker 实例（单例或测试独立实例）。"""
    router = APIRouter(prefix='/api/tasks', tags=['tasks'])

    def _finding_to_out(f: ReviewFinding) -> FindingOut:
        """ORM 行 → FindingOut。"""
        return FindingOut(
            id=f.id,
            task_id=f.task_id,
            rule_id=f.rule_id,
            rule_name=f.rule_name,
            severity=f.severity,
            category=f.category,
            domain=classify_finding_domain(f.rule_id, f.category, f.rule_name, f.message),
            legal_basis=f.legal_basis,
            clause_no=f.clause_no,
            quote=f.quote,
            message=f.message,
            suggestion=f.suggestion,
            pos=int(f.pos if f.pos is not None else -1),
            status=f.status or 'active',
        )

    def _sample_stance_text(raw_text: str) -> str:
        """抽取合同首部+尾部签章块文本，避免超长封面/目录遮蔽主条款与签章主体。"""
        txt = (raw_text or '').strip()
        if len(txt) <= 8000:
            return txt
        return f"{txt[:5500]}\n...\n{txt[-2500:]}"

    @router.post('/resolve-stance', response_model=ResolveStanceResponse)
    def resolve_task_stance(
        file: Optional[UploadFile] = File(None),
        header_text: str = Form(''),
        stance_input: str = Form(''),
        tenant_id: Optional[int] = Form(None),
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """T70-A 两段式我方立场解析：0-Token 公司名/明确角色匹配优先，未命中调 Flash LLM（优先复用个人模型配置），失败静默兜底绝不阻塞发起。"""
        contract_text = (header_text or '').strip()
        tmp_path: Optional[Path] = None
        if not contract_text and file is not None:
            try:
                suffix = Path(file.filename or 'contract.docx').suffix or '.docx'
                raw_bytes = file.file.read()
                if raw_bytes:
                    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tf:
                        tf.write(raw_bytes)
                        tmp_path = Path(tf.name)
                    doc = parse_document(str(tmp_path))
                    contract_text = _sample_stance_text(getattr(doc, 'text', '') or '')
            except Exception:
                contract_text = ''
            finally:
                if tmp_path is not None and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass

        tenant_our_company = ''
        tenant_our_side = ''
        if tenant_id is not None:
            session = session_factory()
            try:
                cfg = session.query(RuleConfig).filter_by(tenant_id=int(tenant_id)).first()
                if cfg is not None:
                    tenant_our_company = (getattr(cfg, 'our_company', None) or '').strip()
                    tenant_our_side = _normalize_role_token(cfg.our_side)
            except Exception:
                pass
            finally:
                session.close()

        user_client = resolve_user_llm_client(session_factory, current_user)
        try:
            res = resolve_stance(
                contract_text=contract_text,
                stance_input=stance_input,
                tenant_our_company=tenant_our_company,
                tenant_our_side=tenant_our_side,
                client=user_client,
            )
            return ResolveStanceResponse(**{
                k: res.get(k) for k in ResolveStanceResponse.model_fields
                if k in res
            })
        except Exception:
            return ResolveStanceResponse(
                resolved=False,
                our_party_role='',
                company_name='',
                role_desc='',
                stance_source='fallback',
                basis_note='立场自动识别暂不可用，请手动选择我方立场',
                parties={},
            )

    @router.post('', response_model=list[TaskOut])
    def create_tasks(files: list[UploadFile] = File(...),
                     mode: str = Form('rules'),
                     tenant_id: int = Form(...),
                     our_side: str = Form(''),
                     business_scene: str = Form('general'),
                     business_role: str = Form(''),
                     stance_input: str = Form(''),
                     stance_parsed: str = Form(''),
                     project_id: Optional[str] = Form(None),
                     project_title: Optional[str] = Form(None),
                     customer_name: Optional[str] = Form(None),
                     sales_owner: Optional[str] = Form(None),
                     signer_name: Optional[str] = Form(None),
                     version_label: Optional[str] = Form(None),
                     version_note: Optional[str] = Form(None),
                     current_user: Optional[dict] = Depends(get_optional_user)):
        """单份/批量上传：把每个文件保存到 data/uploads/（保留扩展名，
        重名加时间戳/序号后缀），逐个建 ReviewTask 行（status='pending'），
        全部 submit_task 入队后返回 TaskOut 列表（顺序与上传一致）。

        creator_id 由 Bearer token 解析出的用户名查 users 表取得（修复：
        V2.0 实测曾因前端错传 tenant_id 导致 FK 约束失败；不信任前端传参，
        token 无法解析或用户不存在时置 None，列可空）。
        """
        if mode not in TASK_MODES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的审查模式 mode={mode!r}，仅支持 {TASK_MODES}",
            )
        clean_side = (our_side or '').strip()
        if clean_side not in STANCE_CHOICES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的我方立场 our_side={our_side!r}，仅支持 {STANCE_CHOICES}",
            )
        clean_scene = (business_scene or 'general').strip() or 'general'
        if clean_scene not in BUSINESS_SCENES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的业务场景 business_scene={business_scene!r}，仅支持 {BUSINESS_SCENES}",
            )
        clean_stance_input = (stance_input or '').strip()[:500] or None
        clean_business_role = (business_role or '').strip()[:64]
        parsed_stance_dict: Optional[dict] = None
        raw_sp = (stance_parsed or '').strip()
        if raw_sp:
            try:
                sp_obj = json.loads(raw_sp)
            except Exception as e:
                raise HTTPException(
                    status_code=422,
                    detail=f"非法的 stance_parsed JSON 格式：{e}",
                ) from e
            if not isinstance(sp_obj, dict):
                raise HTTPException(
                    status_code=422,
                    detail="stance_parsed 必须是 JSON 对象",
                )
            norm_sp_role = _normalize_role_token(sp_obj.get('our_party_role'))
            if norm_sp_role:
                parsed_stance_dict = {
                    'resolved': bool(sp_obj.get('resolved', True)),
                    'our_party_role': norm_sp_role,
                    'company_name': str(sp_obj.get('company_name') or '').strip()[:128],
                    'role_desc': str(sp_obj.get('role_desc') or '').strip()[:64],
                    'stance_source': str(sp_obj.get('stance_source') or 'user_desc_llm').strip()[:64],
                    'basis_note': str(sp_obj.get('basis_note') or '').strip()[:128],
                    'confirmed': bool(sp_obj.get('confirmed', True)),
                }
        if not files:
            raise HTTPException(status_code=422, detail="上传文件列表不能为空")

        # T80：multipart 表单下空串 project_id="" 按 None 处理，防 FastAPI 直接抛 422
        parsed_project_id: Optional[int] = None
        raw_pid = (project_id or '').strip()
        if raw_pid:
            try:
                parsed_project_id = int(raw_pid)
                if parsed_project_id <= 0:
                    raise ValueError()
            except ValueError:
                raise HTTPException(
                    status_code=422,
                    detail=f"非法的合同主任务 ID：project_id={project_id!r}",
                )

        # T79/T80：携带 Token 时校验租户越权（先拦 403 再查库）
        _assert_tenant_access(tenant_id, current_user, '无权向其他业务部门提交审查任务')

        clean_project_title = (project_title or '').strip()[:256] or None
        clean_customer = (customer_name or '').strip()[:128] or None
        clean_sales = (sales_owner or '').strip()[:64] or None
        clean_signer = (signer_name or '').strip()[:128] or None
        clean_ver_label = (version_label or '').strip()[:64] or None
        clean_ver_note = (version_note or '').strip()[:256] or None

        session = session_factory()
        try:
            # creator_id 从 token 身份解析（review_tasks.creator_id 是
            # users.id 外键，绝不能使用前端传入的部门/租户 id）
            resolved_creator_id = _resolve_creator_id(session, current_user)

            tenant = session.query(Tenant).filter_by(id=tenant_id).first()
            if tenant is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"未找到指定的租户/部门（tenant_id={tenant_id}）",
                )
            tenant_code = tenant.code or 'default'

            target_project: Optional[ContractProject] = None
            if parsed_project_id is not None:
                target_project = session.query(ContractProject).filter_by(id=parsed_project_id).first()
                if target_project is None:
                    raise HTTPException(
                        status_code=404,
                        detail=f"未找到指定的合同主任务（project_id={parsed_project_id}）",
                    )
                _assert_tenant_access(
                    target_project.tenant_id,
                    current_user,
                    '无权向其他业务部门的合同主任务追加版本',
                )
                if int(target_project.tenant_id) != int(tenant.id):
                    raise HTTPException(
                        status_code=403,
                        detail='目标合同主任务不属于当前选择的业务部门',
                    )

            rule_cfg = session.query(RuleConfig).filter_by(tenant_id=tenant.id).first()
            disabled_rule_ids = (
                list(rule_cfg.disabled_rule_ids)
                if (rule_cfg is not None and rule_cfg.disabled_rule_ids)
                else None
            )
            custom_rules = (
                list(rule_cfg.custom_rules)
                if (rule_cfg is not None and rule_cfg.custom_rules)
                else None
            )
            meta_overrides = _build_meta_overrides(rule_cfg)
            tenant_our_company = (
                str(getattr(rule_cfg, 'our_company', '') or '').strip()
                if rule_cfg is not None else ''
            )
            tenant_our_side = (
                _normalize_role_token(getattr(rule_cfg, 'our_side', None))
                if rule_cfg is not None else ''
            )
            effective_our_side = (
                clean_side
                or (parsed_stance_dict['our_party_role'] if parsed_stance_dict else '')
                or tenant_our_side
                or '乙方'
            )
            if clean_business_role:
                if parsed_stance_dict is None:
                    parsed_stance_dict = {
                        'resolved': True,
                        'our_party_role': effective_our_side,
                        'company_name': '',
                        'role_desc': clean_business_role,
                        'stance_source': 'manual_role',
                        'basis_note': f'手动指定我方业务身份（{clean_business_role}）',
                        'confirmed': True,
                    }
                else:
                    parsed_stance_dict['role_desc'] = clean_business_role

            created_tasks: list[ReviewTask] = []
            project_by_id: dict[int, ContractProject] = {}
            next_version_base = 0
            if target_project is not None:
                project_by_id[target_project.id] = target_project
                max_ver = (
                    session.query(func.max(ReviewTask.version_no))
                    .filter(ReviewTask.project_id == target_project.id)
                    .scalar()
                )
                next_version_base = int(max_ver or 0)

            for idx, up_file in enumerate(files):
                orig_name, saved_path = _save_upload_file(up_file, _UPLOAD_DIR)
                if target_project is not None:
                    assigned_project = target_project
                    ver_no = next_version_base + idx + 1
                    if clean_ver_label:
                        ver_lbl = (
                            clean_ver_label
                            if len(files) == 1
                            else f"V{ver_no} · {clean_ver_label}"[:64]
                        )
                    else:
                        ver_lbl = f"V{ver_no}"
                    target_project.updated_at = datetime.now()
                else:
                    # T80 批量上传关键语义：未传 project_id 时逐文件各自建 1 个主任务（V1）
                    proj_title = (
                        clean_project_title
                        if (clean_project_title and len(files) == 1)
                        else (Path(orig_name).stem or orig_name)
                    )
                    assigned_project = ContractProject(
                        title=proj_title[:256],
                        customer_name=clean_customer,
                        sales_owner=clean_sales,
                        signer_name=clean_signer,
                        biz_status='in_review',
                        final_task_id=None,
                        tenant_id=tenant.id,
                        creator_id=resolved_creator_id,
                        our_side=effective_our_side,
                        business_scene=clean_scene,
                    )
                    session.add(assigned_project)
                    session.flush()
                    project_by_id[assigned_project.id] = assigned_project
                    ver_no = 1
                    ver_lbl = clean_ver_label or 'V1'

                task_row = ReviewTask(
                    project_id=assigned_project.id,
                    version_no=ver_no,
                    version_label=ver_lbl,
                    version_note=clean_ver_note,
                    title=orig_name,
                    file_name=orig_name,
                    file_path=saved_path.as_posix(),
                    our_side=effective_our_side,
                    business_scene=clean_scene,
                    stance_input=clean_stance_input,
                    stance_parsed=parsed_stance_dict,
                    mode=mode,
                    status='pending',
                    tenant_id=tenant.id,
                    creator_id=resolved_creator_id,
                )
                session.add(task_row)
                session.flush()
                created_tasks.append(task_row)

            # T70-A：若未手选立场且未传已确认解析结果，但部门配了「我方公司名称」，逐份自动做 0-Token 首部公司名匹配
            if not clean_side and parsed_stance_dict is None and tenant_our_company and created_tasks:
                for row in created_tasks:
                    try:
                        doc = parse_document(str(row.file_path))
                        auto_res = resolve_stance(
                            contract_text=_sample_stance_text(getattr(doc, 'text', '') or ''),
                            stance_input='',
                            tenant_our_company=tenant_our_company,
                            tenant_our_side=tenant_our_side,
                        )
                        auto_role = _normalize_role_token(auto_res.get('our_party_role'))
                        if auto_res.get('resolved') and auto_role in VALID_ROLES:
                            row_sp = {
                                'resolved': True,
                                'our_party_role': auto_role,
                                'company_name': str(auto_res.get('company_name') or '')[:128],
                                'role_desc': clean_business_role or str(auto_res.get('role_desc') or '')[:64],
                                'stance_source': str(auto_res.get('stance_source') or 'company_match'),
                                'basis_note': str(auto_res.get('basis_note') or '租户我方公司名与合同首部匹配（0 Token）'),
                                'confirmed': True,
                            }
                            row.our_side = auto_role
                            row.stance_parsed = row_sp
                            if target_project is None and row.project_id in project_by_id:
                                project_by_id[row.project_id].our_side = auto_role
                    except Exception:
                        pass

            session.commit()
            out_list = [
                _task_to_out(t, project_by_id.get(t.project_id))
                for t in created_tasks
            ]
            enqueue_specs = [
                (t.id, t.file_path, t.our_side, t.stance_parsed) for t in created_tasks
            ]
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"创建审查任务失败：{e}") from e
        finally:
            session.close()

        for tid, fpath, row_side, row_sp in enqueue_specs:
            worker.submit_task(
                task_id=tid,
                file_path=fpath,
                mode=mode,
                tenant_db_id=tenant_id,
                tenant_code=tenant_code,
                disabled_rule_ids=disabled_rule_ids,
                custom_rules=custom_rules,
                our_side=row_side,
                business_scene=clean_scene,
                meta_overrides=meta_overrides,
                stance_context=row_sp,
            )

        cache_mod.invalidate_dashboard()
        return out_list

    @router.get('', response_model=TaskListResponse)
    def list_tasks(tenant_id: int = None, status: str = None,
                   keyword: str = None, project_id: int = None,
                   page: int = 1, page_size: int = 20,
                   current_user: Optional[dict] = Depends(get_optional_user)):
        """分页列表：tenant_id/status/project_id 精确过滤（status 非法 422）、keyword
        对 title/file_name 及所属主任务客户/销售/签署人模糊匹配；按 id 倒序；page 从 1 起。
        返回 {total, items}——total 为过滤后总数（非本页行数）。"""
        if status is not None and status not in TASK_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的任务状态过滤值 status={status!r}，可选值为 {TASK_STATUSES}",
            )
        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(
                status_code=422,
                detail="分页参数非法：要求 page >= 1 且 1 <= page_size <= 100",
            )

        effective_tenant_id = tenant_id
        if current_user is not None and str(current_user.get('role') or '') != 'admin':
            user_tid = current_user.get('tenant_id')
            if tenant_id is not None and (user_tid is None or int(tenant_id) != int(user_tid)):
                raise HTTPException(status_code=403, detail='无权查看其他业务部门的审查任务列表')
            effective_tenant_id = int(user_tid) if user_tid is not None else -1

        session = session_factory()
        try:
            query = session.query(ReviewTask)
            if effective_tenant_id is not None:
                query = query.filter(ReviewTask.tenant_id == effective_tenant_id)
            if status is not None:
                query = query.filter(ReviewTask.status == status)
            if project_id is not None:
                query = query.filter(ReviewTask.project_id == project_id)
            if keyword is not None and keyword.strip():
                kw = keyword.strip()
                query = query.outerjoin(
                    ContractProject,
                    ReviewTask.project_id == ContractProject.id,
                ).filter(
                    or_(
                        ReviewTask.title.contains(kw),
                        ReviewTask.file_name.contains(kw),
                        ReviewTask.version_label.contains(kw),
                        ContractProject.title.contains(kw),
                        ContractProject.customer_name.contains(kw),
                        ContractProject.sales_owner.contains(kw),
                        ContractProject.signer_name.contains(kw),
                    )
                )

            total = query.count()
            offset = (page - 1) * page_size
            rows = (
                query.order_by(ReviewTask.id.desc())
                .offset(offset)
                .limit(page_size)
                .all()
            )
            proj_ids = {r.project_id for r in rows if getattr(r, 'project_id', None) is not None}
            project_map = (
                {
                    p.id: p
                    for p in session.query(ContractProject)
                    .filter(ContractProject.id.in_(proj_ids))
                    .all()
                }
                if proj_ids
                else {}
            )
            return TaskListResponse(
                total=total,
                items=[_task_to_out(r, project_map.get(getattr(r, 'project_id', None))) for r in rows],
            )
        finally:
            session.close()

    @router.get('/{task_id}', response_model=TaskDetailResponse)
    def get_task(task_id: int):
        """详情：task + findings（按 severity high→medium→low、pos 排序）；
        不存在 404。"""
        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（task_id={task_id}）",
                )
            proj = (
                session.query(ContractProject).filter_by(id=task.project_id).first()
                if getattr(task, 'project_id', None) is not None
                else None
            )
            sorted_findings = sorted(
                list(task.findings or []),
                key=lambda f: (
                    _SEVERITY_RANK.get(f.severity or 'low', 3),
                    int(f.pos if f.pos is not None else -1),
                    f.id or 0,
                ),
            )
            return TaskDetailResponse(
                task=_task_to_out(task, proj),
                findings=[_finding_to_out(f) for f in sorted_findings],
            )
        finally:
            session.close()

    @router.get('/{task_id}/stream')
    def stream_task_progress(task_id: int):
        """SSE 实时进度流（GET /api/tasks/{task_id}/stream，协议 §4.6）。"""
        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（task_id={task_id}）",
                )
            db_status = task.status or 'pending'
            db_step = task.current_step or ('REPORT' if db_status == 'done' else 'PARSE')
            db_elapsed = float(task.elapsed_sec or 0.0)
            db_error = task.error_msg
        finally:
            session.close()

        def _event_generator():
            q = worker.broadcaster.subscribe(task_id)
            try:
                initial_msg = worker.broadcaster.latest(task_id)
                if initial_msg is None:
                    if db_status == 'done':
                        initial_msg = TaskProgressMessage(
                            task_id=task_id,
                            status='done',
                            current_step='REPORT',
                            step_status='done',
                            progress=100,
                            detail='审查已完成',
                            elapsed_sec=round(db_elapsed, 2),
                            error=None,
                        )
                    elif db_status == 'failed':
                        initial_msg = TaskProgressMessage(
                            task_id=task_id,
                            status='failed',
                            current_step=db_step if db_step in ('PREPROCESS', 'PARSE', 'SPLIT', 'LLM_EXTRACT', 'RULE_CHECK', 'LLM_SEMANTIC', 'REPORT') else 'PARSE',
                            step_status='failed',
                            progress=0,
                            detail=f"审查失败：{db_error or '未知原因'}",
                            elapsed_sec=round(db_elapsed, 2),
                            error=db_error or '审查失败',
                        )
                    else:
                        initial_msg = TaskProgressMessage(
                            task_id=task_id,
                            status='pending',
                            current_step='PARSE',
                            step_status='waiting',
                            progress=0,
                            detail='任务排队等待执行中',
                            elapsed_sec=0.0,
                            error=None,
                        )

                yield f"data: {initial_msg.model_dump_json()}\n\n"
                if initial_msg.status in ('done', 'failed'):
                    return

                last_sent_json = initial_msg.model_dump_json()
                consecutive_heartbeats = 0

                while consecutive_heartbeats < 40:
                    try:
                        msg: TaskProgressMessage = q.get(timeout=15.0)
                        consecutive_heartbeats = 0
                        msg_json = msg.model_dump_json()
                        if msg_json != last_sent_json:
                            yield f"data: {msg_json}\n\n"
                            last_sent_json = msg_json
                        if msg.status in ('done', 'failed'):
                            return
                    except queue.Empty:
                        # 检查是否已在后台完成但队列因竞争未捕获到末帧
                        latest_now = worker.broadcaster.latest(task_id)
                        if latest_now is not None and latest_now.status in ('done', 'failed'):
                            now_json = latest_now.model_dump_json()
                            if now_json != last_sent_json:
                                yield f"data: {now_json}\n\n"
                            return
                        consecutive_heartbeats += 1
                        yield ": keep-alive\n\n"
            finally:
                worker.broadcaster.unsubscribe(task_id, q)

        return StreamingResponse(
            _event_generator(),
            media_type='text/event-stream',
            headers={
                'Cache-Control': 'no-cache',
                'Connection': 'keep-alive',
                'X-Accel-Buffering': 'no',
            },
        )

    @router.post('/{task_id}/findings/{finding_id}/feedback',
                 response_model=FindingOut)
    def feedback_on_finding(task_id: int, finding_id: int,
                            action: str = Form(...)):
        """误报/确认/重置，联动多租户记忆库（V1.0 T11 的 API 化）。"""
        if action not in _VALID_FEEDBACK_ACTIONS:
            raise HTTPException(
                status_code=422,
                detail=f"非法的反馈动作 action={action!r}，仅支持 {_VALID_FEEDBACK_ACTIONS}",
            )

        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（task_id={task_id}）",
                )

            finding = (
                session.query(ReviewFinding)
                .filter_by(id=finding_id, task_id=task_id)
                .first()
            )
            if finding is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"未在该任务下找到对应的风险发现（task_id={task_id}, finding_id={finding_id}）",
                )

            tenant_code = (
                task.tenant.code
                if (task.tenant is not None and task.tenant.code)
                else 'default'
            )
            clause_text_for_fb = (
                finding.quote
                if (finding.quote and finding.quote.strip())
                else (finding.message or finding.rule_name)
            )

            if action == 'false_positive':
                fb_add_feedback(
                    rule_id=finding.rule_id,
                    clause_text=clause_text_for_fb,
                    action='false_positive',
                    tenant_id=tenant_code,
                )
                finding.status = 'suppressed'
            elif action == 'confirmed':
                fb_add_feedback(
                    rule_id=finding.rule_id,
                    clause_text=clause_text_for_fb,
                    action='confirmed',
                    tenant_id=tenant_code,
                )
                finding.status = 'confirmed'
            elif action == 'reset':
                fb_remove_feedback(
                    rule_id=finding.rule_id,
                    clause_text=clause_text_for_fb,
                    tenant_id=tenant_code,
                )
                finding.status = 'active'

            session.flush()

            # 同步重算该 task 的有效（未抑制 status != 'suppressed'）三级风险计数，
            # 使标记误报后对应等级计数减 1，reset 恢复后加 1，保持台账与详情自洽
            all_findings = (
                session.query(ReviewFinding)
                .filter_by(task_id=task_id)
                .all()
            )
            effective_findings = [f for f in all_findings if f.status != 'suppressed']
            task.high_count = sum(1 for f in effective_findings if f.severity == 'high')
            task.medium_count = sum(1 for f in effective_findings if f.severity == 'medium')
            task.low_count = sum(1 for f in effective_findings if f.severity == 'low')

            session.commit()
            cache_mod.invalidate_dashboard()
            return _finding_to_out(finding)
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"处理风险反馈失败：{e}") from e
        finally:
            session.close()

    # ── T30 失败任务重试 / 删除记录 ──────────────────────────────────

    @router.post('/{task_id}/cancel')
    def cancel_task(task_id: int,
                    current_user: Optional[dict] = Depends(get_optional_user)):
        """T75：协作式中断排队/运行中的审查任务（参考 BidGuard E30 实现）。

        规格:
            1. 仅 pending / running 可中断；done/failed 等终态返回 409（无需中断）；
            2. 置 worker 中断令牌 → 审查线程在下一个节点边界停止，绝不落半程 findings；
            3. 状态立即落 failed + error_msg='用户中断' 并广播 SSE 终态帧，
               前端铃铛/进度条即时收到终态，无需等待线程真正退出；
            4. 清理该任务残留 findings（重试场景），避免中断后仍展示上一轮风险；
            5. 删除护栏：DELETE 仍只允许终态，因此“中断→删除”不会与在途线程竞争。
        """
        session = session_factory()
        latest = worker.broadcaster.latest(task_id)
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（task_id={task_id}）",
                )
            if task.status not in ('pending', 'running'):
                raise HTTPException(
                    status_code=409,
                    detail=f"任务已结束（当前状态 {task.status}），无需中断",
                )

            worker.request_cancel(task_id)
            session.query(ReviewFinding).filter_by(task_id=task_id).delete()
            task.status = 'failed'
            task.error_msg = '用户中断'
            if not task.current_step:
                task.current_step = 'PARSE'
            failed_step = task.current_step
            elapsed = float(task.elapsed_sec or 0.0)
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"中断任务失败：{e}") from e
        finally:
            session.close()

        progress = int(latest.progress) if latest is not None else 0
        current_step = (
            latest.current_step
            if latest is not None and latest.current_step
            else failed_step
        )
        worker.broadcaster.publish(
            task_id,
            TaskProgressMessage(
                task_id=task_id,
                status='failed',
                current_step=current_step,
                step_status='failed',
                progress=max(0, min(100, progress)),
                detail='审查已中断：用户中断',
                elapsed_sec=round(float(latest.elapsed_sec) if latest is not None else elapsed, 2),
                error='用户中断',
            ),
        )
        cache_mod.invalidate_dashboard()
        return {
            'ok': True,
            'task_id': task_id,
            'status': 'failed',
            'message': f"任务 #{task_id} 已中断",
        }

    @router.post('/{task_id}/recheck', response_model=TaskOut)
    def recheck_task(
        task_id: int,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """T76 / T80：基于原文件与当前规则配置创建一条新的审查任务（原任务结果保留）。

        与 retry 的区别：
            - retry 只针对 failed，复用原任务行并覆盖旧结果；
            - recheck 针对 done/failed，新建任务行，原任务与历史 findings 原样保留，
              继承原 project_id，version_no 递增且标签标记“规则重审”，
              适合“改了规则后想再跑一遍”或“留档对比两次审查结果”。
        """
        session = session_factory()
        try:
            original = session.query(ReviewTask).filter_by(id=task_id).first()
            if original is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（id={task_id}）",
                )
            _assert_tenant_access(
                original.tenant_id,
                current_user,
                '无权重新审查其他业务部门的审查任务',
            )
            if original.status not in ('done', 'failed'):
                raise HTTPException(
                    status_code=422,
                    detail=f"仅已完成/失败任务可重新审查，当前状态为 {original.status}",
                )
            resolved = resolve_task_file_path(original.file_path)
            if not resolved.is_file():
                raise HTTPException(
                    status_code=422,
                    detail=(f"源文件已不存在（{original.file_path}），无法重新审查；"
                            "请删除该记录后重新上传"),
                )
            file_path = original.file_path
            if not Path(file_path).is_file():
                file_path = str(resolved)

            tenant = session.query(Tenant).filter_by(id=original.tenant_id).first()
            tenant_code = (tenant.code or 'default') if tenant else 'default'
            rule_cfg = session.query(RuleConfig).filter_by(tenant_id=original.tenant_id).first()
            disabled_rule_ids = (
                list(rule_cfg.disabled_rule_ids)
                if (rule_cfg is not None and rule_cfg.disabled_rule_ids)
                else None
            )
            custom_rules = (
                list(rule_cfg.custom_rules)
                if (rule_cfg is not None and rule_cfg.custom_rules)
                else None
            )
            raw_sp = getattr(original, 'stance_parsed', None)
            stance_ctx = raw_sp if isinstance(raw_sp, dict) and raw_sp else None

            orig_project_id = getattr(original, 'project_id', None)
            proj = (
                session.query(ContractProject).filter_by(id=orig_project_id).first()
                if orig_project_id is not None
                else None
            )
            orig_ver_no = int(getattr(original, 'version_no', None) or 1)
            if orig_project_id is not None:
                max_ver = (
                    session.query(func.max(ReviewTask.version_no))
                    .filter(ReviewTask.project_id == orig_project_id)
                    .scalar()
                )
                next_ver_no = int(max_ver or orig_ver_no) + 1
            else:
                next_ver_no = orig_ver_no + 1

            raw_orig_lbl = (getattr(original, 'version_label', None) or '').strip()
            base_lbl = (
                raw_orig_lbl.split('· 规则重审')[0].strip()
                if raw_orig_lbl
                else f"V{orig_ver_no}"
            ) or f"V{orig_ver_no}"
            recheck_label = f"{base_lbl} · 规则重审"[:64]

            new_task = ReviewTask(
                project_id=orig_project_id,
                version_no=next_ver_no,
                version_label=recheck_label,
                version_note=f"基于 #{original.id} 同文件按当前规则重新审查",
                title=original.title,
                file_name=original.file_name,
                file_path=file_path,
                contract_type=original.contract_type,
                our_side=getattr(original, 'our_side', None),
                business_scene=getattr(original, 'business_scene', None) or 'general',
                stance_input=getattr(original, 'stance_input', None),
                stance_parsed=raw_sp if isinstance(raw_sp, dict) else None,
                mode=original.mode or 'rules',
                status='pending',
                tenant_id=original.tenant_id,
                creator_id=original.creator_id,
            )
            session.add(new_task)
            if proj is not None:
                proj.updated_at = datetime.now()
            session.flush()
            enqueue = {
                'task_id': new_task.id,
                'file_path': file_path,
                'mode': new_task.mode,
                'tenant_db_id': new_task.tenant_id,
                'tenant_code': tenant_code,
                'disabled_rule_ids': disabled_rule_ids,
                'custom_rules': custom_rules,
                'our_side': getattr(new_task, 'our_side', None),
                'business_scene': getattr(new_task, 'business_scene', None) or 'general',
                'meta_overrides': _build_meta_overrides(rule_cfg),
                'stance_context': stance_ctx,
            }
            out = _task_to_out(new_task, proj)
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"重新审查任务创建失败：{e}") from e
        finally:
            session.close()

        worker.submit_task(**enqueue)
        cache_mod.invalidate_dashboard()
        return out

    @router.post('/{task_id}/retry', response_model=TaskOut)
    def retry_task(task_id: int,
                   mode: str = Form(None),
                   current_user: Optional[dict] = Depends(get_optional_user)):
        """失败任务重试：重置 pending 后按原租户与红线配置重新入队。

        规格:
            1. 仅 status='failed' 的任务可重试，其余状态 422（人话）；
            2. 可选 Form 字段 mode：切换审查模式（rules↔llm），缺省沿用原模式；
            3. 源文件已不存在 → 422（"请删除该记录后重新上传"）；
            4. 重置 status='pending' / current_step=None / error_msg=None；
               旧 findings 由 worker 执行时自动清理防翻倍（T20 机制）；
            5. T29 后 core/parser 对扫描件 PDF 自动 OCR，故无需 enable_ocr
               参数——重试即自动走 OCR 兜底。
        """
        if mode is not None and mode not in TASK_MODES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的审查模式 mode={mode!r}，仅支持 {TASK_MODES}",
            )

        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（id={task_id}）",
                )
            if task.status != 'failed':
                raise HTTPException(
                    status_code=422,
                    detail=f"仅失败（failed）任务可重试，当前状态为 {task.status}",
                )
            resolved = resolve_task_file_path(task.file_path)
            if not resolved.is_file():
                raise HTTPException(
                    status_code=422,
                    detail=(f"源文件已不存在（{task.file_path}），无法重试；"
                            "请删除该记录后重新上传"),
                )
            if not Path(task.file_path).is_file():
                # 跨运行时自愈：原绝对路径在本运行时不可达（./data 卷共享），
                # 改写为本地可达路径后再入队（同一文件，内容不变），
                # worker 按 file_path 解析读取。
                task.file_path = str(resolved)
            if mode is not None:
                task.mode = mode
            task.status = 'pending'
            task.current_step = None
            task.error_msg = None

            tenant = session.query(Tenant).filter_by(id=task.tenant_id).first()
            tenant_code = (tenant.code or 'default') if tenant else 'default'
            rule_cfg = session.query(RuleConfig).filter_by(tenant_id=task.tenant_id).first()
            disabled_rule_ids = (
                list(rule_cfg.disabled_rule_ids)
                if (rule_cfg is not None and rule_cfg.disabled_rule_ids)
                else None
            )
            custom_rules = (
                list(rule_cfg.custom_rules)
                if (rule_cfg is not None and rule_cfg.custom_rules)
                else None
            )
            # 入队参数在 session 关闭前捕获（commit 后对象属性仍可读，
            # 但显式捕获更稳，不依赖 expire_on_commit 配置）
            raw_sp = getattr(task, 'stance_parsed', None)
            stance_ctx = raw_sp if isinstance(raw_sp, dict) and raw_sp else None
            enqueue = {
                'task_id': task.id,
                'file_path': task.file_path,
                'mode': task.mode,
                'tenant_db_id': task.tenant_id,
                'tenant_code': tenant_code,
                'disabled_rule_ids': disabled_rule_ids,
                'custom_rules': custom_rules,
                'our_side': getattr(task, 'our_side', None),
                'business_scene': getattr(task, 'business_scene', None) or 'general',
                'meta_overrides': _build_meta_overrides(rule_cfg),
                'stance_context': stance_ctx,
            }
            proj_for_retry = (
                session.query(ContractProject).filter_by(id=task.project_id).first()
                if getattr(task, 'project_id', None) is not None
                else None
            )
            out = _task_to_out(task, proj_for_retry)
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"重试任务失败：{e}") from e
        finally:
            session.close()

        worker.submit_task(**enqueue)
        cache_mod.invalidate_dashboard()
        return out

    @router.delete('/{task_id}')
    def delete_task(
        task_id: int,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """删除审查任务记录：删任务行（findings 经 relationship 级联）+ 共享引用保护清理文件。

        规格:
            1. 仅终态（done/failed）可删；pending/running 422（避免与
               在途审查线程竞争）；
            2. T80：若删除的是所属主任务的 final_task_id，先置空 final_task_id 再删行；
            3. 文件清理仅限 data/uploads/ 目录内且已无其他 ReviewTask 共用的上传件
               （连带 <file>.ocr.txt 与 <file>.ocr.json 伴生缓存），防止 recheck 同文件误删。
        """
        session = session_factory()
        removed_files: list[str] = []
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(
                    status_code=404,
                    detail=f"审查任务不存在（id={task_id}）",
                )
            _assert_tenant_access(
                task.tenant_id,
                current_user,
                '无权删除其他业务部门的审查任务',
            )
            if task.status not in ('done', 'failed'):
                raise HTTPException(
                    status_code=422,
                    detail=f"任务仍在 {task.status}，暂不能删除；请先中断并等待终态后再操作",
                )
            # T75：删除前兜底置一次中断令牌——极端的“刚置 failed、线程仍在收尾”
            # 窗口里也不会再有写库动作；数据库层短事务，不存在锁死。
            worker.request_cancel(task_id)
            file_path = task.file_path
            # T80：若删掉的恰好是所属项目的最终生效版，先置空 final_task_id 再删行
            if getattr(task, 'project_id', None) is not None:
                proj = session.query(ContractProject).filter_by(id=task.project_id).first()
                if proj is not None and proj.final_task_id == task_id:
                    proj.final_task_id = None
                    proj.updated_at = datetime.now()
            # T69 / T78：先清理问答历史与报告分享等从表引用，防止 PostgreSQL 外键约束报错
            session.query(ReportShare).filter_by(task_id=task_id).delete()
            session.query(QaSession).filter_by(task_id=task_id).delete()
            session.delete(task)
            session.commit()
            # T80：校验剩余 ReviewTask 已无其他引用同一 file_path 后，再清理磁盘原件与 OCR 缓存
            removed_files = _cleanup_unreferenced_upload_files(session, [file_path])
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"删除任务失败：{e}") from e
        finally:
            session.close()

        # T35：同步清理 worker 内存中的去重/进度集合——SQLite rowid 删除后
        # 可复用，不清的话复用同 id 的新任务会被旧的"已完成"记忆静默跳过
        try:
            worker.discard_task_records(task_id)
            cache_mod.invalidate_dashboard()
        except Exception:
            pass  # 集合清理失败不影响删除主流程

        return {'ok': True, 'deleted_task_id': task_id, 'removed_files': removed_files}

    return router