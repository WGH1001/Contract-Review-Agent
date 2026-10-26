# -*- coding: utf-8 -*-
"""T23 · 审计日志查询路由：GET /api/audit/logs（管理员专属）。

数据源：audit_logs 表（T19 建；写入口 = 各端点 record_audit + main.py
审计 middleware 对 POST/PUT/DELETE /api/* 自动埋点）。
"""
from datetime import datetime
import csv
import io
from typing import Optional
from urllib.parse import quote as url_quote

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from backend import auth as auth_mod
from backend.models import AuditLog
from backend.schemas import AuditLogOut

_CSV_FORMULA_PREFIXES = ('=', '+', '-', '@')


def _sanitize_csv_cell(val) -> str:
    """CSV 公式注入防护：单元格值以 = + - @ 开头时前置制表符 \\t。"""
    if val is None:
        return ''
    text = str(val)
    if text and (text[0] in _CSV_FORMULA_PREFIXES or text.lstrip()[:1] in _CSV_FORMULA_PREFIXES):
        return '\t' + text
    return text


def _format_csv_line(cells: list) -> str:
    """将单行单元格列表序列化为标准 CRLF CSV 行字符串。"""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator='\r\n')
    writer.writerow([_sanitize_csv_cell(c) for c in cells])
    return buf.getvalue()


def _parse_iso_date_bound(raw: Optional[str], is_end: bool = False) -> Optional[datetime]:
    """解析 YYYY-MM-DD 或 ISO 时间字符串为 naive datetime；格式非法抛 422。"""
    if raw is None or not str(raw).strip():
        return None
    s = str(raw).strip()
    try:
        if len(s) == 10 and s[4] == '-' and s[7] == '-':
            dt = datetime.fromisoformat(s)
            if is_end:
                dt = dt.replace(hour=23, minute=59, second=59, microsecond=999999)
            return dt
        if s.endswith('Z') or s.endswith('z'):
            s = s[:-1]
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is not None:
            dt = dt.replace(tzinfo=None)
        return dt
    except ValueError as exc:
        raise HTTPException(
            status_code=422,
            detail=f"日期筛选参数格式非法（请使用 YYYY-MM-DD 或 ISO 时间格式）：{raw}",
        ) from exc


def create_audit_router(session_factory) -> APIRouter:
    """构建审计查询路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/audit', tags=['audit'])

    def _log_to_out(row: AuditLog) -> AuditLogOut:
        created_iso = (
            row.created_at.isoformat()
            if getattr(row, 'created_at', None) is not None
            else None
        )
        return AuditLogOut(
            id=row.id,
            user_name=row.user_name,
            role=row.role,
            tenant_id=row.tenant_id,
            action=row.action,
            target=row.target,
            detail=row.detail,
            created_at=created_iso,
        )

    @router.get('/logs')
    def list_audit_logs(user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
                        user_name: str = None, action: str = None,
                        tenant_id: int = None, page: int = 1, page_size: int = 20):
        """审计日志分页查询（管理员专属）：

        规格:
            1. auth_mod.require_admin(user_payload) 守卫（401/403）；
            2. user_name/action 精确过滤、tenant_id 过滤、id 倒序、
               page/page_size 分页（page_size<=100 非法 422）；
            3. 返回 {'total': int, 'items': [AuditLogOut,...]}
               （created_at 转 ISO 字符串）。
        """
        auth_mod.require_admin(user_payload)

        if page < 1 or page_size < 1 or page_size > 100:
            raise HTTPException(
                status_code=422,
                detail='分页参数非法：要求 page >= 1 且 1 <= page_size <= 100',
            )

        session = session_factory()
        try:
            query = session.query(AuditLog)
            if user_name is not None and user_name.strip():
                query = query.filter(AuditLog.user_name == user_name.strip())
            if action is not None and action.strip():
                query = query.filter(AuditLog.action == action.strip())
            if tenant_id is not None:
                query = query.filter(AuditLog.tenant_id == tenant_id)

            total = query.count()
            offset = (page - 1) * page_size
            rows = (
                query.order_by(AuditLog.id.desc())
                .offset(offset)
                .limit(page_size)
                .all()
            )
            return {
                'total': total,
                'items': [_log_to_out(r) for r in rows],
            }
        finally:
            session.close()

    @router.get('/export.csv')
    def export_audit_logs_csv(
        user_payload: Optional[dict] = Depends(auth_mod.get_optional_user),
        user_name: str = None,
        action: str = None,
        tenant_id: int = None,
        date_from: str = None,
        date_to: str = None,
    ):
        """T56 审计日志流式 CSV 导出（管理员专属）：

        规格:
            1. auth_mod.require_admin(user_payload) 守卫（未登录 401 / 非管理员 403）；
            2. 复用 user_name / action / tenant_id 过滤维度，并支持 date_from / date_to
               起止时间范围过滤；
            3. CSV 列与列表页字段一致（ID/时间/用户/角色/租户/动作/目标/详情）；
            4. utf-8-sig（带 BOM）编码，保证 Excel 直接打开中文不乱码；
            5. 公式注入防护：单元格值以 = + - @ 开头时前置制表符 \\t；
            6. 流式逐行 yield 生成，避免大表一次性全量载入内存。
        """
        auth_mod.require_admin(user_payload)

        dt_from = _parse_iso_date_bound(date_from, is_end=False)
        dt_to = _parse_iso_date_bound(date_to, is_end=True)
        if dt_from is not None and dt_to is not None and dt_from > dt_to:
            raise HTTPException(
                status_code=422,
                detail='起始日期 date_from 不能晚于结束日期 date_to',
            )

        def _stream_csv_rows():
            session = session_factory()
            try:
                query = session.query(AuditLog)
                if user_name is not None and user_name.strip():
                    query = query.filter(AuditLog.user_name == user_name.strip())
                if action is not None and action.strip():
                    query = query.filter(AuditLog.action == action.strip())
                if tenant_id is not None:
                    query = query.filter(AuditLog.tenant_id == tenant_id)
                if dt_from is not None:
                    query = query.filter(AuditLog.created_at >= dt_from)
                if dt_to is not None:
                    query = query.filter(AuditLog.created_at <= dt_to)

                header_line = _format_csv_line([
                    'ID', '时间', '用户', '角色', '租户', '动作', '目标', '详情',
                ])
                yield header_line.encode('utf-8-sig')

                for row in query.order_by(AuditLog.id.desc()).yield_per(200):
                    created_iso = (
                        row.created_at.isoformat()
                        if getattr(row, 'created_at', None) is not None
                        else ''
                    )
                    line = _format_csv_line([
                        row.id,
                        created_iso,
                        row.user_name or '',
                        row.role or '',
                        row.tenant_id if row.tenant_id is not None else '',
                        row.action or '',
                        row.target or '',
                        row.detail or '',
                    ])
                    yield line.encode('utf-8')
            finally:
                session.close()

        ts_str = datetime.now().strftime('%Y%m%d_%H%M%S')
        ascii_name = f"audit_logs_{ts_str}.csv"
        cn_name = f"审计日志_{ts_str}.csv"
        encoded_cn = url_quote(cn_name, safe='')
        content_disp = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded_cn}"

        return StreamingResponse(
            _stream_csv_rows(),
            media_type='text/csv; charset=utf-8',
            headers={'Content-Disposition': content_disp},
        )

    return router