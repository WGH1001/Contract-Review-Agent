# -*- coding: utf-8 -*-
"""T48 修复 v2：tasks.py 错位块重排（16 空格版检测）。"""
p = 'backend/routers/tasks.py'
lines = open(p, encoding='utf-8').read().split('\n')

misplaced = None
for i, l in enumerate(lines):
    if l == '            )' and i + 1 < len(lines) and lines[i + 1] == '                custom_rules = (':
        j = i + 1
        while lines[j].strip() != ')':
            j += 1
        misplaced = (i + 1, j)
        break
assert misplaced, '未找到错位块'
b_start, b_end = misplaced
block_lines = lines[b_start:b_end + 1]

# 删除错位块与其前方的孤立 )
del lines[b_start - 1:b_end + 1]

# 重新定位该处的 else None 行，把块（整体去 4 空格缩进）插回其后的 ) 之后
for i, l in enumerate(lines):
    if l.strip() == 'else None' and 'rule_cfg.disabled_rule_ids' in lines[i - 1]:
        close_i = i + 1
        break
fixed = ['    ' + l if l.strip() else l for l in block_lines]
lines[close_i:close_i] = fixed
open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines))
print('错位块重排 ✓')
