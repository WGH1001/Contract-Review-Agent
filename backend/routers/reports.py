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
import io
from pathlib import Path
from urllib.parse import quote as url_quote

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse

from backend.database import get_session_factory
from backend.models import ReviewFinding, ReviewTask
from backend.pathing import resolve_task_file_path
from core.interfaces import Finding, ReviewResult
from core.redline import inject_pdf_highlights, inject_word_comments
from core.report import report_bytes

_ROUTER_ROOT = Path(__file__).resolve().parent.parent.parent
_SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}

_DOCX_MIME = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
_PDF_MIME = 'application/pdf'
_CSV_MIME = 'text/csv; charset=utf-8'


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
        return ReviewResult(
            findings=rebuilt_findings,
            clauses=[],
            stats=stats,
            trace=[],
        )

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
    def export_report_docx(task_id: int):
        """独立审查报告 Word：report_bytes(result) → StreamingResponse。"""
        session = session_factory()
        try:
            task = _load_task_or_404(session, task_id)
            finding_rows = list(task.findings or [])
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
    def export_redline(task_id: int):
        """原合同批注副本（Redline）。"""
        session = session_factory()
        try:
            task = _load_task_or_404(session, task_id)
            finding_rows = list(task.findings or [])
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
    def export_findings_csv(task_id: int):
        """风险明细 CSV（Excel 友好，utf-8-sig 带 BOM）。"""
        session = session_factory()
        try:
            task = _load_task_or_404(session, task_id)
            finding_rows = list(task.findings or [])
            raw_file_name = task.file_name or '合同'
            sorted_rows = sorted(
                finding_rows,
                key=lambda r: (
                    _SEVERITY_RANK.get(r.severity or 'low', 3),
                    int(r.pos if r.pos is not None else -1),
                    r.id or 0,
                ),
            )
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
        writer.writerow([
            '序号', '等级', '条款', '规则ID', '规则名称',
            '风险点', '修改建议', '法律依据', '状态',
        ])
        for row in csv_records:
            writer.writerow(row)

        csv_bytes = text_buf.getvalue().encode('utf-8-sig')
        stem = Path(raw_file_name).stem or raw_file_name
        download_name = f"风险明细_{stem}.csv"

        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type=_CSV_MIME,
            headers={'Content-Disposition': _make_content_disposition(download_name)},
        )

    return router