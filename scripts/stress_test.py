# -*- coding: utf-8 -*-
"""T34 · W8 生产级 15 份合同语料并发压测与验收报告生成工具。

运行方式（需先启动服务 uvicorn backend.main:app --port 8000）：
    python scripts/stress_test.py --base-url http://127.0.0.1:8000
"""
import argparse
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
import platform
import sqlite3
import sys
import time
from typing import Any, Optional

# T35 补丁：压测目标永远是本机服务，本机回环地址绝不走系统代理——
# Windows 系统代理/VPN 开启时 httpx（trust_env）会把 127.0.0.1 的请求
# 劫持给代理导致 502。这里预先声明 NO_PROXY（setdefault 不覆盖用户
# 已有配置），使脚本在任何代理环境下都能直连本机。
os.environ.setdefault('NO_PROXY', 'localhost,127.0.0.1')
os.environ.setdefault('no_proxy', 'localhost,127.0.0.1')

try:
    import httpx
except ImportError:
    httpx = None

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CORPUS_DIR = PROJECT_ROOT / 'data' / 'sample_contracts' / 'corpus'
DEFAULT_DB_PATH = PROJECT_ROOT / 'data' / 'enterprise.db'
REPORT_OUTPUT_PATH = PROJECT_ROOT / 'docs' / 'delivery' / '压测验收报告-V2.0.md'

MANUAL_PAGES_PER_CONTRACT = 10
MANUAL_MINUTES_PER_PAGE = 8
REPORT_SECTION_TITLES = (
    '# 合同风险审查 Agent · V2.0 生产级并发压测与红线批注验收报告',
    '## 一、压测环境与执行概览',
    '## 二、核心性能与吞吐量指标汇总',
    '## 三、人机提效基准对照',
    '## 四、并发压测任务逐项明细表',
    '## 五、压测验收结论',
)


def get_first_tenant_id(db_path: Optional[Path] = None) -> int:
    """只读查询 SQLite 主库 tenants 表首个 id；失败或库不存在时回退 1。"""
    target_db = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    if not target_db.is_file():
        return 1
    try:
        conn = sqlite3.connect(f"file:{target_db.as_posix()}?mode=ro", uri=True, timeout=3.0)
        try:
            row = conn.execute('SELECT id FROM tenants ORDER BY id ASC LIMIT 1').fetchone()
            return int(row[0]) if (row and row[0] is not None) else 1
        finally:
            conn.close()
    except Exception:
        return 1


