# -*- coding: utf-8 -*-
"""临时诊断脚本：只读查看指定 enterprise.db 的任务状态分布与未完成行。"""
import sqlite3
import sys

path = sys.argv[1] if len(sys.argv) > 1 else 'data/enterprise.db'
conn = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
print('分布:', conn.execute(
    'SELECT status, COUNT(*) FROM review_tasks GROUP BY status').fetchall())
print('非done:', conn.execute(
    'SELECT id, status, title FROM review_tasks WHERE status != ? ORDER BY id',
    ('done',)).fetchall())
conn.close()
