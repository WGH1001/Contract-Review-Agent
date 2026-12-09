# -*- coding: utf-8 -*-
"""T78 · Web 风险批注清单免登录受控只读分享路由。

端点：
    POST   /api/tasks/{task_id}/shares    创建分享短链（支持全量/子集、有效期、可选提取码）
    GET    /api/tasks/{task_id}/shares    列出当前任务未撤销的分享记录
    POST   /api/shares/{share_id}/revoke  一键撤销分享链接
    DELETE /api/shares/{share_id}         撤销分享链接别名
    GET    /api/shares/{token}            严格公开只读端点（免登录，不挂载 get_optional_user）
"""
from datetime import datetime, timedelta
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from fastapi.responses import JSONResponse

from backend import auth as auth_mod
from backend import throttle as throttle_mod
from backend.models import ReportShare, ReviewFinding, ReviewTask, User
from backend.schemas import (
    ShareCreateOut,
    ShareCreateRequest,
    ShareListItemOut,
    SharePublicDetailOut,
    SharePublicFindingOut,
)
from core.domain_classifier import classify_finding_domain

_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}


def _resolve_client_ip(request: Request) -> str:
    """解析请求来源 IP，用于提取码失败限流键隔离。"""
    xff = (request.headers.get('x-forwarded-for') or '').split(',')[0].strip()
    if xff:
        return xff
    if request.client and request.client.host:
        return str(request.client.host)
    return 'unknown'


def _assert_task_tenant_access(task: ReviewTask, user_payload: Optional[dict], detail: str) -> None:
    """携带有效 Token 时校验租户归属（admin 放行全部，非 admin 仅限本部门）。"""
    if user_payload is None:
        return
    role = str(user_payload.get('role') or '')
    if role == 'admin':
        return
    user_tid = user_payload.get('tenant_id')
    if user_tid is None or int(user_tid) != int(task.tenant_id):
        raise HTTPException(status_code=403, detail=detail)


def _resolve_creator_id(session, user_payload: Optional[dict]) -> Optional[int]:
    """从 Token 查库解析 creator_id；虚拟测试 Token 查无此人时安全返回 None 防外键异常。"""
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


def _sort_findings(rows: list[ReviewFinding]) -> list[ReviewFinding]:
    return sorted(
        rows,
        key=lambda r: (
            _SEVERITY_RANK.get((r.severity or 'low').lower(), 3),
            int(r.pos if r.pos is not None else -1),
            r.id or 0,
        ),
    )


def _extract_our_side(task: ReviewTask) -> Optional[str]:
    side = (getattr(task, 'our_side', None) or '').strip()
    if side:
        return side
    sp = getattr(task, 'stance_parsed', None)
    if isinstance(sp, dict):
        role = (sp.get('our_party_role') or '').strip()
        if role:
            return role
    return None


