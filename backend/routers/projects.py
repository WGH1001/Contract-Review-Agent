# -*- coding: utf-8 -*-
"""T80 · 合同主任务（ContractProject）多版本迭代、业务归属与最终生效版路由。

端点清单：
    GET    /api/projects                          分页列表（支持部门/状态/关键词/客户/销售过滤）
    POST   /api/projects                          新建合同主任务（业务归属严格选填）
    GET    /api/projects/{project_id}             主任务详情与全部版本节点
    PATCH  /api/projects/{project_id}             更新业务归属或切换业务闭环状态
    POST   /api/projects/{project_id}/versions    向既有主任务上传单份新修订版本并入队审查
    POST   /api/projects/{project_id}/final-version 标记或取消最终生效版本
    DELETE /api/projects/{project_id}             级联删除主任务、子版本与无引用物理文件
"""
from __future__ import annotations

from datetime import datetime
import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy import func, or_

from backend import auth as auth_mod
from backend import cache as cache_mod
from backend.auth import get_optional_user
from backend.models import (
    ContractProject,
    QaSession,
    ReportShare,
    ReviewFinding,
    ReviewTask,
    RuleConfig,
    Tenant,
)
from backend.routers import tasks as tasks_router_mod
from backend.routers.tasks import (
    _assert_tenant_access,
    _build_meta_overrides,
    _cleanup_unreferenced_upload_files,
    _normalize_role_token,
    _resolve_creator_id,
    _save_upload_file,
    _task_to_out,
)
from backend.schemas import (
    BUSINESS_SCENES,
    PROJECT_BIZ_STATUSES,
    STANCE_CHOICES,
    TASK_MODES,
    ProjectCreateRequest,
    ProjectFinalVersionRequest,
    ProjectListResponse,
    ProjectOut,
    ProjectUpdateRequest,
    TaskOut,
    TaskSummaryOut,
)
from backend.worker import TaskWorker
from core.parser import parse_document
from core.stance_resolver import VALID_ROLES, resolve_stance


def _sample_stance_text(raw_text: str) -> str:
    txt = (raw_text or '').strip()
    if len(txt) <= 8000:
        return txt
    return f"{txt[:5500]}\n...\n{txt[-2500:]}"


def _task_to_summary(task: ReviewTask, final_task_id: Optional[int]) -> TaskSummaryOut:
    ver_no = int(getattr(task, 'version_no', None) or 1)
    ver_label = (getattr(task, 'version_label', None) or '').strip() or f"V{ver_no}"
    is_final = bool(
        final_task_id is not None
        and task.id is not None
        and int(final_task_id) == int(task.id)
    )
    return TaskSummaryOut(
        id=task.id,
        project_id=getattr(task, 'project_id', None),
        version_no=ver_no,
        version_label=ver_label,
        version_note=getattr(task, 'version_note', None),
        is_final=is_final,
        title=task.title,
        file_name=task.file_name,
        contract_type=task.contract_type,
        our_side=getattr(task, 'our_side', None),
        business_scene=getattr(task, 'business_scene', None) or 'general',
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
        created_at=task.created_at.isoformat() if getattr(task, 'created_at', None) else None,
    )


def _build_project_out(proj: ContractProject, task_rows: list[ReviewTask]) -> ProjectOut:
    sorted_rows = sorted(
        list(task_rows or []),
        key=lambda t: (int(getattr(t, 'version_no', None) or 1), int(t.id or 0)),
    )
    versions = [_task_to_summary(t, proj.final_task_id) for t in sorted_rows]
    latest_task = versions[-1] if versions else None
    final_task = (
        next((v for v in versions if v.is_final), None)
        if proj.final_task_id is not None
        else None
    )
    return ProjectOut(
        id=proj.id,
        project_code=proj.project_code,
        title=proj.title,
        customer_name=proj.customer_name,
        sales_owner=proj.sales_owner,
        signer_name=proj.signer_name,
        biz_status=proj.biz_status or 'in_review',
        final_task_id=proj.final_task_id,
        tenant_id=proj.tenant_id,
        creator_id=proj.creator_id,
        our_side=proj.our_side,
        business_scene=proj.business_scene or 'general',
        remark=proj.remark,
        created_at=proj.created_at.isoformat() if getattr(proj, 'created_at', None) else None,
        updated_at=proj.updated_at.isoformat() if getattr(proj, 'updated_at', None) else None,
        version_count=len(versions),
        latest_task=latest_task,
        final_task=final_task,
        versions=versions,
    )


