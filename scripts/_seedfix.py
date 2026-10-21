# -*- coding: utf-8 -*-
"""T47 前置：从 seed_demo_data 移除机房协议/智能客服两个种子演示任务（用户裁定移除）。"""
p = 'backend/database.py'
s = open(p, encoding='utf-8').read()

start_marker = "        {\n            'title': '数据中心机房设备采购补充协议（扫描件异常）',"
start = s.index(start_marker)

end_marker = "'file_path': 'data/corpus/智能客服技术服务合同.docx',"
end_file = s.index(end_marker)
# 第二个 spec 块的收尾 "}，"
close = s.index('        },', end_file) + len('        },')

removed = s[start:close]
assert '智能客服' in removed and '机房设备采购' in removed, '移除范围校验失败'
assert removed.count('title') == 2, f'spec 数量异常: {removed.count("title")}'

s = s[:start] + s[close:]
# 修掉可能的双空行
s = s.replace('\n\n\n', '\n\n')
open(p, 'w', encoding='utf-8', newline='\n').write(s)
print('两个种子演示任务已移除 ✓')
