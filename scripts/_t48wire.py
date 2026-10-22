# -*- coding: utf-8 -*-
"""T48 接线 v3：幂等版（已应用的步骤自动跳过）。"""

done = []


def apply(name, check_fn, edit_fn):
    if check_fn():
        done.append(name + '（已应用，跳过）')
        return
    edit_fn()
    done.append(name + ' ✓')


# ═══ ① orchestrator（核验已应用） ═══
s = open('core/orchestrator.py', encoding='utf-8').read()
n = s.count("custom_rules")
assert "config['custom_rules']" in s and "ctx['custom_rules']" in s and 'custom_rules: list[dict] = None' in s, \
    f'orchestrator 注入不完整（custom_rules 出现 {n} 次）'
done.append('orchestrator（此前已应用，核验通过）')

# ═══ ② worker.py（9 处，幂等） ═══
p = 'backend/worker.py'
lines = open(p, encoding='utf-8').read().split('\n')


def find_line(pred, start=0):
    for i in range(start, len(lines)):
        if pred(lines[i]):
            return i
    raise AssertionError('未找到目标行')


def insert_after(idx, new_lines):
    lines[idx + 1:idx + 1] = new_lines


def indent_of(line):
    return line[:len(line) - len(line.lstrip())]


# 2a. submit_task 签名
def _check_2a():
    return any('custom_rules: list = None,' in l for l in lines[:200])


def _edit_2a():
    i = find_line(lambda l: 'disabled_rule_ids: list = None, preprocess: bool = False) -> None:' in l)
    lines[i] = lines[i].replace(
        'disabled_rule_ids: list = None, preprocess: bool = False) -> None:',
        'disabled_rule_ids: list = None, custom_rules: list = None,\n'
        + indent_of(lines[i]) + 'preprocess: bool = False) -> None:')


apply('worker 2a submit_task 签名', _check_2a, _edit_2a)

# 2b. eff_custom 归一化
if any(l.strip() == 'eff_custom = list(custom_rules) if custom_rules else None' for l in lines):
    done.append('worker 2b（已应用，跳过）')
else:
    i = find_line(lambda l: l.strip() == 'eff_disabled = list(disabled_rule_ids) if disabled_rule_ids else None')
    insert_after(i, [indent_of(lines[i]) + 'eff_custom = list(custom_rules) if custom_rules else None'])
    done.append('worker 2b ✓')

# 2c. redis 分支
if any('bool(preprocess), eff_custom)' in l for l in lines):
    done.append('worker 2c（已应用，跳过）')
else:
    i = find_line(lambda l: l.strip() == 'eff_disabled, bool(preprocess))')
    lines[i] = lines[i].replace('eff_disabled, bool(preprocess))', 'eff_disabled, bool(preprocess), eff_custom)')
    done.append('worker 2c ✓')

# 2d. executor.submit 进程内分支（bare eff_disabled, 唯一）
if any(l.strip() == 'eff_custom,' for l in lines):
    done.append('worker 2d（已应用，跳过）')
else:
    i = find_line(lambda l: l.strip() == 'eff_disabled,')
    insert_after(i, [indent_of(lines[i]) + 'eff_custom,'])
    done.append('worker 2d ✓')

# 2e/2f. _redis_submit 签名 + payload
if any('preprocess: bool, custom_rules: list = None) -> None:' in l for l in lines):
    done.append('worker 2e（已应用，跳过）')
else:
    i = find_line(lambda l: l.startswith('    def _redis_submit(self,'))
    sig_i = find_line(lambda l: l.strip() == 'preprocess: bool) -> None:', i)
    lines[sig_i] = lines[sig_i].replace('preprocess: bool) -> None:',
                                        'preprocess: bool, custom_rules: list = None) -> None:')
    done.append('worker 2e ✓')

if any(l.strip() == "'custom_rules': custom_rules," for l in lines):
    done.append('worker 2f（已应用，跳过）')
else:
    i = find_line(lambda l: l.strip() == "'disabled_rule_ids': disabled_rule_ids,")
    insert_after(i, [indent_of(lines[i]) + "'custom_rules': custom_rules,"])
    done.append('worker 2f ✓')

# 2g. consume 分支
if any("payload.get('custom_rules')" in l for l in lines):
    done.append('worker 2g（已应用，跳过）')
else:
    i = find_line(lambda l: l.strip() == "payload['disabled_rule_ids'], bool(payload['preprocess']))")
    lines[i] = lines[i].replace("payload['disabled_rule_ids'], bool(payload['preprocess']))",
                                "payload['disabled_rule_ids'], bool(payload['preprocess']),\n"
                                + indent_of(lines[i]) + "payload.get('custom_rules'))")
    done.append('worker 2g ✓')