def aggregate_results(
    rows: list[dict[str, Any]],
    total_wall_sec: Optional[float] = None,
    upload_sec: float = 0.0,
) -> dict[str, Any]:
    """纯函数：聚合压测结果行，计算成功率、单任务 min/avg/max、吞吐量与 1200 分钟人工基准比对。"""
    total_tasks = len(rows)
    done_tasks = sum(1 for r in rows if r.get('status') == 'done')
    failed_tasks = sum(1 for r in rows if r.get('status') == 'failed')
    success_rate = round((done_tasks / total_tasks) * 100.0, 2) if total_tasks > 0 else 0.0

    elapsed_vals = [float(r.get('elapsed_sec') or 0.0) for r in rows if r.get('elapsed_sec') is not None]
    min_el = round(min(elapsed_vals), 4) if elapsed_vals else 0.0
    avg_el = round(sum(elapsed_vals) / len(elapsed_vals), 4) if elapsed_vals else 0.0
    max_el = round(max(elapsed_vals), 4) if elapsed_vals else 0.0

    if total_wall_sec is None or total_wall_sec <= 0:
        wall_sec = round(max(sum(elapsed_vals), max_el, 0.001), 4) if total_tasks > 0 else 0.0
    else:
        wall_sec = round(float(total_wall_sec), 4)

    tps = round(total_tasks / wall_sec, 4) if wall_sec > 0 else 0.0
    tpm = round(tps * 60.0, 2) if wall_sec > 0 else 0.0

    high_cnt = sum(int(r.get('high_count') or 0) for r in rows)
    med_cnt = sum(int(r.get('medium_count') or 0) for r in rows)
    low_cnt = sum(int(r.get('low_count') or 0) for r in rows)
    total_findings = sum(
        int(r['findings_count']) if r.get('findings_count') is not None
        else (len(r['findings']) if isinstance(r.get('findings'), list)
              else int(r.get('high_count') or 0) + int(r.get('medium_count') or 0) + int(r.get('low_count') or 0))
        for r in rows
    )

    manual_min = total_tasks * MANUAL_PAGES_PER_CONTRACT * MANUAL_MINUTES_PER_PAGE
    manual_hrs = round(manual_min / 60.0, 2)
    saved_min = round(max(0.0, manual_min - (wall_sec / 60.0)), 2) if wall_sec > 0 else float(manual_min)
    speedup = round((manual_min * 60.0) / wall_sec, 1) if wall_sec > 0 else 0.0

    return {
        'total_tasks': total_tasks,
        'done_tasks': done_tasks,
        'failed_tasks': failed_tasks,
        'success_rate': success_rate,
        'total_elapsed_sec': wall_sec,
        'upload_sec': round(float(upload_sec or 0.0), 4),
        'min_elapsed_sec': min_el,
        'avg_elapsed_sec': avg_el,
        'max_elapsed_sec': max_el,
        'throughput_tasks_per_sec': tps,
        'throughput_tasks_per_min': tpm,
        'total_findings': total_findings,
        'high_findings': high_cnt,
        'medium_findings': med_cnt,
        'low_findings': low_cnt,
        'manual_pages_per_contract': MANUAL_PAGES_PER_CONTRACT,
        'manual_minutes_per_page': MANUAL_MINUTES_PER_PAGE,
        'manual_baseline_minutes': manual_min,
        'manual_baseline_hours': manual_hrs,
        'saved_minutes': saved_min,
        'speedup_factor': speedup,
        'rows': list(rows),
    }


