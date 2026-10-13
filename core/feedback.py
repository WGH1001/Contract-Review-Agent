# -*- coding: utf-8 -*-
"""T11 误报反馈记忆库 [Gemini-Flash] —— harness 记忆组件（W3）

职责：把人工判定的"误报/确认"沉淀为 SQLite 记忆，同类条款后续审查自动抑制
（"标一次误报，下次同类条款不再打扰——越用越准"）。

单一职责纯函数库：本模块不 import streamlit/orchestrator，不 print，异常不吞。

实现规格（签名不得修改，docstring 即规格）：

    DB_PATH 默认 <项目根>/data/feedback.db（用 Path(__file__) 推导，勿用 cwd）
    表结构（init_db 建表，CREATE TABLE IF NOT EXISTS）：
        feedback(id      INTEGER PRIMARY KEY AUTOINCREMENT,
                 rule_id     TEXT NOT NULL,   -- Finding.rule_id（'llm_' 前缀同样入库）
                 clause_text TEXT NOT NULL,   -- 被标记条款关键文本（调用方传 Finding.quote）
                 action      TEXT NOT NULL,   -- 'false_positive' | 'confirmed'
                 created_at  TEXT NOT NULL)   -- datetime.now() 格式 '%Y-%m-%d %H:%M:%S'

    init_db(db_path=None) -> str
        建库建表（父目录不存在则创建），返回实际使用的 db 路径字符串。
        重复调用幂等。
    add_feedback(rule_id, clause_text, action, db_path=None) -> int
        写入一条反馈，返回自增 id；action 不在 {'false_positive','confirmed'}
        内抛 ValueError；rule_id/clause_text 为空抛 ValueError。
    load_feedback(db_path=None) -> list[dict]
        按 id 倒序返回全部行，dict 键 = 表字段名。
    delete_feedback(feedback_id, db_path=None) -> bool
        按主键删除，返回是否确实删除了一行。
    is_suppressed(finding, feedback_rows, threshold=0.85) -> bool
        判定一条 Finding 是否应被历史误报抑制：
        存在 feedback_rows 中 action=='false_positive' 且 rule_id 与
        finding.rule_id 相等，且
        difflib.SequenceMatcher(None, normalize_zh(行.clause_text),
                                normalize_zh(finding.quote)).ratio() >= threshold
        的记录。feedback_rows 为空 → False；finding 无 quote 属性按空串处理。
        匹配成功时在 finding 上设置动态属性 finding.feedback_id=<命中行 id>
        （供 UI"恢复"按钮定位删除行；interfaces.py 禁改，故用动态属性）。
    apply_feedback(findings, db_path=None) -> tuple[list, list]
        一次分级：内部 init_db + load_feedback，对每条 finding 调 is_suppressed，
        返回 (active, suppressed) 两个列表，均保持原相对顺序；
        被抑制者已带动态属性 suppressed=True（读取端一律 getattr(f,'suppressed',False)）。

相似度判据说明：同一 rule_id + 条款文本 ≥85% 相似即视为"同类条款"——
归一化（normalize_zh）后再比对，避免全半角/空白/标点差异导致漏匹配。

禁止事项：不得修改 core/interfaces.py 及本文件以外的任何 core 模块；
        不得引入 requirements.txt 之外的第三方依赖
        （sqlite3/difflib/datetime/pathlib 均为标准库；normalize_zh 来自 core.quote_verifier）。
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
    """建库建表（幂等），返回实际使用的 db 路径字符串。"""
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
                created_at TEXT NOT NULL
            )
        """)
        conn.commit()
    return str(actual_path)


def add_feedback(rule_id, clause_text, action, db_path=None) -> int:
    """写入一条反馈，返回自增 id；参数非法抛 ValueError。"""
    if action not in VALID_ACTIONS:
        raise ValueError(f"Invalid action: {action}")
    if not rule_id or not clause_text:
        raise ValueError("rule_id and clause_text cannot be empty")

    actual_path = init_db(db_path)
    created_at = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    with sqlite3.connect(actual_path) as conn:
        cursor = conn.cursor()
        cursor.execute(
            "INSERT INTO feedback (rule_id, clause_text, action, created_at) VALUES (?, ?, ?, ?)",
            (rule_id, clause_text, action, created_at)
        )
        conn.commit()
        return cursor.lastrowid


def load_feedback(db_path=None) -> list:
    """按 id 倒序返回全部反馈行（list[dict]，键=表字段）。"""
    actual_path = _get_db_path(db_path)
    if not actual_path.exists():
        return []

    with sqlite3.connect(str(actual_path)) as conn:
        conn.row_factory = sqlite3.Row
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM feedback ORDER BY id DESC")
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


def apply_feedback(findings, db_path=None):
    """一次分级为 (active, suppressed)；被抑制者带动态属性 suppressed=True。"""
    init_db(db_path)
    feedback_rows = load_feedback(db_path)

    active = []
    suppressed = []

    for f in findings:
        if is_suppressed(f, feedback_rows):
            f.suppressed = True
            suppressed.append(f)
        else:
            active.append(f)

    return active, suppressed