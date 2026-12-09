# T77 · Word 批注关键段落底纹高亮与修订视图兼容卡

> 状态：**待开发（迭代一 · 第 1 周快赢项）** ｜ 优先级：**P1** ｜ 前置基线：`v2.0.37`（394 pytest 全绿）
> 需求来源：产品演示会录音 `output/合同意见.m4a`（07:05~09:05）& 纪要二-1、二-4

---

## 1. 背景与业务痛点

1. **当前实现与缺口**：
   - `core/redline.py` 的 `inject_word_comments` 已实现在用户原版 `.docx` 合同上注入原生 OOXML 右侧批注气泡（`w:commentRangeStart` / `w:commentRangeEnd` / `w:commentReference`），并展示 `🔴/🟠/🟡 等级｜▸风险 / ▸建议 / ▸依据`（纪要二-4 能力已具备）。
   - 但 `core/redline.py` 当前明确“Word 侧不设底色”（仅 PDF 侧设置了高亮矩形），未给命中的 Word 正文加底纹或高亮。
2. **客户真实痛点**：
   - 客户在演示中点开 Word 批注后专门追问：**“这个能加底纹吗？”**；
   - 业务/销售/客户各方电脑上 Word 的「标记显示程度」设置不同（如默认的**精简修订 / 简单标记 Simple Markup** vs **全文修订 / 所有标记 All Markup**）：在精简模式下批注气泡常折叠成边栏小图标，没有底纹/高亮很容易漏看风险条款所在位置。

---

## 2. 核心目标与显式不做边界

### 核心目标
1. **命中原文增加柔和底纹/高亮**：在 `inject_word_comments` 切分并包裹 `Finding.quote` 对应的 `<w:r>` 节点区间时，同步为命中的关键文本注入可清晰阅读的背景底纹/高亮（按 `high` / `medium` / `low` 区分色彩等级）。
2. **全视图兼容（精简修订 / 全文修订）**：无论接收方在 Word / WPS 中开启「简单标记（精简修订）」「无标记」还是「所有标记（全文修订）」，关键风险段落的底纹均 100% 稳定显示，不因视图折叠而丢失风险定位。
3. **跨条款/多命中与原样式安全**：保留原 `<w:rPr>` 字体/字号/加粗/下划线样式，若同一段落被多条风险命中（优先级 `high > medium > low`），高危底纹不被低危覆盖。
4. **保持既有 Word 风险标注输出零退化**：三段式批注内容（风险提示、修改建议、依据）与全篇缺失首段兜底逻辑不变。

### 明确不做（边界守卫）
- **暂不默认开启强制原文改写（Track Changes `<w:ins>/<w:del>`）**：若后续商务试用确有“直接产出红线修订改稿（带删除线/插入条文）”诉求，作为独立可选参数/导出按钮在后续版本追加，不在本卡擅自篡改原合同正文文字。
- **不改 `INTERFACE.md` 锁定签名**：`inject_word_comments(src_docx_path, findings, out_docx_path=None, author='AI法务初审员') -> bytes` 原有位置参数与默认值严禁破坏。

---

## 3. 技术设计与改动明细

### §3.1 `core/redline.py` 底纹高亮注入设计
1. **配色策略（兼顾 Word 阅读对比度与等级区分）**：
   - 优先使用 `<w:rPr>` 下的 `<w:shd w:val="clear" w:color="auto" w:fill="..."/>`（自由度高、淡雅不刺眼、在打印与精简修订下均稳定保留），避免深色 `w:highlight` 遮糊黑色汉字：
     - `high`（高危）：浅红底纹 `#FCE4E4`（或淡玫瑰红，保证黑字清晰）
     - `medium`（中危）：浅橙底纹 `#FFF0DB`
     - `low`（低危）：浅黄底纹 `#FFFBE0`
   - *备选兼容性*：Word 中 `w:shd` 与 `w:highlight` 共存时 `w:highlight` 优先级更高；若原文档已自带 `w:shd`，记录权重仅升级不降级，或当原句已有强调底纹时叠加处理不报错。
