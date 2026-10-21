# -*- coding: utf-8 -*-
"""T21 · 大盘统计路由：GET /api/dashboard/stats（工作台大盘数据源）。"""
from fastapi import APIRouter

from backend.models import ReviewFinding, ReviewTask, Tenant
from backend import cache as cache_mod

_MANUAL_REVIEW_MIN_PER_PAGE = 8.0


def create_dashboard_router(session_factory) -> APIRouter:
    """构建大盘路由（依赖注入版）。"""
    router = APIRouter(prefix='/api/dashboard', tags=['dashboard'])

    @router.get('/stats')
    def dashboard_stats(tenant_id: int = None):
        """工作台大盘统计（全部数字实时从 DB 聚合，不用缓存）。"""
        session = session_factory()
        try:
            # T41：按租户维度 60s TTL 缓存（仅 REDIS_URL 配置且连通时生效）
            cache_key = ('dashboard:stats:all' if tenant_id is None
                         else f'dashboard:stats:{tenant_id}')
            cached = cache_mod.cache_get(cache_key)
            if cached is not None:
                return cached
            task_query = session.query(ReviewTask)
            if tenant_id is not None:
                task_query = task_query.filter(ReviewTask.tenant_id == tenant_id)
            tasks = task_query.all()

            total_tasks = len(tasks)
            done_list = [t for t in tasks if t.status == 'done']
            failed_tasks = sum(1 for t in tasks if t.status == 'failed')
            running_tasks = sum(1 for t in tasks if t.status in ('running', 'confirming'))
            pending_tasks = sum(1 for t in tasks if t.status == 'pending')
            done_tasks = len(done_list)

            total_cost = round(sum(float(t.cost or 0.0) for t in done_list), 4)
            elapsed_vals = [float(t.elapsed_sec) for t in done_list if t.elapsed_sec is not None]
            avg_elapsed_sec = (
                round(sum(elapsed_vals) / len(elapsed_vals), 2)
                if elapsed_vals
                else 0.0
            )
            total_pages = sum(int(t.pages or 0) for t in done_list)

            # 查询对应任务集合下的全部 ReviewFinding
            task_ids = [t.id for t in tasks]
            if task_ids:
                findings = (
                    session.query(ReviewFinding)
                    .filter(ReviewFinding.task_id.in_(task_ids))
                    .all()
                )
            else:
                findings = []

            high_count = sum(1 for f in findings if f.severity == 'high')
            medium_count = sum(1 for f in findings if f.severity == 'medium')
            low_count = sum(1 for f in findings if f.severity == 'low')

            active_findings = sum(1 for f in findings if f.status == 'active')
            suppressed_findings = sum(1 for f in findings if f.status == 'suppressed')
            confirmed_findings = sum(1 for f in findings if f.status == 'confirmed')

            # 租户维度拆解明细（若指定了 tenant_id 则仅展示该租户，未指定则展示全部租户）
            tenant_query = session.query(Tenant)
            if tenant_id is not None:
                tenant_query = tenant_query.filter(Tenant.id == tenant_id)
            tenants = tenant_query.order_by(Tenant.id.asc()).all()

            tasks_by_tenant: dict[int, list[ReviewTask]] = {}
            for t in tasks:
                tasks_by_tenant.setdefault(t.tenant_id, []).append(t)

            tenant_breakdown = []
            for tn in tenants:
                t_list = tasks_by_tenant.get(tn.id, [])
                t_cost = round(
                    sum(float(x.cost or 0.0) for x in t_list if x.status == 'done'),
                    4,
                )
                tenant_breakdown.append({
                    'tenant_id': tn.id,
                    'name': tn.name,
                    'tasks': len(t_list),
                    'cost': t_cost,
                })

            # 人工 vs Agent 提效指标计算
            # agent_avg_sec_per_page: done 任务 elapsed_sec / pages 均值
            # saved_minutes: Σ(pages × (8.0 - agent_sec_per_page/60))，等价于 Σ(pages*8.0 - elapsed_sec/60)
            sec_per_page_list = []
            saved_min_total = 0.0
            for t in done_list:
                pages = int(t.pages or 0)
                el_sec = float(t.elapsed_sec or 0.0)
                if pages > 0:
                    sec_per_page = el_sec / pages
                    sec_per_page_list.append(sec_per_page)
                    saved_min_total += pages * (_MANUAL_REVIEW_MIN_PER_PAGE - (sec_per_page / 60.0))

            if sec_per_page_list:
                agent_avg_sec_per_page = round(
                    sum(sec_per_page_list) / len(sec_per_page_list), 2
                )
            else:
                agent_avg_sec_per_page = 0.0

            saved_minutes = round(max(0.0, saved_min_total), 1)

            stats = {
                'total_tasks': total_tasks,
                'done_tasks': done_tasks,
                'failed_tasks': failed_tasks,
                'running_tasks': running_tasks,
                'pending_tasks': pending_tasks,
                'total_cost': total_cost,
                'avg_elapsed_sec': avg_elapsed_sec,
                'total_pages': total_pages,
                'high_count': high_count,
                'medium_count': medium_count,
                'low_count': low_count,
                'active_findings': active_findings,
                'suppressed_findings': suppressed_findings,
                'confirmed_findings': confirmed_findings,
                'tenant_breakdown': tenant_breakdown,
                'efficiency': {
                    'agent_avg_sec_per_page': agent_avg_sec_per_page,
                    'manual_review_min_per_page': _MANUAL_REVIEW_MIN_PER_PAGE,
                    'saved_minutes': saved_minutes,
                },
            }
            # T41：写入缓存（60s TTL；状态变更/删除/反馈时主动失效）
            cache_mod.cache_set(cache_key, stats, ttl_seconds=60)
            return stats
        finally:
            session.close()

    return router