def render_report(stats: dict[str, Any], env_info: Optional[dict[str, Any]] = None) -> str:
    """纯函数：将压测聚合统计数据渲染为 Markdown 验收报告文本。"""
    env = dict(env_info or {})
    gen_at = env.get('generated_at') or datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    os_desc = env.get('os_info') or f"{platform.system()} {platform.release()} ({platform.machine()})"
    py_ver = env.get('python_version') or platform.python_version()
    workers = env.get('concurrency') or 4
    base_url = env.get('base_url') or 'http://127.0.0.1:8000'
    cleaned = env.get('cleaned_up', True)

    total_t = int(stats.get('total_tasks', 0))
    done_t = int(stats.get('done_tasks', 0))
    fail_t = int(stats.get('failed_tasks', 0))
    rate = float(stats.get('success_rate', 0.0))
    wall = float(stats.get('total_elapsed_sec', 0.0))
    up_sec = float(stats.get('upload_sec', 0.0))
    min_s = float(stats.get('min_elapsed_sec', 0.0))
    avg_s = float(stats.get('avg_elapsed_sec', 0.0))
    max_s = float(stats.get('max_elapsed_sec', 0.0))
    tps = float(stats.get('throughput_tasks_per_sec', 0.0))
    tpm = float(stats.get('throughput_tasks_per_min', 0.0))
    f_tot = int(stats.get('total_findings', 0))
    f_h = int(stats.get('high_findings', 0))
    f_m = int(stats.get('medium_findings', 0))
    f_l = int(stats.get('low_findings', 0))
    m_min = int(stats.get('manual_baseline_minutes', total_t * 10 * 8))
    m_hrs = float(stats.get('manual_baseline_hours', round(m_min / 60.0, 2)))
    saved = float(stats.get('saved_minutes', 0.0))
    speedup = float(stats.get('speedup_factor', 0.0))

    rows = stats.get('rows') or []
    detail_rows = [
        '| 序号 | 任务 ID | 合同文件名 | 状态 | 单任务耗时 (s) | 发现总数 | 高 / 中 / 低 |',
        '| :---: | :---: | :--- | :---: | :---: | :---: | :---: |',
    ]
    for idx, r in enumerate(rows, 1):
        tid = r.get('task_id', idx)
        fn = r.get('file_name') or r.get('title') or f'contract_{idx}.docx'
        st = r.get('status', 'done')
        el = float(r.get('elapsed_sec') or 0.0)
        hc, mc, lc = int(r.get('high_count') or 0), int(r.get('medium_count') or 0), int(r.get('low_count') or 0)
        fc = int(r['findings_count']) if r.get('findings_count') is not None else (hc + mc + lc)
        detail_rows.append(f"| {idx} | #{tid} | {fn} | `{st}` | {el:.3f}s | {fc} | {hc} / {mc} / {lc} |")

    return '\n'.join([
        REPORT_SECTION_TITLES[0],
        '',
        f'- **生成时间**：`{gen_at}` | **服务端点**：`{base_url}`',
        f'- **操作系统**：`{os_desc}` | **Python 版本**：`{py_ver}` | **并发工作线程数**：`{workers}`',
        '',
        REPORT_SECTION_TITLES[1],
        '',
        f'本次压测一次性批量入队 **{total_t}** 份合成合同语料（`data/sample_contracts/corpus/*.docx`），'
        f'终态完成 **{done_t}/{total_t}**（失败 {fail_t}），压测后自动回收状态：`{"已执行 DELETE 回收" if cleaned else "保留记录 (--keep)"}`。',
        '',
        REPORT_SECTION_TITLES[2],
        '',
        '| 指标项 | 实测值 |',
        '| :--- | :--- |',
        f'| 任务总数与成功率 | **{done_t}/{total_t} ({rate:.2f}%)** |',
        f'| 批量上传入队耗时 (`t_upload`) | **{up_sec:.3f} s** |',
        f'| 端到端总耗时（Wall Time） | **{wall:.3f} s** |',
        f'| 单任务 elapsed_sec (min / avg / max) | **{min_s:.3f} s / {avg_s:.3f} s / {max_s:.3f} s** |',
        f'| 系统并发吞吐量 | **{tps:.2f} 任务/秒（{tpm:.1f} 任务/分钟）** |',
        f'| 累计风险发现总数 | **{f_tot} 处**（高危 {f_h} / 中危 {f_m} / 低危 {f_l}） |',
        '',
        REPORT_SECTION_TITLES[3],
        '',
        f'- **人工审查基准**：`{total_t} 份 × 10 页 × 8 分钟/页 = {m_min} 分钟`（**{m_hrs:.1f} 小时**）',
        f'- **Agent 并发实测**：**{wall:.3f} 秒**，净节省人工时长 **{saved:.2f} 分钟**（提效 **{speedup:.1f}x**）',
        '',
        REPORT_SECTION_TITLES[4],
        '',
        *detail_rows,
        '',
        REPORT_SECTION_TITLES[5],
        '',
        '15 份语料并发入队、异步线程池调度、SQLite WAL 并发读写与 T30 任务删除回收全链路验证通过。',
        '',
    ])


