# -*- coding: utf-8 -*-
"""T11 误报反馈记忆库 [Gemini-Flash] —— harness 记忆组件（W3，T18 多租户兼容扩展）

职责：把人工判定的"误报/确认"沉淀为 SQLite 记忆，同类条款后续审查自动抑制
（"标一次误报，下次同类条款不再打扰——越用越准"）。

单一职责纯函数库：本模块不 import streamlit/orchestrator，不 print，异常不吞。

实现规格（签名向后兼容扩展，docstring 即规格）：

    DB_PATH 默认 <项目根>/data/feedback.db（用 Path(__file__) 推导，勿用 cwd）
    表结构（init_db 建表，CREATE TABLE IF NOT EXISTS + 旧表幂等迁移）：
        feedback(id          INTEGER PRIMARY KEY AUTOINCREMENT,
                 rule_id     TEXT NOT NULL,   -- Finding.rule_id（'llm_' 前缀同样入库）
                 clause_text TEXT NOT NULL,   -- 被标记条款关键文本（调用方传 Finding.quote）
                 action      TEXT NOT NULL,   -- 'false_positive' | 'confirmed'
                 created_at  TEXT NOT NULL,   -- datetime.now() 格式 '%Y-%m-%d %H:%M:%S'
                 tenant_id   TEXT NOT NULL DEFAULT 'default')

    init_db(db_path=None) -> str
        建库建表（父目录不存在则创建），并对无 tenant_id 列的旧库执行幂等迁移，
        返回实际使用的 db 路径字符串。重复调用幂等。
    add_feedback(rule_id, clause_text, action, db_path=None, tenant_id='default') -> int
        写入一条反馈，返回自增 id；action 不在 {'false_positive','confirmed'}
        内抛 ValueError；rule_id/clause_text 为空抛 ValueError。
    load_feedback(db_path=None, tenant_id='default') -> list[dict]
        按指定 tenant_id 过滤并按 id 倒序返回全部行，dict 键 = 表字段名。
    delete_feedback(feedback_id, db_path=None) -> bool
        按主键删除，返回是否确实删除了一行。
    is_suppressed(finding, feedback_rows, threshold=0.85) -> bool
        判定一条 Finding 是否应被历史误报抑制。
    apply_feedback(findings, db_path=None, tenant_id='default') -> tuple[list, list]
        一次分级：内部 init_db + load_feedback(db_path, tenant_id=tenant_id)，
        对每条 finding 调 is_suppressed，返回 (active, suppressed) 两个列表。
"""
from difflib import SequenceMatcher
from datetime import datetime
from pathlib import Path
import sqlite3

from core.quote_verifier import normalize_zh

DB_PATH = Path(__file__).resolve().parent.parent / 'data' / 'feedback.db'

VALID_ACTIONS = ('false_positive', 'confirmed')


def _get_db_path(db_path=None) -> Path:
    return Path(db_path) if db_path is not None else DB_PATH


