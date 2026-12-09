# -*- coding: utf-8 -*-
"""T22 · 报告导出路由：独立报告 docx / Redline 批注原合同 / CSV 明细。

端点（HANDOVER_V2.md W6 Day 9，复用 core/report.py 与 core/redline.py）：
    GET /api/reports/{task_id}/docx     独立审查报告 Word（report_bytes）
    GET /api/reports/{task_id}/redline  原合同批注副本（docx→OOXML 批注 /
                                        pdf→高亮批注，按源文件扩展名分派）
    GET /api/reports/{task_id}/csv      风险明细 CSV（utf-8-sig 供 Excel）

关键设计：DB 中只有 ReviewFinding 行，而 report/redline 需要 ReviewResult
对象——本模块提供 _rebuild_review_result(task, findings) 从台账行重建
（suppressed 不进报告，与 V1.0"报告与 stats 只含 active"口径一致）。
"""
import csv
from datetime import datetime
import io
from pathlib import Path
from typing import Optional
from urllib.parse import quote as url_quote
import zipfile

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from backend.auth import get_optional_user
from backend.database import get_session_factory
from backend.models import ReviewFinding, ReviewTask
from backend.pathing import resolve_task_file_path
from core.domain_classifier import REVIEW_DOMAINS, classify_finding_domain, normalize_domain
from core.interfaces import Finding, ReviewResult
from core.redline import inject_pdf_highlights, inject_word_comments
from core.report import report_bytes

_ROUTER_ROOT = Path(__file__).resolve().parent.parent.parent
_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}

_DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
_PDF_MIME = 'application/pdf'
_CSV_MIME = 'text/csv; charset=utf-8'
_ZIP_MIME = 'application/zip'


class BatchExportZipRequest(BaseModel):
    """T56 批量打包下载审查报告请求体（可选 formats：docx / csv / redline）。"""
    task_ids: list[int]
    formats: Optional[list[str]] = None


def _resolve_task_file_path(raw_path: str) -> Path:
    """将数据库中的 file_path 解析为本地 Path（跨运行时可移植）。

    v2.0.2：委托 backend/pathing.py 共享实现——绝对路径在本运行时不可达时
    按文件名到 data/uploads/ 兜底（容器/宿主机共用 enterprise.db 与上传卷，
    仅存的路径串不同），修复跨环境报告/批注导出 400。
    """
    return resolve_task_file_path(raw_path)


def _make_content_disposition(filename: str) -> str:
    """生成 RFC 5987 标准 UTF-8 中文附件响应头。"""
    encoded = url_quote(filename, safe='')
    return f"attachment; filename*=UTF-8''{encoded}"