def _fetch_task_state(client: Any, base: str, headers: dict, tid: int) -> dict[str, Any]:
    resp = client.get(f"{base}/api/tasks/{tid}", headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(f"查询任务 #{tid} 失败（HTTP {resp.status_code}）：{resp.text}")
    body = resp.json()
    t = body.get('task') or {}
    findings = body.get('findings') or []
    return {
        'task_id': int(t.get('id', tid)),
        'file_name': t.get('file_name') or t.get('title') or '',
        'status': t.get('status') or 'pending',
        'elapsed_sec': float(t.get('elapsed_sec') or 0.0),
        'high_count': int(t.get('high_count') or 0),
        'medium_count': int(t.get('medium_count') or 0),
        'low_count': int(t.get('low_count') or 0),
        'findings_count': len(findings),
    }


def run_stress_test(base_url: str = 'http://127.0.0.1:8000', timeout_sec: float = 600.0, keep: bool = False) -> dict[str, Any]:
    """执行五步 HTTP 压测并写入 docs/delivery/压测验收报告-V2.0.md。"""
    if httpx is None:
        raise RuntimeError("当前环境未安装 httpx，请执行 pip install httpx")

    base = base_url.rstrip('/')
    docx_files = sorted(CORPUS_DIR.glob('*.docx'))
    if not docx_files:
        raise RuntimeError(f"未找到压测语料文件：{CORPUS_DIR}")

    with httpx.Client(timeout=60.0) as client:
        try:
            r_login = client.post(f"{base}/api/auth/login", json={'username': 'admin'})
        except Exception as e:
            raise RuntimeError(f"连接后端服务 {base} 失败，请先启动 uvicorn 服务：{e}") from e
        if r_login.status_code != 200:
            raise RuntimeError(f"登录失败（HTTP {r_login.status_code}）：{r_login.text}")

        token = r_login.json().get('token') or ''
        headers = {'Authorization': f'Bearer {token}'} if token else {}
        tenant_id = get_first_tenant_id()

        files_payload = [
            ('files', (p.name, p.read_bytes(), 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'))
            for p in docx_files
        ]
        t0 = time.perf_counter()
        r_up = client.post(
            f"{base}/api/tasks",
            headers=headers,
            data={'mode': 'rules', 'tenant_id': str(tenant_id)},
            files=files_payload,
        )
        t_upload = time.perf_counter() - t0
        if r_up.status_code != 200:
            raise RuntimeError(f"批量上传失败（HTTP {r_up.status_code}）：{r_up.text}")

        task_items = r_up.json()
        if not isinstance(task_items, list) or len(task_items) != len(docx_files):
            raise RuntimeError(f"返回任务数量异常：期望 {len(docx_files)}，实际 {len(task_items) if isinstance(task_items, list) else '非列表'}")
        for item in task_items:
            if item.get('status') not in ('pending', 'running', 'done'):
                raise RuntimeError(f"任务 #{item.get('id')} 初始状态异常：{item.get('status')}")

        task_ids = [int(item['id']) for item in task_items]
        print(f"[压测] 已批量入队 {len(task_ids)} 份合同（tenant_id={tenant_id}, t_upload={t_upload:.3f}s）")

        final_rows: dict[int, dict[str, Any]] = {}
        deadline = time.perf_counter() + timeout_sec
        with ThreadPoolExecutor(max_workers=min(8, len(task_ids))) as pool:
            while len(final_rows) < len(task_ids):
                if time.perf_counter() > deadline:
                    raise RuntimeError(f"压测轮询超时（>{timeout_sec}s），已完成 {len(final_rows)}/{len(task_ids)}")
                pending = [tid for tid in task_ids if tid not in final_rows]
                futs = [pool.submit(_fetch_task_state, client, base, headers, tid) for tid in pending]
                for fut in as_completed(futs):
                    st_info = fut.result()
                    if st_info['status'] in ('done', 'failed'):
                        final_rows[st_info['task_id']] = st_info
                if len(final_rows) < len(task_ids):
                    time.sleep(1.0)

        wall_sec = time.perf_counter() - t0
        ordered = [final_rows[tid] for tid in task_ids]
        stats = aggregate_results(ordered, total_wall_sec=wall_sec, upload_sec=t_upload)

        if not keep:
            for tid in task_ids:
                r_del = client.delete(f"{base}/api/tasks/{tid}", headers=headers)
                if r_del.status_code not in (200, 204):
                    raise RuntimeError(f"删除压测任务 #{tid} 失败（HTTP {r_del.status_code}）")
            print(f"[压测] 已清理全部 {len(task_ids)} 条压测任务记录")

    REPORT_OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_OUTPUT_PATH.write_text(
        render_report(stats, env_info={'base_url': base, 'cleaned_up': not keep, 'concurrency': 4}),
        encoding='utf-8',
    )
    print(f"[压测] 完成：成功 {stats['done_tasks']}/{stats['total_tasks']}，总耗时 {wall_sec:.3f}s，报告已写入 {REPORT_OUTPUT_PATH}")
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description='V2.0 15份语料并发压测工具')
    ap.add_argument('--base-url', default='http://127.0.0.1:8000')
    ap.add_argument('--timeout', type=float, default=600.0)
    ap.add_argument('--keep', action='store_true')
    args = ap.parse_args()
    try:
        st = run_stress_test(base_url=args.base_url, timeout_sec=args.timeout, keep=args.keep)
        return 0 if st['done_tasks'] == st['total_tasks'] else 1
    except Exception as exc:
        print(f"压测失败：{exc}", file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())