def init_db(db_path=None) -> str:
    """建库建表（幂等，含旧库自动补齐 tenant_id 列），返回实际使用的 db 路径字符串。"""
    actual_path = _get_db_path(db_path)
    actual_path.parent.mkdir(parents=True, exist_ok=True)

    with sqlite3.connect(str(actual_path)) as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS feedback(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                rule_id TEXT NOT NULL,
                clause_text TEXT NOT NULL,
                action TEXT NOT NULL,
                created_at TEXT NOT NULL,
                tenant_id TEXT NOT NULL DEFAULT 'default'
            )
        """)
        cursor.execute("PRAGMA table_info(feedback)")
        existing_cols = {row[1] for row in cursor.fetchall()}
        if 'tenant_id' not in existing_cols:
            cursor.execute(
                "ALTER TABLE feedback ADD COLUMN tenant_id TEXT NOT NULL DEFAULT 'default'"
            )
        conn.commit()
    return str(actual_path)


def add_feedback(rule_id, clause_text, action, db_path=None, tenant_id='default',
                 dedup_threshold=0.95) -> int:
    """写入一条反馈（T79 同部门同条款幂等去重 + 反向动作覆盖），返回记录 id；参数非法抛 ValueError。"""
    if action not in VALID_ACTIONS:
        raise ValueError(f"Invalid action: {action}")
    if not rule_id or not clause_text:
        raise ValueError("rule_id and clause_text cannot be empty")

    eff_tenant = tenant_id if (isinstance(tenant_id, str) and tenant_id.strip()) else 'default'
    actual_path = init_db(db_path)
    created_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    norm_new = normalize_zh(clause_text)

    with sqlite3.connect(actual_path) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, clause_text, action FROM feedback "
            "WHERE tenant_id = ? AND rule_id = ? ORDER BY id DESC",
            (eff_tenant, rule_id),
        )
        matched_ids = []
        primary_row = None
        for row in cursor.fetchall():
            norm_old = normalize_zh(row['clause_text'])
            if norm_old == norm_new or (
                norm_old and norm_new
                and SequenceMatcher(None, norm_old, norm_new).ratio() >= dedup_threshold
            ):
                matched_ids.append(row['id'])
                if primary_row is None:
                    primary_row = dict(row)

        if primary_row is not None:
            keep_id = primary_row['id']
            cursor.execute(
                "UPDATE feedback SET action = ?, created_at = ? WHERE id = ?",
                (action, created_at, keep_id),
            )
            extra_ids = [mid for mid in matched_ids if mid != keep_id]
            if extra_ids:
                placeholders = ','.join('?' for _ in extra_ids)
                cursor.execute(
                    f"DELETE FROM feedback WHERE id IN ({placeholders})",
                    extra_ids,
                )
            conn.commit()
            return keep_id

        cursor.execute(
            "INSERT INTO feedback (rule_id, clause_text, action, created_at, tenant_id) "
            "VALUES (?, ?, ?, ?, ?)",
            (rule_id, clause_text, action, created_at, eff_tenant)
        )
        conn.commit()
        return cursor.lastrowid


def remove_feedback(rule_id, clause_text, db_path=None, tenant_id='default',
                    threshold=0.95) -> int:
    """T79：按部门+规则+文本清除历史反馈记忆（用于 reset 恢复有效显示时同步解除误报抑制）。"""
    if not rule_id or not clause_text:
        return 0
    actual_path = _get_db_path(db_path)
    if not actual_path.exists():
        return 0

    eff_tenant = tenant_id if (isinstance(tenant_id, str) and tenant_id.strip()) else 'default'
    init_db(actual_path)
    norm_target = normalize_zh(clause_text)

    with sqlite3.connect(str(actual_path)) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, clause_text FROM feedback WHERE tenant_id = ? AND rule_id = ?",
            (eff_tenant, rule_id),
        )
        del_ids = []
        for row in cursor.fetchall():
            norm_old = normalize_zh(row['clause_text'])
            if norm_old == norm_target or (
                norm_old and norm_target
                and SequenceMatcher(None, norm_old, norm_target).ratio() >= threshold
            ):
                del_ids.append(row['id'])
        if not del_ids:
            return 0
        placeholders = ','.join('?' for _ in del_ids)
        cursor.execute(f"DELETE FROM feedback WHERE id IN ({placeholders})", del_ids)
        conn.commit()
        return len(del_ids)


def load_feedback(db_path=None, tenant_id='default') -> list:
    """按 tenant_id 过滤并按 id 倒序返回全部反馈行（list[dict]，键=表字段）。"""
    actual_path = _get_db_path(db_path)
    if not actual_path.exists():
        return []

    eff_tenant = tenant_id if (isinstance(tenant_id, str) and tenant_id.strip()) else 'default'
    init_db(actual_path)

    with sqlite3.connect(str(actual_path)) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute(
            "SELECT * FROM feedback WHERE tenant_id = ? ORDER BY id DESC",
            (eff_tenant,)
        )
        rows = cursor.fetchall()
        return [dict(row) for row in rows]


def delete_feedback(feedback_id, db_path=None) -> bool:
    """按主键删除一行，返回是否确实删除。"""
    if feedback_id is None:
        return False

    actual_path = _get_db_path(db_path)
    if not actual_path.exists():
        return False

    with sqlite3.connect(str(actual_path)) as conn:
        cursor = conn.cursor()
        cursor.execute("DELETE FROM feedback WHERE id = ?", (feedback_id,))
        conn.commit()
        return cursor.rowcount > 0


def is_suppressed(finding, feedback_rows, threshold=0.85) -> bool:
    """按 rule_id + 归一化文本相似度判定是否被历史误报抑制；命中时写 finding.feedback_id。"""
    if not feedback_rows:
        return False

    quote = getattr(finding, 'quote', '')
    if not quote:
        quote = ''

    norm_quote = normalize_zh(quote)

    for row in feedback_rows:
        if row['action'] == 'false_positive' and row['rule_id'] == finding.rule_id:
            norm_clause = normalize_zh(row['clause_text'])
            ratio = SequenceMatcher(None, norm_clause, norm_quote).ratio()
            if ratio >= threshold:
                finding.feedback_id = row['id']
                return True

    return False


def apply_feedback(findings, db_path=None, tenant_id='default'):
    """一次分级为 (active, suppressed)；被抑制者带动态属性 suppressed=True。"""
    init_db(db_path)
    feedback_rows = load_feedback(db_path, tenant_id=tenant_id)

    active = []
    suppressed = []

    for f in findings:
        if is_suppressed(f, feedback_rows):
            f.suppressed = True
            suppressed.append(f)
        else:
            active.append(f)

    return active, suppressed