def create_shares_router(session_factory) -> APIRouter:
    """构建报告风险清单分享路由（依赖注入版）。"""
    router = APIRouter(prefix='/api', tags=['shares'])

    @router.post('/tasks/{task_id}/shares', response_model=ShareCreateOut)
    def create_task_share(
        task_id: int,
        body: ShareCreateRequest,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """为已完成审查任务生成只读风险清单分享短链。"""
        raw_code = (body.access_code or '').strip()
        if raw_code and (len(raw_code) < 4 or len(raw_code) > 32):
            raise HTTPException(status_code=422, detail='提取码长度需在 4~32 位字符之间')

        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(status_code=404, detail=f'未找到审查任务（task_id={task_id}）')

            _assert_task_tenant_access(task, user_payload, '无权为其他部门的审查任务创建分享链接')

            if (task.status or '') != 'done':
                raise HTTPException(status_code=422, detail='仅已完成的审查任务支持创建风险分享清单')

            task_findings = session.query(ReviewFinding).filter_by(task_id=task_id).all()
            by_id = {f.id: f for f in task_findings}

            selected_ids: Optional[list[int]]
            if body.finding_ids is None:
                selected_ids = None
                finding_count = sum(
                    1 for f in task_findings if (f.status or 'active') != 'suppressed'
                )
            else:
                if len(body.finding_ids) == 0:
                    raise HTTPException(status_code=422, detail='请至少选择 1 条风险项')
                seen: set[int] = set()
                valid_selected: list[int] = []
                for raw_fid in body.finding_ids:
                    if raw_fid not in by_id:
                        raise HTTPException(
                            status_code=422,
                            detail=f'风险项 #{raw_fid} 不属于当前任务 #{task_id}',
                        )
                    if raw_fid in seen:
                        continue
                    seen.add(raw_fid)
                    if (by_id[raw_fid].status or 'active') != 'suppressed':
                        valid_selected.append(raw_fid)
                if not valid_selected:
                    raise HTTPException(
                        status_code=422,
                        detail='所选风险项均已标记为误报抑制，请至少保留 1 条有效风险',
                    )
                selected_ids = valid_selected
                finding_count = len(valid_selected)

            now = datetime.now()
            expires_at = now + timedelta(hours=int(body.expires_hours))
            code_hash = auth_mod.hash_password(raw_code) if raw_code else None
            title = (
                (body.title or '').strip()
                or (task.title or '').strip()
                or (task.file_name or '').strip()
                or f'合同#{task.id}'
            )[:256]
            domain_filter = (body.domain_filter or '').strip()[:128] or None
            creator_id = _resolve_creator_id(session, user_payload)
            share_token = secrets.token_urlsafe(24)

            share = ReportShare(
                token=share_token,
                task_id=task.id,
                tenant_id=task.tenant_id,
                creator_id=creator_id,
                title=title,
                selected_finding_ids=selected_ids,
                domain_filter=domain_filter,
                access_code_hash=code_hash,
                expires_at=expires_at,
                revoked=False,
                view_count=0,
                created_at=now,
            )
            session.add(share)
            session.commit()
            session.refresh(share)

            out = ShareCreateOut(
                id=share.id,
                token=share.token,
                share_path=f'/share/{share.token}',
                expires_at=share.expires_at.isoformat(timespec='seconds'),
                has_access_code=bool(share.access_code_hash),
                finding_count=finding_count,
                view_count=int(share.view_count or 0),
                created_at=share.created_at.isoformat(timespec='seconds'),
            )
            audit_tenant_id = task.tenant_id
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'创建分享链接失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=str((user_payload or {}).get('sub') or 'anonymous'),
            role=str((user_payload or {}).get('role') or 'anonymous'),
            tenant_id=audit_tenant_id,
            action='create_share',
            target=f'share:{out.id}',
            detail=f'task_id={task_id}, expires_hours={body.expires_hours}, has_code={out.has_access_code}, count={out.finding_count}',
        )
        return out

    @router.get('/tasks/{task_id}/shares', response_model=list[ShareListItemOut])
    def list_task_shares(
        task_id: int,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """列出当前任务尚未撤销的分享记录（绝不含提取码明文或哈希）。"""
        session = session_factory()
        try:
            task = session.query(ReviewTask).filter_by(id=task_id).first()
            if task is None:
                raise HTTPException(status_code=404, detail=f'未找到审查任务（task_id={task_id}）')

            _assert_task_tenant_access(task, user_payload, '无权查看其他部门任务的分享记录')

            active_finding_ids = {
                f.id
                for f in session.query(ReviewFinding).filter_by(task_id=task_id).all()
                if (f.status or 'active') != 'suppressed'
            }
            shares = (
                session.query(ReportShare)
                .filter(ReportShare.task_id == task_id, ReportShare.revoked.is_(False))
                .order_by(ReportShare.created_at.desc(), ReportShare.id.desc())
                .all()
            )
            now = datetime.now()
            items: list[ShareListItemOut] = []
            for s in shares:
                if s.selected_finding_ids is None:
                    cnt = len(active_finding_ids)
                else:
                    cnt = sum(1 for fid in s.selected_finding_ids if fid in active_finding_ids)
                items.append(
                    ShareListItemOut(
                        id=s.id,
                        token=s.token,
                        share_path=f'/share/{s.token}',
                        title=s.title,
                        domain_filter=s.domain_filter,
                        has_access_code=bool(s.access_code_hash),
                        is_expired=bool(s.expires_at <= now),
                        finding_count=cnt,
                        view_count=int(s.view_count or 0),
                        expires_at=s.expires_at.isoformat(timespec='seconds'),
                        created_at=s.created_at.isoformat(timespec='seconds'),
                    )
                )
            return items
        finally:
            session.close()

    def _revoke_share_impl(share_id: int, user_payload: Optional[dict]) -> dict:
        session = session_factory()
        try:
            share = session.query(ReportShare).filter_by(id=share_id).first()
            if share is None:
                raise HTTPException(status_code=404, detail=f'未找到分享记录（share_id={share_id}）')

            if user_payload is not None:
                role = str(user_payload.get('role') or '')
                user_tid = user_payload.get('tenant_id')
                if role != 'admin' and (user_tid is None or int(user_tid) != int(share.tenant_id)):
                    raise HTTPException(status_code=403, detail='无权撤销其他部门的分享链接')

            share.revoked = True
            task_id = share.task_id
            share_tenant_id = share.tenant_id
            session.commit()
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'撤销分享链接失败：{exc}') from exc
        finally:
            session.close()

        auth_mod.record_audit(
            session_factory,
            user_name=str((user_payload or {}).get('sub') or 'anonymous'),
            role=str((user_payload or {}).get('role') or 'anonymous'),
            tenant_id=share_tenant_id,
            action='revoke_share',
            target=f'share:{share_id}',
            detail=f'task_id={task_id}',
        )
        return {'ok': True, 'share_id': share_id, 'revoked': True}

    @router.post('/shares/{share_id}/revoke')
    def revoke_share(
        share_id: int,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """一键撤销分享链接。"""
        return _revoke_share_impl(share_id, user_payload)

    @router.delete('/shares/{share_id}')
    def delete_share(
        share_id: int,
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
    ):
        """撤销分享链接（DELETE 语义兼容入口）。"""
        return _revoke_share_impl(share_id, user_payload)

    @router.get('/shares/{token}', response_model=SharePublicDetailOut)
    def get_public_share(
        token: str,
        request: Request,
        x_share_code: Optional[str] = Header(None, alias='X-Share-Code'),
    ):
        """严格公开只读端点（不挂载 get_optional_user）：供销售/售前免登录查看脱敏风险清单。"""
        session = session_factory()
        try:
            share = session.query(ReportShare).filter_by(token=token).first()
            if share is None:
                raise HTTPException(status_code=404, detail='分享链接不存在或地址有误')
            if bool(share.revoked):
                raise HTTPException(status_code=410, detail='该分享链接已被发起人撤销')
            if share.expires_at <= datetime.now():
                raise HTTPException(status_code=410, detail='该分享链接已过期，请联系商务或法务重新分享')

            if share.access_code_hash:
                throttle_key = f'{token}:{_resolve_client_ip(request)}'
                throttle_mod.check_share_locked(throttle_key)
                code = (x_share_code or '').strip()
                if not code:
                    return JSONResponse(
                        status_code=403,
                        content={
                            'detail': '请输入访问提取码',
                            'need_access_code': True,
                            'code_error': False,
                        },
                    )
                if not auth_mod.verify_password(code, share.access_code_hash):
                    throttle_mod.record_share_failure(throttle_key)
                    return JSONResponse(
                        status_code=403,
                        content={
                            'detail': '提取码错误，请重新输入',
                            'need_access_code': True,
                            'code_error': True,
                        },
                    )
                throttle_mod.record_share_success(throttle_key)

            task = session.query(ReviewTask).filter_by(id=share.task_id).first()
            if task is None:
                raise HTTPException(status_code=404, detail='关联的审查任务已不存在')

            share.view_count = int(share.view_count or 0) + 1
            session.commit()

            all_rows = session.query(ReviewFinding).filter_by(task_id=task.id).all()
            selected_set = set(share.selected_finding_ids) if share.selected_finding_ids is not None else None
            filtered_rows = [
                f
                for f in all_rows
                if (f.status or 'active') != 'suppressed'
                and (selected_set is None or f.id in selected_set)
            ]
            sorted_rows = _sort_findings(filtered_rows)

            high_count = sum(1 for r in sorted_rows if (r.severity or '').lower() == 'high')
            medium_count = sum(1 for r in sorted_rows if (r.severity or '').lower() == 'medium')
            low_count = sum(1 for r in sorted_rows if (r.severity or '').lower() == 'low')

            finding_dtos = [
                SharePublicFindingOut(
                    id=r.id,
                    severity=str(r.severity or 'low'),
                    category=str(r.category or ''),
                    domain=classify_finding_domain(r.rule_id, r.category, r.rule_name, r.message),
                    status=str(r.status or 'active'),
                    clause_no=str(r.clause_no or ''),
                    rule_name=str(r.rule_name or ''),
                    quote=str(r.quote or ''),
                    message=str(r.message or ''),
                    suggestion=str(r.suggestion or ''),
                    legal_basis=str(r.legal_basis or ''),
                )
                for r in sorted_rows
            ]

            return SharePublicDetailOut(
                title=share.title,
                our_side=_extract_our_side(task),
                created_at=share.created_at.isoformat(timespec='seconds'),
                expires_at=share.expires_at.isoformat(timespec='seconds'),
                domain_filter=share.domain_filter,
                high_count=high_count,
                medium_count=medium_count,
                low_count=low_count,
                findings=finding_dtos,
            )
        except HTTPException:
            session.rollback()
            raise
        except Exception as exc:
            session.rollback()
            raise HTTPException(status_code=500, detail=f'读取分享内容失败：{exc}') from exc
        finally:
            session.close()

    return router
