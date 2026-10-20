# -*- coding: utf-8 -*-
"""临时修复脚本：容器内执行——清理化石任务 #19/#20（与 App 同一 fs 视图）。"""
import sqlite3

conn = sqlite3.connect('/app/data/enterprise.db')
cur = conn.cursor()
print('before:', cur.execute(
    'SELECT id, status FROM review_tasks WHERE status != ?', ('done',)).fetchall())
cur.execute("UPDATE review_tasks SET status=?, error_msg=? WHERE id=?",
            ('failed', '历史化石（源文件丢失），已退役', 20))
for tid in (19, 20):
    cur.execute('DELETE FROM review_findings WHERE task_id=?', (tid,))
    cur.execute('DELETE FROM review_tasks WHERE id=?', (tid,))
conn.commit()
print('checkpoint:', cur.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchall())
print('after:', cur.execute(
    'SELECT status, COUNT(*) FROM review_tasks GROUP BY status').fetchall())
print('非done残留:', cur.execute(
    'SELECT id, status FROM review_tasks WHERE status != ?', ('done',)).fetchall())
conn.close()