def _audit_actor(user_payload: Optional[dict], fallback_tenant_id: Optional[int]) -> tuple[str, str, Optional[int]]:
    if user_payload is None:
        return ('anonymous', 'anonymous', fallback_tenant_id)
    return (
        str(user_payload.get('sub') or 'anonymous'),
        str(user_payload.get('role') or 'anonymous'),
        user_payload.get('tenant_id', fallback_tenant_id),
    )


def create_projects_router(session_factory, worker: TaskWorker) -> APIRouter:
    """构建合同主任务与多版本管理路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/projects', tags=['projects'])

    @router.get('', response_model=ProjectListResponse)
    def list_projects(
        tenant_id: Optional[int] = None,
        biz_status: Optional[str] = None,
        keyword: Optional[str] = None,
        customer_name: Optional[str] = None,
        sales_owner: Optional[str] = None,
        page: int = 1,
        page_size: int = 20,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """分页列出合同主任务（携带 Token 时非 admin 强制限制本部门，跨部门查 403）。"""
        if biz_status is not None and biz_status not in PROJECT_BIZ_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的主任务业务状态 biz_status={biz_status!r}，可选值为 {PROJECT_BIZ_STATUSES}",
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
                raise HTTPException(status_code=403, detail='无权查看其他业务部门的合同主任务')
            effective_tenant_id = int(user_tid) if user_tid is not None else -1

        session = session_factory()
        try:
            query = session.query(ContractProject)
            if effective_tenant_id is not None:
                query = query.filter(ContractProject.tenant_id == effective_tenant_id)
            if biz_status is not None:
                query = query.filter(ContractProject.biz_status == biz_status)
            if customer_name is not None and customer_name.strip():
                query = query.filter(ContractProject.customer_name.contains(customer_name.strip()))
            if sales_owner is not None and sales_owner.strip():
                query = query.filter(ContractProject.sales_owner.contains(sales_owner.strip()))
            if keyword is not None and keyword.strip():
                kw = keyword.strip()
                query = query.filter(
                    or_(
                        ContractProject.title.contains(kw),
                        ContractProject.project_code.contains(kw),
                        ContractProject.customer_name.contains(kw),
                        ContractProject.sales_owner.contains(kw),
                        ContractProject.signer_name.contains(kw),
                        ContractProject.remark.contains(kw),
                        ContractProject.tasks.any(
                            or_(
                                ReviewTask.file_name.contains(kw),
                                ReviewTask.title.contains(kw),
                                ReviewTask.version_label.contains(kw),
                            )
                        ),
                    )
                )

            total = query.count()
            offset = (page - 1) * page_size
            projects = (
                query.order_by(ContractProject.updated_at.desc(), ContractProject.id.desc())
                .offset(offset)
                .limit(page_size)
                .all()
            )
            proj_ids = [p.id for p in projects]
            tasks_by_proj: dict[int, list[ReviewTask]] = {pid: [] for pid in proj_ids}
            if proj_ids:
                child_rows = (
                    session.query(ReviewTask)
                    .filter(ReviewTask.project_id.in_(proj_ids))
                    .order_by(ReviewTask.version_no.asc(), ReviewTask.id.asc())
                    .all()
                )
                for r in child_rows:
                    if r.project_id in tasks_by_proj:
                        tasks_by_proj[r.project_id].append(r)

            items = [_build_project_out(p, tasks_by_proj.get(p.id, [])) for p in projects]
            return ProjectListResponse(total=total, items=items)
        finally:
            session.close()

    @router.post('', response_model=ProjectOut)
    def create_project(
        body: ProjectCreateRequest,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """新建合同主任务（可不传文件仅建壳，全部业务归属字段选填）。"""
        clean_title = (body.title or '').strip()[:256]
        if not clean_title:
            raise HTTPException(status_code=422, detail='合同主任务标题不能为空')

        clean_side = (body.our_side or '').strip()
        if clean_side not in STANCE_CHOICES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的我方立场 our_side={body.our_side!r}，仅支持 {STANCE_CHOICES}",
            )
        clean_scene = (body.business_scene or 'general').strip() or 'general'
        if clean_scene not in BUSINESS_SCENES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的业务场景 business_scene={body.business_scene!r}，仅支持 {BUSINESS_SCENES}",
            )

        if body.tenant_id is not None:
            _assert_tenant_access(body.tenant_id, current_user, '无权在其他业务部门新建合同主任务')

        session = session_factory()
        try:
            eff_tenant_id = body.tenant_id
            if eff_tenant_id is None and current_user is not None:
                eff_tenant_id = current_user.get('tenant_id')
            if eff_tenant_id is None:
                first_t = session.query(Tenant).order_by(Tenant.id.asc()).first()
                if first_t is None:
                    raise HTTPException(status_code=404, detail='系统中暂无可用租户/部门')
                eff_tenant_id = first_t.id

            _assert_tenant_access(eff_tenant_id, current_user, '无权在其他业务部门新建合同主任务')
            tenant = session.query(Tenant).filter_by(id=int(eff_tenant_id)).first()
            if tenant is None:
                raise HTTPException(status_code=404, detail=f"未找到指定的租户/部门（tenant_id={eff_tenant_id}）")

            resolved_creator_id = _resolve_creator_id(session, current_user)
            now_ts = datetime.now()
            proj = ContractProject(
                project_code=(body.project_code or '').strip()[:64] or None,
                title=clean_title,
                customer_name=(body.customer_name or '').strip()[:128] or None,
                sales_owner=(body.sales_owner or '').strip()[:64] or None,
                signer_name=(body.signer_name or '').strip()[:128] or None,
                biz_status='in_review',
                final_task_id=None,
                tenant_id=tenant.id,
                creator_id=resolved_creator_id,
                our_side=clean_side or None,
                business_scene=clean_scene,
                remark=(body.remark or '').strip()[:2000] or None,
                created_at=now_ts,
                updated_at=now_ts,
            )
            session.add(proj)
            session.commit()
            out = _build_project_out(proj, [])
            proj_id = proj.id
            proj_tenant_id = proj.tenant_id
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"创建合同主任务失败：{e}") from e
        finally:
            session.close()

        uname, role, audit_tid = _audit_actor(current_user, proj_tenant_id)
        auth_mod.record_audit(
            session_factory,
            user_name=uname,
            role=role,
            tenant_id=audit_tid,
            action='create_project',
            target=f'project:{proj_id}',
            detail=f'title={clean_title}',
        )
        return out

    @router.get('/{project_id}', response_model=ProjectOut)
    def get_project(
        project_id: int,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """主任务详情与按 version_no 升序排列的全部版本节点。"""
        session = session_factory()
        try:
            proj = session.query(ContractProject).filter_by(id=project_id).first()
            if proj is None:
                raise HTTPException(status_code=404, detail=f"合同主任务不存在（project_id={project_id}）")
            _assert_tenant_access(proj.tenant_id, current_user, '无权查看其他业务部门的合同主任务')
            tasks = (
                session.query(ReviewTask)
                .filter_by(project_id=proj.id)
                .order_by(ReviewTask.version_no.asc(), ReviewTask.id.asc())
                .all()
            )
            return _build_project_out(proj, tasks)
        finally:
            session.close()

    @router.patch('/{project_id}', response_model=ProjectOut)
    def update_project(
        project_id: int,
        body: ProjectUpdateRequest,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """更新合同主任务的业务归属属性或切换业务闭环状态（in_review/completed/voided）。"""
        fields_set = body.model_fields_set
        if 'biz_status' in fields_set and body.biz_status not in PROJECT_BIZ_STATUSES:
            raise HTTPException(
                status_code=422,
                detail=f"非法的主任务业务状态 biz_status={body.biz_status!r}，可选值为 {PROJECT_BIZ_STATUSES}",
            )
        if 'our_side' in fields_set:
            clean_side = (body.our_side or '').strip()
            if clean_side not in STANCE_CHOICES:
                raise HTTPException(
                    status_code=422,
                    detail=f"非法的我方立场 our_side={body.our_side!r}，仅支持 {STANCE_CHOICES}",
                )
        if 'business_scene' in fields_set:
            clean_scene = (body.business_scene or 'general').strip() or 'general'
            if clean_scene not in BUSINESS_SCENES:
                raise HTTPException(
                    status_code=422,
                    detail=f"非法的业务场景 business_scene={body.business_scene!r}，仅支持 {BUSINESS_SCENES}",
                )

        session = session_factory()
        try:
            proj = session.query(ContractProject).filter_by(id=project_id).first()
            if proj is None:
                raise HTTPException(status_code=404, detail=f"合同主任务不存在（project_id={project_id}）")
            _assert_tenant_access(proj.tenant_id, current_user, '无权修改其他业务部门的合同主任务')

            changed_keys: list[str] = []
            if 'title' in fields_set:
                new_title = (body.title or '').strip()[:256]
                if not new_title:
                    raise HTTPException(status_code=422, detail='合同主任务标题不能为空')
                proj.title = new_title
                changed_keys.append('title')
            if 'project_code' in fields_set:
                proj.project_code = (body.project_code or '').strip()[:64] or None
                changed_keys.append('project_code')
            if 'customer_name' in fields_set:
                proj.customer_name = (body.customer_name or '').strip()[:128] or None
                changed_keys.append('customer_name')
            if 'sales_owner' in fields_set:
                proj.sales_owner = (body.sales_owner or '').strip()[:64] or None
                changed_keys.append('sales_owner')
            if 'signer_name' in fields_set:
                proj.signer_name = (body.signer_name or '').strip()[:128] or None
                changed_keys.append('signer_name')
            if 'biz_status' in fields_set and body.biz_status is not None:
                proj.biz_status = body.biz_status
                changed_keys.append(f'biz_status={body.biz_status}')
            if 'our_side' in fields_set:
                proj.our_side = (body.our_side or '').strip() or None
                changed_keys.append('our_side')
            if 'business_scene' in fields_set:
                proj.business_scene = (body.business_scene or 'general').strip() or 'general'
                changed_keys.append('business_scene')
            if 'remark' in fields_set:
                proj.remark = (body.remark or '').strip()[:2000] or None
                changed_keys.append('remark')

            proj.updated_at = datetime.now()
            session.commit()
            tasks = (
                session.query(ReviewTask)
                .filter_by(project_id=proj.id)
                .order_by(ReviewTask.version_no.asc(), ReviewTask.id.asc())
                .all()
            )
            out = _build_project_out(proj, tasks)
            proj_tenant_id = proj.tenant_id
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"更新合同主任务失败：{e}") from e
        finally:
            session.close()

        uname, role, audit_tid = _audit_actor(current_user, proj_tenant_id)
        auth_mod.record_audit(
            session_factory,
            user_name=uname,
            role=role,
            tenant_id=audit_tid,
            action='update_project',
            target=f'project:{project_id}',
            detail=', '.join(changed_keys) or 'no_change',
        )
        return out

    @router.post('/{project_id}/versions', response_model=TaskOut)
    def upload_project_version(
        project_id: int,
        file: UploadFile = File(...),
        mode: str = Form('rules'),
        our_side: str = Form(''),
        business_scene: str = Form(''),
        business_role: str = Form(''),
        stance_input: str = Form(''),
        stance_parsed: str = Form(''),
        version_label: str = Form(''),
        version_note: str = Form(''),
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """向既有合同主任务上传单份新修订版本，自动递增 version_no 并入队审查。"""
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
        raw_scene = (business_scene or '').strip()
        if raw_scene and raw_scene not in BUSINESS_SCENES:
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
                raise HTTPException(status_code=422, detail=f"非法的 stance_parsed JSON 格式：{e}") from e
            if not isinstance(sp_obj, dict):
                raise HTTPException(status_code=422, detail='stance_parsed 必须是 JSON 对象')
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

        session = session_factory()
        try:
            proj = session.query(ContractProject).filter_by(id=project_id).first()
            if proj is None:
                raise HTTPException(status_code=404, detail=f"合同主任务不存在（project_id={project_id}）")
            _assert_tenant_access(proj.tenant_id, current_user, '无权向其他业务部门的合同主任务上传新版本')

            tenant = session.query(Tenant).filter_by(id=proj.tenant_id).first()
            tenant_code = (tenant.code or 'default') if tenant else 'default'
            rule_cfg = session.query(RuleConfig).filter_by(tenant_id=proj.tenant_id).first()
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
                if rule_cfg is not None
                else ''
            )
            tenant_our_side = (
                _normalize_role_token(getattr(rule_cfg, 'our_side', None))
                if rule_cfg is not None
                else ''
            )

            eff_scene = raw_scene or (proj.business_scene or 'general')
            if eff_scene not in BUSINESS_SCENES:
                eff_scene = 'general'
            eff_side = (
                clean_side
                or (parsed_stance_dict['our_party_role'] if parsed_stance_dict else '')
                or _normalize_role_token(proj.our_side)
                or tenant_our_side
                or '乙方'
            )
            if clean_business_role:
                if parsed_stance_dict is None:
                    parsed_stance_dict = {
                        'resolved': True,
                        'our_party_role': eff_side,
                        'company_name': '',
                        'role_desc': clean_business_role,
                        'stance_source': 'manual_role',
                        'basis_note': f'手动指定我方业务身份（{clean_business_role}）',
                        'confirmed': True,
                    }
                else:
                    parsed_stance_dict['role_desc'] = clean_business_role

            resolved_creator_id = _resolve_creator_id(session, current_user) or proj.creator_id
            max_ver = (
                session.query(func.max(ReviewTask.version_no))
                .filter(ReviewTask.project_id == proj.id)
                .scalar()
            )
            next_ver = int(max_ver or 0) + 1
            eff_label = (version_label or '').strip()[:64] or f"V{next_ver}"
            eff_note = (version_note or '').strip()[:256] or None

            orig_name, saved_path = _save_upload_file(file, tasks_router_mod._UPLOAD_DIR)
            task_row = ReviewTask(
                project_id=proj.id,
                version_no=next_ver,
                version_label=eff_label,
                version_note=eff_note,
                title=orig_name,
                file_name=orig_name,
                file_path=saved_path.as_posix(),
                our_side=eff_side,
                business_scene=eff_scene,
                stance_input=clean_stance_input,
                stance_parsed=parsed_stance_dict,
                mode=mode,
                status='pending',
                tenant_id=proj.tenant_id,
                creator_id=resolved_creator_id,
            )
            session.add(task_row)
            proj.updated_at = datetime.now()
            session.flush()

            if (
                not clean_side
                and not proj.our_side
                and parsed_stance_dict is None
                and tenant_our_company
            ):
                try:
                    doc = parse_document(str(task_row.file_path))
                    auto_res = resolve_stance(
                        contract_text=_sample_stance_text(getattr(doc, 'text', '') or ''),
                        stance_input='',
                        tenant_our_company=tenant_our_company,
                        tenant_our_side=tenant_our_side,
                    )
                    auto_role = _normalize_role_token(auto_res.get('our_party_role'))
                    if auto_res.get('resolved') and auto_role in VALID_ROLES:
                        task_row.our_side = auto_role
                        task_row.stance_parsed = {
                            'resolved': True,
                            'our_party_role': auto_role,
                            'company_name': str(auto_res.get('company_name') or '')[:128],
                            'role_desc': clean_business_role or str(auto_res.get('role_desc') or '')[:64],
                            'stance_source': str(auto_res.get('stance_source') or 'company_match'),
                            'basis_note': str(auto_res.get('basis_note') or '租户我方公司名与合同首部匹配（0 Token）'),
                            'confirmed': True,
                        }
                except Exception:
                    pass

            enqueue = {
                'task_id': task_row.id,
                'file_path': task_row.file_path,
                'mode': mode,
                'tenant_db_id': proj.tenant_id,
                'tenant_code': tenant_code,
                'disabled_rule_ids': disabled_rule_ids,
                'custom_rules': custom_rules,
                'our_side': task_row.our_side,
                'business_scene': eff_scene,
                'meta_overrides': meta_overrides,
                'stance_context': task_row.stance_parsed,
            }
            out = _task_to_out(task_row, proj)
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"上传新修订版本失败：{e}") from e
        finally:
            session.close()

        worker.submit_task(**enqueue)
        cache_mod.invalidate_dashboard()
        return out

    @router.post('/{project_id}/final-version', response_model=ProjectOut)
    def set_final_version(
        project_id: int,
        body: ProjectFinalVersionRequest,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """标记或取消最终生效版本（校验 task 归属该项目且 status=='done'，否则 422）。"""
        session = session_factory()
        try:
            proj = session.query(ContractProject).filter_by(id=project_id).first()
            if proj is None:
                raise HTTPException(status_code=404, detail=f"合同主任务不存在（project_id={project_id}）")
            _assert_tenant_access(proj.tenant_id, current_user, '无权修改其他业务部门的最终生效版本')

            if body.task_id is None:
                proj.final_task_id = None
            else:
                target_task = session.query(ReviewTask).filter_by(id=int(body.task_id)).first()
                if target_task is None or target_task.project_id != proj.id:
                    raise HTTPException(
                        status_code=422,
                        detail=f"所选版本（task_id={body.task_id}）不存在或不属于当前合同主任务",
                    )
                if (target_task.status or '') != 'done':
                    raise HTTPException(
                        status_code=422,
                        detail=f"仅已完成审查（done）的版本可标记为最终生效版，当前状态为 {target_task.status}",
                    )
                proj.final_task_id = target_task.id

            proj.updated_at = datetime.now()
            session.commit()
            tasks = (
                session.query(ReviewTask)
                .filter_by(project_id=proj.id)
                .order_by(ReviewTask.version_no.asc(), ReviewTask.id.asc())
                .all()
            )
            out = _build_project_out(proj, tasks)
            proj_tenant_id = proj.tenant_id
            final_tid = proj.final_task_id
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"设置最终生效版本失败：{e}") from e
        finally:
            session.close()

        uname, role, audit_tid = _audit_actor(current_user, proj_tenant_id)
        auth_mod.record_audit(
            session_factory,
            user_name=uname,
            role=role,
            tenant_id=audit_tid,
            action='set_final_version',
            target=f'project:{project_id}',
            detail=f'final_task_id={final_tid}',
        )
        return out

    @router.delete('/{project_id}')
    def delete_project(
        project_id: int,
        current_user: Optional[dict] = Depends(get_optional_user),
    ):
        """级联删除合同主任务及全部子版本：
        1. 任一子版本为 pending/running 时 422 阻断；
        2. 按 PostgreSQL 外键安全顺序删库：final_task_id=None → QaSession → ReportShare → ReviewFinding → ReviewTask → ContractProject；
        3. 事务提交后校验物理文件已无任何剩余 ReviewTask 引用且位于 data/uploads/ 内，清理原文件及 .ocr.txt / .ocr.json。
        """
        session = session_factory()
        removed_files: list[str] = []
        child_ids: list[int] = []
        proj_tenant_id: Optional[int] = None
        try:
            proj = session.query(ContractProject).filter_by(id=project_id).first()
            if proj is None:
                raise HTTPException(status_code=404, detail=f"合同主任务不存在（project_id={project_id}）")
            _assert_tenant_access(proj.tenant_id, current_user, '无权删除其他业务部门的合同主任务')
            proj_tenant_id = proj.tenant_id

            child_tasks = session.query(ReviewTask).filter_by(project_id=project_id).all()
            active_tasks = [t for t in child_tasks if t.status in ('pending', 'running')]
            if active_tasks:
                raise HTTPException(
                    status_code=422,
                    detail=f"该合同主任务仍有 {len(active_tasks)} 个排队或审查中的版本，请先中断并等待终态后再删除",
                )

            for t in child_tasks:
                worker.request_cancel(t.id)
            child_ids = [t.id for t in child_tasks]
            candidate_paths = [t.file_path for t in child_tasks if t.file_path]

            # PostgreSQL 外键安全删除顺序
            proj.final_task_id = None
            session.flush()
            if child_ids:
                session.query(QaSession).filter(QaSession.task_id.in_(child_ids)).delete(
                    synchronize_session=False
                )
                session.query(ReportShare).filter(ReportShare.task_id.in_(child_ids)).delete(
                    synchronize_session=False
                )
                session.query(ReviewFinding).filter(ReviewFinding.task_id.in_(child_ids)).delete(
                    synchronize_session=False
                )
                session.query(ReviewTask).filter(ReviewTask.id.in_(child_ids)).delete(
                    synchronize_session=False
                )
            session.delete(proj)
            session.commit()
            removed_files = _cleanup_unreferenced_upload_files(session, candidate_paths)
        except HTTPException:
            session.rollback()
            raise
        except Exception as e:
            session.rollback()
            raise HTTPException(status_code=500, detail=f"删除合同主任务失败：{e}") from e
        finally:
            session.close()

        for tid in child_ids:
            try:
                worker.discard_task_records(tid)
            except Exception:
                pass
        cache_mod.invalidate_dashboard()

        uname, role, audit_tid = _audit_actor(current_user, proj_tenant_id)
        auth_mod.record_audit(
            session_factory,
            user_name=uname,
            role=role,
            tenant_id=audit_tid,
            action='delete_project',
            target=f'project:{project_id}',
            detail=f'deleted_versions={len(child_ids)}',
        )
        return {
            'ok': True,
            'deleted_project_id': project_id,
            'deleted_task_ids': child_ids,
            'removed_files': removed_files,
        }

    return router