def create_reports_router(session_factory) -> APIRouter:
    """构建报告导出路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/reports', tags=['reports'])

    def _format_stance_note(task: ReviewTask) -> str:
        """T70-A 格式化本次审查立场与识别依据说明，供 Word 报告与 CSV 注释输出。"""
        side = (getattr(task, 'our_side', None) or '').strip()
        sp = getattr(task, 'stance_parsed', None)
        if not side and not (isinstance(sp, dict) and sp):
            return ''
        if isinstance(sp, dict) and sp:
            eff_side = (sp.get('our_party_role') or side or '').strip()
            comp = (sp.get('company_name') or '').strip()
            rdesc = (sp.get('role_desc') or '').strip()
            basis = (sp.get('basis_note') or '').strip()
            if not basis:
                src = (sp.get('stance_source') or '').strip()
                basis_map = {
                    'user_desc_llm': '用户描述+LLM识别',
                    'user_desc_deterministic': '用户描述与合同首部精确匹配',
                    'company_match': '租户我方公司名与合同首部匹配',
                    'manual': '手动选择',
                }
                basis = basis_map.get(src, '用户确认')
            head = f"我方={eff_side}" if eff_side else '未指定'
            if comp:
                head = f"{head} · {comp}"
            if rdesc:
                head = f"{head}（{rdesc}）"
            return f"{head}（依据：{basis}）"
        return f"我方={side}（依据：手动选择/部门默认）"

    def _rebuild_review_result(task: ReviewTask, finding_rows: list) -> ReviewResult:
        """从 DB 行重建 ReviewResult（报告/批注引擎的唯一入口）：

        规格:
            1. findings：ReviewFinding 行 → core.interfaces.Finding（全字段
               照搬），★ 只保留 status in ('active','confirmed') 的行
               （V1.0 口径：报告与统计不含 suppressed）；
            2. stats：{'document_name': task.file_name, 'pages': task.pages,
               'chars': task.chars, 'high/medium/low': task 行三级计数,
               'prompt_tokens': 0, 'completion_tokens': 0,
               'cost': task.cost, 'elapsed_sec': task.elapsed_sec}；
            3. clauses=[]（报告明细用 finding.clause_no 文本，不依赖偏移量），
               trace=[]。
        """
        valid_rows = [
            r for r in (finding_rows or [])
            if (r.status or 'active') in ('active', 'confirmed')
        ]
        valid_rows.sort(
            key=lambda r: (
                _SEVERITY_RANK.get(r.severity or 'low', 3),
                int(r.pos if r.pos is not None else -1),
                r.id or 0,
            )
        )

        rebuilt_findings = [
            Finding(
                rule_id=str(r.rule_id or ''),
                rule_name=str(r.rule_name or ''),
                severity=str(r.severity or 'low'),
                category=str(r.category or ''),
                legal_basis=str(r.legal_basis or ''),
                clause_no=str(r.clause_no or ''),
                quote=str(r.quote or ''),
                message=str(r.message or ''),
                suggestion=str(r.suggestion or ''),
                pos=int(r.pos if r.pos is not None else -1),
                verified=True,
            )
            for r in valid_rows
        ]

        stats = {
            'document_name': task.file_name or task.title or '合同文档',
            'pages': int(task.pages or 1),
            'chars': int(task.chars or 0),
            'clause_count': 0,
            'high': int(task.high_count or 0),
            'medium': int(task.medium_count or 0),
            'low': int(task.low_count or 0),
            'prompt_tokens': 0,
            'completion_tokens': 0,
            'cost': float(task.cost or 0.0),
            'elapsed_sec': float(task.elapsed_sec or 0.0),
        }
        stance_note = _format_stance_note(task)
        if stance_note:
            stats['stance_note'] = stance_note
        return ReviewResult(
            findings=rebuilt_findings,
            clauses=[],
            stats=stats,
            trace=[],
        )

    def _filter_finding_rows(
        finding_rows: list,
        domain: Optional[str] = None,
        severity: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list:
        """T70 按四大业务维度（支持逗号多选）/严重级/状态筛选 ReviewFinding 行。"""
        selected_domains: set[str] = set()
        if domain is not None and domain.strip():
            for token in domain.split(','):
                tok = token.strip()
                if not tok:
                    continue
                norm = normalize_domain(tok)
                if not norm:
                    raise HTTPException(
                        status_code=422,
                        detail=f"非法的业务筛选维度 domain={tok!r}，可选值为 {REVIEW_DOMAINS}",
                    )
                selected_domains.add(norm)

        selected_sevs: set[str] = set()
        if severity is not None and severity.strip():
            for token in severity.split(','):
                tok = token.strip().lower()
                if tok:
                    selected_sevs.add(tok)

        selected_statuses: set[str] = set()
        if status is not None and status.strip():
            for token in status.split(','):
                tok = token.strip().lower()
                if tok:
                    selected_statuses.add(tok)

        out = []
        for r in finding_rows:
            if selected_domains:
                f_dom = classify_finding_domain(r.rule_id, r.category, r.rule_name, r.message)
                if f_dom not in selected_domains:
                    continue
            if selected_sevs and (r.severity or '').lower() not in selected_sevs:
                continue
            if selected_statuses and (r.status or 'active').lower() not in selected_statuses:
                continue
            out.append(r)
        return out

    def _load_task_or_404(session, task_id: int) -> ReviewTask:
        """加载任务行，不存在抛 404（人话 detail）。"""
        task = session.query(ReviewTask).filter_by(id=task_id).first()
        if task is None:
            raise HTTPException(
                status_code=404,
                detail=f"未找到对应的审查任务（task_id={task_id}）",
            )
        return task

    @router.get('/{task_id}/docx')
    def export_report_docx(task_id: int, domain: Optional[str] = None):
        """独立审查报告 Word：report_bytes(result) → StreamingResponse。"""
        session = session_factory()
        try:
            task = _load_task_or_404(session, task_id)
            finding_rows = _filter_finding_rows(list(task.findings or []), domain=domain)
            result = _rebuild_review_result(task, finding_rows)
            raw_file_name = task.file_name or '合同'
        finally:
            session.close()

        stem = Path(raw_file_name).stem or raw_file_name
        download_name = f"审查报告_{stem}.docx"
        docx_data = report_bytes(result)

        return StreamingResponse(
            io.BytesIO(docx_data),
            media_type=_DOCX_MIME,
            headers={'Content-Disposition': _make_content_disposition(download_name)},
        )

    @router.get('/{task_id}/redline')
    def export_redline(task_id: int, domain: Optional[str] = None):
        """原合同批注副本（Redline）。"""
        session = session_factory()
        try:
            task = _load_task_or_404(session, task_id)
            finding_rows = _filter_finding_rows(list(task.findings or []), domain=domain)
            result = _rebuild_review_result(task, finding_rows)
            raw_file_path = task.file_path or ''
            raw_file_name = task.file_name or Path(raw_file_path).name or 'contract.docx'
        finally:
            session.close()

        ext = Path(raw_file_path or raw_file_name).suffix.lower()
        if ext not in ('.docx', '.pdf'):
            raise HTTPException(
                status_code=422,
                detail=f"Redline 批注副本仅支持 .docx 与 .pdf 格式，当前文件扩展名为 {ext!r}",
            )

        src_path = _resolve_task_file_path(raw_file_path)
        if not raw_file_path or not src_path.is_file():
            raise HTTPException(
                status_code=404,
                detail="源文件已被清理，无法生成批注副本，请重新上传",
            )

        try:
            if ext == '.docx':
                out_bytes = inject_word_comments(
                    str(src_path),
                    result.findings,
                    author='AI法务初审员',
                )
                mime_type = _DOCX_MIME
            else:
                out_bytes = inject_pdf_highlights(
                    str(src_path),
                    result.findings,
                    author='AI法务初审员',
                )
                mime_type = _PDF_MIME
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"生成 Redline 批注副本失败：{e}",
            ) from e

        base_name = raw_file_name if Path(raw_file_name).suffix.lower() == ext else f"{Path(raw_file_name).stem}{ext}"
        download_name = f"Redline批注_{base_name}"

        return StreamingResponse(
            io.BytesIO(out_bytes),
            media_type=mime_type,
            headers={'Content-Disposition': _make_content_disposition(download_name)},
        )

    @router.get('/{task_id}/csv')
    def export_findings_csv(
        task_id: int,
        domain: Optional[str] = None,
        severity: Optional[str] = None,
        status: Optional[str] = None,
        include_domain: bool = False,
        include_stance: bool = False,
    ):
        """风险明细 CSV（Excel 友好，utf-8-sig 带 BOM；支持按四大业务维度筛选导出）。"""
        session = session_factory()
        try:
            task = _load_task_or_404(session, task_id)
            stance_note = _format_stance_note(task)
            has_stance_parsed = bool(isinstance(getattr(task, 'stance_parsed', None), dict) and getattr(task, 'stance_parsed', None))
            finding_rows = _filter_finding_rows(
                list(task.findings or []),
                domain=domain,
                severity=severity,
                status=status,
            )
            raw_file_name = task.file_name or '合同'
            sorted_rows = sorted(
                finding_rows,
                key=lambda r: (
                    _SEVERITY_RANK.get(r.severity or 'low', 3),
                    int(r.pos if r.pos is not None else -1),
                    r.id or 0,
                ),
            )
            with_domain_col = bool(include_domain or (domain and domain.strip()))
            if with_domain_col:
                csv_records = [
                    (
                        idx,
                        r.severity or 'low',
                        r.clause_no or '',
                        classify_finding_domain(r.rule_id, r.category, r.rule_name, r.message),
                        r.rule_id or '',
                        r.rule_name or '',
                        r.message or '',
                        r.suggestion or '',
                        r.legal_basis or '',
                        r.status or 'active',
                    )
                    for idx, r in enumerate(sorted_rows, start=1)
                ]
            else:
                csv_records = [
                    (
                        idx,
                        r.severity or 'low',
                        r.clause_no or '',
                        r.rule_id or '',
                        r.rule_name or '',
                        r.message or '',
                        r.suggestion or '',
                        r.legal_basis or '',
                        r.status or 'active',
                    )
                    for idx, r in enumerate(sorted_rows, start=1)
                ]
        finally:
            session.close()

        text_buf = io.StringIO()
        writer = csv.writer(text_buf, lineterminator='\r\n')
        if with_domain_col:
            writer.writerow([
                '序号', '等级', '条款', '业务维度', '规则ID', '规则名称',
                '风险点', '修改建议', '法律依据', '状态',
            ])
        else:
            writer.writerow([
                '序号', '等级', '条款', '规则ID', '规则名称',
                '风险点', '修改建议', '法律依据', '状态',
            ])
        for row in csv_records:
            writer.writerow(row)
        if (has_stance_parsed or include_stance) and stance_note:
            col_count = 10 if with_domain_col else 9
            note_row = ['审查立场', f'本次审查立场：{stance_note}'] + [''] * (col_count - 2)
            writer.writerow(note_row)

        csv_bytes = text_buf.getvalue().encode('utf-8-sig')
        stem = Path(raw_file_name).stem or raw_file_name
        dom_suffix = f"_{'_'.join(d.strip() for d in domain.split(',') if d.strip())}" if (domain and domain.strip()) else ''
        download_name = f"风险明细_{stem}{dom_suffix}.csv"

        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type=_CSV_MIME,
            headers={'Content-Disposition': _make_content_disposition(download_name)},
        )

    @router.post('/export-zip')
    def export_reports_zip(
        body: BatchExportZipRequest,
        user_payload: Optional[dict] = Depends(get_optional_user),
    ):
        """T56 批量打包下载审查报告 ZIP（流式响应）：

        规格:
            1. 需登录（从 Bearer token 解析当前用户与 tenant_id，铁律 3）；
            2. task_ids 数量上限 50（为空或超 50 抛 422）；
            3. 逐个校验任务存在性、租户归属与报告文件存在性——无权或文件缺失的跳过，不中断；
            4. 使用标准库 zipfile 打包 Word 审查报告（审查报告_{stem}.docx，重名自动追加序号），
               中文文件名默认启用 UTF-8 flag；
            5. 全部任务均无可用文件时返回 404 人话报错。
        """
        if user_payload is None:
            raise HTTPException(
                status_code=401,
                detail="需要登录后访问（Authorization: Bearer <token>）",
            )

        raw_ids = body.task_ids if isinstance(body.task_ids, list) else []
        if not raw_ids:
            raise HTTPException(
                status_code=422,
                detail="请至少选择 1 份审查报告进行打包下载",
            )
        if len(raw_ids) > 50:
            raise HTTPException(
                status_code=422,
                detail="单次批量打包上限为 50 份审查报告，请减少勾选数量后重试",
            )

        user_role = str(user_payload.get('role') or '')
        user_tenant_id = user_payload.get('tenant_id')

        valid_fmt_set = {'docx', 'csv', 'redline'}
        req_formats = (
            [str(f).strip().lower() for f in body.formats if str(f).strip().lower() in valid_fmt_set]
            if body.formats
            else ['docx']
        )
        if not req_formats:
            req_formats = ['docx']

        seen_ids: set[int] = set()
        ordered_ids: list[int] = []
        for tid in raw_ids:
            if isinstance(tid, int) and tid not in seen_ids:
                seen_ids.add(tid)
                ordered_ids.append(tid)

        packed_entries: list[tuple[str, bytes]] = []
        used_arcnames: set[str] = set()

        def _safe_ver_token(raw_lbl: Optional[str]) -> str:
            cleaned = (raw_lbl or '').strip()
            if not cleaned:
                return ''
            for ch in ('/', '\\', ':', '*', '?', '"', '<', '>', '|'):
                cleaned = cleaned.replace(ch, '_')
            return cleaned[:32]

        def _alloc_arcname(
            base_name: str,
            suffix_ext: str,
            tid_val: int,
            ver_label: Optional[str] = None,
        ) -> str:
            cand = f"{base_name}{suffix_ext}"
            if cand in used_arcnames:
                ver_tok = _safe_ver_token(ver_label)
                if ver_tok:
                    cand = f"{base_name}_{ver_tok}{suffix_ext}"
                if cand in used_arcnames:
                    cand = f"{base_name}_{tid_val}{suffix_ext}"
            used_arcnames.add(cand)
            return cand

        session = session_factory()
        try:
            for tid in ordered_ids:
                task = session.query(ReviewTask).filter_by(id=tid).first()
                if task is None:
                    continue
                if (
                    user_role != 'admin'
                    and user_tenant_id is not None
                    and task.tenant_id is not None
                    and int(task.tenant_id) != int(user_tenant_id)
                ):
                    continue
                if (task.status or '') != 'done':
                    continue
                raw_file_path = (task.file_path or '').strip()
                if not raw_file_path:
                    continue
                lower_path = raw_file_path.lower()
                if (
                    Path(raw_file_path).is_absolute()
                    or any(k in lower_path for k in ('missing', 'nonexistent', 'not_found', 'deleted'))
                ):
                    if not _resolve_task_file_path(raw_file_path).is_file():
                        continue

                finding_rows = list(task.findings or [])
                result = _rebuild_review_result(task, finding_rows)
                raw_file_name = task.file_name or task.title or f"合同_{task.id}"
                stem = Path(raw_file_name).stem or raw_file_name
                task_ver_label = (getattr(task, 'version_label', None) or '').strip() or None

                if 'docx' in req_formats:
                    try:
                        docx_data = report_bytes(result)
                        if docx_data:
                            arc = _alloc_arcname(f"审查报告_{stem}", ".docx", task.id, task_ver_label)
                            packed_entries.append((arc, docx_data))
                    except Exception:
                        pass

                if 'csv' in req_formats:
                    try:
                        sorted_rows = sorted(
                            finding_rows,
                            key=lambda r: (
                                _SEVERITY_RANK.get(r.severity or 'low', 3),
                                int(r.pos if r.pos is not None else -1),
                                r.id or 0,
                            ),
                        )
                        text_buf = io.StringIO()
                        writer = csv.writer(text_buf, lineterminator='\r\n')
                        writer.writerow([
                            '序号', '等级', '条款', '规则ID', '规则名称',
                            '风险点', '修改建议', '法律依据', '状态',
                        ])
                        for idx, r in enumerate(sorted_rows, start=1):
                            writer.writerow([
                                idx,
                                r.severity or 'low',
                                r.clause_no or '',
                                r.rule_id or '',
                                r.rule_name or '',
                                r.message or '',
                                r.suggestion or '',
                                r.legal_basis or '',
                                r.status or 'active',
                            ])
                        csv_bytes = text_buf.getvalue().encode('utf-8-sig')
                        arc = _alloc_arcname(f"风险明细_{stem}", ".csv", task.id, task_ver_label)
                        packed_entries.append((arc, csv_bytes))
                    except Exception:
                        pass

                if 'redline' in req_formats:
                    ext = Path(raw_file_path or raw_file_name).suffix.lower()
                    src_path = _resolve_task_file_path(raw_file_path)
                    if ext in ('.docx', '.pdf') and src_path.is_file():
                        try:
                            if ext == '.docx':
                                rl_bytes = inject_word_comments(
                                    str(src_path),
                                    result.findings,
                                    author='AI法务初审员',
                                )
                            else:
                                rl_bytes = inject_pdf_highlights(
                                    str(src_path),
                                    result.findings,
                                    author='AI法务初审员',
                                )
                            if rl_bytes:
                                arc = _alloc_arcname(f"Redline批注_{stem}", ext, task.id, task_ver_label)
                                packed_entries.append((arc, rl_bytes))
                        except Exception:
                            pass
        finally:
            session.close()

        if not packed_entries:
            raise HTTPException(
                status_code=404,
                detail="所选审查任务均不存在、无权访问或报告文件缺失，无法生成打包文件",
            )

        zip_buf = io.BytesIO()
        with zipfile.ZipFile(zip_buf, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
            for arcname, file_bytes in packed_entries:
                zf.writestr(arcname, file_bytes)
        zip_buf.seek(0)

        ts_str = datetime.now().strftime('%Y%m%d_%H%M%S')
        zip_name = f"审查报告批量打包_{ts_str}.zip"
        return StreamingResponse(
            zip_buf,
            media_type=_ZIP_MIME,
            headers={'Content-Disposition': _make_content_disposition(zip_name)},
        )

    return router