# 2h. _execute_task 签名
if sum('custom_rules: list = None) -> None:' in l for l in lines) >= 2:
    done.append('worker 2h（已应用，跳过）')
else:
    i = find_line(lambda l: l.startswith('    def _execute_task(self,'))
    sig_i = find_line(lambda l: l.strip() == 'preprocess: bool) -> None:', i)
    lines[sig_i] = lines[sig_i].replace('preprocess: bool) -> None:',
                                        'preprocess: bool, custom_rules: list = None) -> None:')
    done.append('worker 2h ✓')

# 2i. run_review 调用
if any(l.strip() == 'custom_rules=custom_rules,' for l in lines):
    done.append('worker 2i（已应用，跳过）')
else:
    i = find_line(lambda l: l.strip() == 'disabled_rule_ids=disabled_rule_ids,')
    insert_after(i, [indent_of(lines[i]) + 'custom_rules=custom_rules,'])
    done.append('worker 2i ✓')

open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines))

# ═══ ③ tasks.py（4 处，幂等） ═══
p = 'backend/routers/tasks.py'
lines = open(p, encoding='utf-8').read().split('\n')


def find_line2(pred, start=0):
    for i in range(start, len(lines)):
        if pred(lines[i]):
            return i
    raise AssertionError('未找到目标行')


def insert_after2(idx, new_lines):
    lines[idx + 1:idx + 1] = new_lines


def indent_of2(line):
    return line[:len(line) - len(line.lstrip())]


# 3a. create_tasks 加载（tenant.id 版本）
if sum('list(rule_cfg.custom_rules)' in l for l in lines) >= 2:
    done.append('tasks 3a/3c（已应用，跳过）')
else:
    i = find_line2(lambda l: 'RuleConfig' in l and 'tenant.id' in l)
    close_i = find_line2(lambda l: l.strip() == ')', i)
    ind = indent_of2(lines[close_i - 1])
    insert_after2(close_i, [
        ind + 'custom_rules = (',
        ind + '    list(rule_cfg.custom_rules)',
        ind + '    if (rule_cfg is not None and rule_cfg.custom_rules)',
        ind + '    else None',
        ind + ')',
    ])
    done.append('tasks 3a ✓')

# 3b. create submit 透传
if any(l.strip() == 'custom_rules=custom_rules,' for l in lines):
    done.append('tasks 3b（已应用，跳过）')
else:
    i = find_line2(lambda l: l.strip() == 'disabled_rule_ids=disabled_rule_ids,')
    insert_after2(i, [indent_of2(lines[i]) + 'custom_rules=custom_rules,'])
    done.append('tasks 3b ✓')

# 3c. retry 加载（task.tenant_id 版本）
if sum('list(rule_cfg.custom_rules)' in l for l in lines) >= 2:
    done.append('tasks 3c（已应用，跳过）')
else:
    i = find_line2(lambda l: 'RuleConfig' in l and 'task.tenant_id' in l)
    close_i = find_line2(lambda l: l.strip() == ')', i)
    ind = indent_of2(lines[close_i - 1])
    insert_after2(close_i, [
        ind + 'custom_rules = (',
        ind + '    list(rule_cfg.custom_rules)',
        ind + '    if (rule_cfg is not None and rule_cfg.custom_rules)',
        ind + '    else None',
        ind + ')',
    ])
    done.append('tasks 3c ✓')

# 3d. retry enqueue 透传
if any(l.strip() == "'custom_rules': custom_rules," for l in lines):
    done.append('tasks 3d（已应用，跳过）')
else:
    i = find_line2(lambda l: l.strip() == "'disabled_rule_ids': disabled_rule_ids,")
    insert_after2(i, [indent_of2(lines[i]) + "'custom_rules': custom_rules,"])
    done.append('tasks 3d ✓')

open(p, 'w', encoding='utf-8', newline='\n').write('\n'.join(lines))

# ═══ ④ INTERFACE.md 注记（幂等） ═══
p = 'INTERFACE.md'
s = open(p, encoding='utf-8').read()
if 'T48 增量' in s:
    done.append('INTERFACE（已应用，跳过）')
else:
    i = s.index('run_review(')
    line_start = s.rindex('\n', 0, i) + 1
    line_end = s.index('\n', i)
    line = s[line_start:line_end]
    ind = line[:len(line) - len(line.lstrip())]
    note = (ind + '> **T48 增量（2026-10-22）**：新增可选末位参数\n'
            + ind + '> custom_rules: list[dict] = None（部门自定义规则，默认 None 行为不变，向后兼容）。')
    s = s[:line_end] + '\n' + note + s[line_end:]
    open(p, 'w', encoding='utf-8', newline='\n').write(s)
    done.append('INTERFACE ✓')

for d in done:
    print(d)
