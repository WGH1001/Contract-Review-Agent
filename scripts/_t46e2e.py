# -*- coding: utf-8 -*-
"""T46 端到端验收 v2：真实-01 + 真实 findings（SimpleNamespace 属性对象）。"""
import sys
from types import SimpleNamespace

sys.path.insert(0, '.')

import pymupdf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.parser import parse_document
from core.redline import inject_pdf_highlights
from backend.models import ReviewFinding

PDF = 'data/uploads/真实-01-政府采购合同.pdf'

engine = create_engine('postgresql+psycopg2://cra_user:cra_pass@localhost:5432/contract_review')
s = sessionmaker(bind=engine)()
rows = s.query(ReviewFinding).filter_by(task_id=18).all()
s.close()

findings = [SimpleNamespace(
    rule_id=f.rule_id, rule_name=f.rule_name, severity=f.severity,
    category=f.category, legal_basis=f.legal_basis, clause_no=f.clause_no,
    quote=f.quote, message=f.message, suggestion=f.suggestion,
    pos=f.pos, status=f.status,
) for f in rows]
print(f'findings: {len(findings)} 条（属性对象）')

out = inject_pdf_highlights(PDF, findings)
doc = pymupdf.open(stream=out, filetype='pdf')
highlights = [a for i in range(doc.page_count) for a in doc[i].annots() if a.type[1] == 'Highlight']
texts = [a for i in range(doc.page_count) for a in doc[i].annots() if a.type[1] == 'Text']
print(f'Highlight 批注: {len(highlights)} 个 | Text 兜底批注: {len(texts)} 个')
for a in highlights[:6]:
    info = a.info.get('content', '')
    print('  ✓ Highlight:', info[:52].replace('\n', ' '))
doc.close()
print('端到端验收:', '通过 ✓' if len(highlights) >= 1 else '仍退化 ✗')
