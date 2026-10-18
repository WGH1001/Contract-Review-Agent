# -*- coding: utf-8 -*-
"""T34 · 并发压测统计聚合与报告渲染纯函数离线单元测试。

覆盖验收清单：
    1. aggregate_results 对构造 rows 的统计正确性（成功率 / min / avg / max / 吞吐量 / 发现总数）；
    2. aggregate_results 单参数调用兼容性及含 failed 任务时的成功率计算；
    3. 人工审查基准换算：15 份 × 10 页 × 8 分钟/页 = 1200 分钟（20 小时）；
    4. render_report 输出包含全部必需章节标题与关键统计数字；
    5. get_first_tenant_id 在只读 SQLite 库与缺失库下的安全回退。
"""
from pathlib import Path
import sqlite3
import sys

import pytest

_SCRIPTS_DIR = str(Path(__file__).resolve().parent.parent / 'scripts')
if _SCRIPTS_DIR not in sys.path:
    sys.path.insert(0, _SCRIPTS_DIR)

import stress_test  # noqa: E402


def _make_mock_rows(count: int = 15) -> list[dict]:
    """构造 15 条模拟压测完成任务数据行。"""
    rows = []
    for i in range(1, count + 1):
        rows.append({
            'task_id': 100 + i,
            'file_name': f'合成合同样本-{i:02d}.docx',
            'status': 'done',
            'elapsed_sec': round(0.10 * i, 2),
            'high_count': 1,
            'medium_count': 2,
            'low_count': 1,
            'findings_count': 4,
        })
    return rows


def test_01_aggregate_results_metrics_accuracy():
    """① 验证 aggregate_results 对成功率、min/avg/max、吞吐量与发现总数的计算准确性。"""
    rows = _make_mock_rows(15)
    stats = stress_test.aggregate_results(rows, total_wall_sec=3.0, upload_sec=0.25)

    assert stats['total_tasks'] == 15
    assert stats['done_tasks'] == 15
    assert stats['failed_tasks'] == 0
    assert stats['success_rate'] == 100.0
    assert stats['min_elapsed_sec'] == pytest.approx(0.10)
    assert stats['max_elapsed_sec'] == pytest.approx(1.50)
    assert stats['avg_elapsed_sec'] == pytest.approx(0.80)
    assert stats['total_elapsed_sec'] == pytest.approx(3.0)
    assert stats['throughput_tasks_per_sec'] == pytest.approx(5.0)
    assert stats['throughput_tasks_per_min'] == pytest.approx(300.0)
    assert stats['total_findings'] == 60
    assert stats['high_findings'] == 15
    assert stats['medium_findings'] == 30
    assert stats['low_findings'] == 15


def test_02_aggregate_results_single_arg_and_partial_failure():
    """② 验证 aggregate_results 单参数调用（不传 total_wall_sec）及含 failed 任务时的成功率。"""
    rows = _make_mock_rows(4)
    rows[-1]['status'] = 'failed'
    stats = stress_test.aggregate_results(rows)

    assert stats['total_tasks'] == 4
    assert stats['done_tasks'] == 3
    assert stats['failed_tasks'] == 1
    assert stats['success_rate'] == pytest.approx(75.0)
    assert stats['total_elapsed_sec'] > 0
    assert stats['throughput_tasks_per_sec'] > 0


def test_03_manual_baseline_15x10x8_equals_1200_minutes():
    """③ 验证 15 份 × 10 页 × 8 分钟/页 = 1200 分钟（20 小时）人工基准换算。"""
    rows = _make_mock_rows(15)
    stats = stress_test.aggregate_results(rows, total_wall_sec=5.0)

    assert stats['manual_pages_per_contract'] == 10
    assert stats['manual_minutes_per_page'] == 8
    assert stats['manual_baseline_minutes'] == 1200
    assert stats['manual_baseline_hours'] == pytest.approx(20.0)
    assert stats['saved_minutes'] > 1199.0
    assert stats['speedup_factor'] > 100.0


def test_04_render_report_contains_all_required_sections_and_numbers():
    """④ 验证 render_report 输出包含全部必需章节标题、环境信息与统计数字。"""
    rows = _make_mock_rows(15)
    stats = stress_test.aggregate_results(rows, total_wall_sec=2.5, upload_sec=0.18)
    md = stress_test.render_report(
        stats,
        env_info={
            'generated_at': '2026-10-18 10:00:00',
            'os_info': 'Windows 11 x86_64',
            'python_version': '3.12.0',
            'concurrency': 4,
            'base_url': 'http://127.0.0.1:8000',
            'cleaned_up': True,
        },
    )

    for section_title in stress_test.REPORT_SECTION_TITLES:
        assert section_title in md, f"报告缺失章节标题：{section_title}"

    assert '2026-10-18 10:00:00' in md
    assert 'Windows 11 x86_64' in md
    assert '15/15 (100.00%)' in md
    assert '1200 分钟' in md
    assert '60 处' in md
    assert '合成合同样本-01.docx' in md
    assert '合成合同样本-15.docx' in md


def test_05_get_first_tenant_id_readonly_and_fallback(tmp_path):
    """⑤ 验证 get_first_tenant_id 从 sqlite 只读获取首个 id，以及库不存在时安全回退 1。"""
    missing_db = tmp_path / 'nonexistent.db'
    assert stress_test.get_first_tenant_id(missing_db) == 1

    temp_db = tmp_path / 'sample_enterprise.db'
    conn = sqlite3.connect(str(temp_db))
    conn.execute('CREATE TABLE tenants (id INTEGER PRIMARY KEY, code TEXT, name TEXT)')
    conn.execute("INSERT INTO tenants (id, code, name) VALUES (3, 'dept_legal', '法务风控部')")
    conn.commit()
    conn.close()

    assert stress_test.get_first_tenant_id(temp_db) == 3