2. **注入时机（复用现有切分链 `_try_attach_quote_in_paragraph`）**：
   - 在 `core/redline.py` 的 `_try_attach_quote_in_paragraph`（第 168-243 行）完成首尾 `<w:r>` 切分后，遍历从 `start_r_el` 到 `end_r_el`（含跨 Run 切分后的全部正文 `<w:r>` 节点，跳过 `CommentReference` 空运行节点）：
     - 为每个目标 `<w:r>` 调用辅助函数 `_apply_run_shading(r_el, severity)`，在其 `<w:rPr>` 中插入/更新 `<w:shd>`；
     - 为防止低级别风险覆盖同句的高级别底纹，在节点属性或内存集合中按 `SEVERITY_ORDER = {'high': 0, 'medium': 1, 'low': 2}` 比较（先按高→中→低排序注入，或跳过已着色更高危级别的 Run）。
3. **全局/全篇缺失类风险处理**：
   - `_is_global_finding` 或未命中片段走 `_attach_to_first_paragraph` 挂载在标题首段时，**不给整篇标题强行铺底纹**（或仅对具体匹配原文的条款加底纹），防止全篇缺失 3 条就把合同标题染花，保持页面整洁。
4. **Word 兼容性补强**：
   - 确保切分 Run 克隆 `_clone_run_with_text` 保留原始 `<w:rPr>` 后，新增 `<w:shd>` 遵循 OOXML `<w:rPr>` 子元素标准顺序（若存在 `<w:rFonts>`/`<w:b>`/`<w:sz>`/`<w:color>` 等，`w:shd` 置于合法 schema 顺序末尾或 `w:highlight` 之前，确保 Word / LibreOffice / WPS 零“文档需要修复”弹窗）。
   - 如需要为商务试用提供按需开关，可在 `inject_word_comments` 末尾增加可选关键字参数 `highlight_risks: bool = True`（默认开启，所有历史不传该参数的调用自动获得底纹高亮；`INTERFACE.md` 同步补记兼容尾参说明），以及预留后端 `/api/reports/{task_id}/redline` 可选查询参数。

### §3.2 扫描件 PDF Redline 回归确认
- 确认 `inject_pdf_highlights` 保持原有红/橙/黄高亮矩形 + 弹窗批注零退化；本卡只增强 `.docx` 侧。

---

## 4. 工程红线与兼容约束

1. **源文件逐字节只读**：`src_docx_path` 绝不就地覆盖，所有操作在内存 `BytesIO` 完成。
2. **禁止新增第三方库**：仅使用已白名单依赖 `python-docx`、`lxml`、`zipfile`。
3. **OOXML `<w:rPr>` 规范顺序**：插入 `<w:shd>` 时遵守 WordprocessingML Schema（置于 `w:color` / `w:sz` / `w:szCs` 之后、`w:u` 或末尾规范位，避免 Word 2016+/WPS 报格式修复）。
4. **表格单元格兼容**：合同中报价表/违约表内的 `<w:tc>` 段落 Run 同样经过 `_try_attach_quote_in_paragraph`，底纹注入需同步兼容表格内段落，且保持不破坏原有单元格底色表头（仅给匹配句子的 `<w:r>` 加字符级 `w:shd`，不改 `<w:tcPr>` 整格填充）。

---

## 5. 文件白名单

- **修改文件**：
  - `core/redline.py`（新增字符级底纹辅助函数并在切分包裹区间注入；保持原签名向后兼容）
  - `INTERFACE.md`（若末尾新增可选默认参数 `highlight_risks: bool = True`，同步登记兼容说明）
  - `tests/test_redline_t17.py`（或对应 Redline 测试文件：新增字符级底纹 XML 校验、高低危覆盖优先级校验、表格内命中校验、全篇缺失首段不染花校验）
- **文档同步**：`HANDOVER_V2.md`、`docs/cards/T77-...md`

---

## 6. 验收标准

1. **自动化测试**：
   - 新增单测覆盖：解析输出 `.docx` 的 `word/document.xml`，断言高/中/低危命中文本对应的 `<w:r>/<w:rPr>/<w:shd w:fill="...">` 正确存在（高 `#FCE4E4`、中 `#FFF0DB`、低 `#FFFBE0`）；
   - 同一句同时命中高危和低危时，高危底纹不被低危覆盖；
   - 表格单元格内匹配文本加字符级底纹而不破坏整表表头样式；
   - 全量后端测试 `.venv\Scripts\python -m pytest tests/ -q` 零回归通过。
2. **真实 Office / WPS 实机打开验收**：
   - 用真实合同导出的 Redline `.docx` 在 Microsoft Word / WPS 中打开，分别切换「简单标记（精简修订）」「所有标记（全文修订）」「无标记」三种视图：确认零报错弹窗、批注气泡完整、所有命中段落底纹清晰醒目。
