# T77 · Word 批注关键段落底纹高亮与修订视图兼容卡（修订版）

> 状态：**已编码并过自动化测试（迭代一 · 第 1 周快赢项，待 Word / WPS 实机复验后定版）** ｜ 优先级：**P1** ｜ 前置基线：`v2.0.38`（393 pytest 核心回归基线）
> 需求来源：产品演示会录音 `output/合同意见.m4a`（07:05~09:05）& 纪要二-1、二-4

---

## 1. 背景与业务痛点

1. **当前实现与缺口**：
   - `core/redline.py` 的 `inject_word_comments` 已实现在原版 `.docx` 合同上注入原生 OOXML 右侧批注气泡（`w:commentRangeStart` / `w:commentRangeEnd` / `w:commentReference`），并展示三段式内容（`🔴/🟠/🟡 等级｜▸风险 / ▸建议 / ▸依据`）。
   - 但目前仅 PDF 侧设置了高亮矩形，Word 侧尚未给命中的风险文本加字符级底纹。
2. **客户真实痛点**：
   - 客户在演示中点开 Word 批注后专门追问：**“这个能加底纹吗？”**；
   - 各方电脑上 Word / WPS 的「标记显示程度」设置不同（如默认的**简单标记 / 精简修订** vs **所有标记 / 全文修订**）：在精简模式下批注气泡常折叠为边栏小图标，正文没有底纹时容易漏看风险条款所在位置。

---

## 2. 核心目标与显式不做边界

### 核心目标
1. **命中原文增加柔和字符级底纹**：在 `inject_word_comments` 定位并切分包裹 `Finding.quote` 对应的 `<w:r>` 文本区间时，同步为命中的关键文本注入柔和背景底纹，按 `high` / `medium` / `low` 区分色彩等级。
2. **全视图稳定显示（精简修订 / 全文修订 / 无标记）**：因为 `<w:shd>` 属于正文 Run 样式而非修订气泡，无论接收方在 Word / WPS 中开启何种标记视图，命中条款底纹均保持清晰可见。
3. **跨 Run / 多风险重叠与原样式安全**：完整保留原 `<w:rPr>` 的字体、字号、加粗、下划线等格式；同一句被多条风险重叠命中时按 `high > medium > low` 优先级升级，低危不覆盖高危。
4. **单份导出与批量 ZIP 自动同步生效**：`backend/routers/reports.py` 的 `/api/reports/{task_id}/redline` 与 `/api/reports/export-zip` 均调用 `inject_word_comments`，默认开启底纹后两处出口自动同步获得该能力。

### 明确不做（边界守卫）
- **暂不默认改写原合同正文（Track Changes `<w:ins>/<w:del>`）**：若后续商务试用确有“直接生成带删除线/插入条文的修订改稿”诉求，另立独立可选导出项，不在本卡改动原合同文字。
- **保持 `INTERFACE.md` 锁定签名兼容**：`inject_word_comments(src_docx_path, findings, out_docx_path=None, author='AI法务初审员') -> bytes` 原有位置参数与默认值不得破坏（若无需开关可保持 4 参数原签名不动；如确需追加，仅允许在末尾新增可选关键字参数 `highlight_risks: bool = True` 并同步登记 `INTERFACE.md`）。

---

## 3. 技术设计与改动明细

### §3.1 `core/redline.py` 字符级底纹注入设计
1. **配色与优先级常量**：
   - 采用 `<w:rPr>` 下的 `<w:shd w:val="clear" w:color="auto" w:fill="..."/>`（淡雅不遮糊黑色汉字，打印与精简修订视图下均稳定显示）：
     - `high`（高危）：`FCE4E4`（浅玫瑰红）
     - `medium`（中危）：`FFF0DB`（浅暖橙）
     - `low`（低危）：`FFFBE0`（浅米黄）
   - 定义等级优先级映射 `SEVERITY_RANK = {'high': 0, 'medium': 1, 'low': 2}` 与反查表 `SHADING_FILL_RANK = {'FCE4E4': 0, 'FFF0DB': 1, 'FFFBE0': 2}`。
2. **精准遍历区间（避免误触批注标记节点）**：
   - 在 `_try_attach_quote_in_paragraph` 完成首尾 `<w:r>` 切分后，**直接遍历已过滤的 `text_runs[start_run_idx : end_run_idx + 1]`**（该列表天然只包含携带 `<w:t>` 的正文 Run，跳过之前插入的 `<w:commentRangeStart>` / `<w:commentRangeEnd>` / `CommentReference` 节点），对每个 Run 调用 `_apply_run_shading(r_el, severity)`。
   - **重叠命中处理**：若某 Run 已被前序风险着色（如中危 `FFF0DB`），后续高危风险命中其中一部分并触发 `_clone_run_with_text` 切分时，未重叠部分会自然保留原中危底纹，重叠部分经 `_apply_run_shading` 比较 `SHADING_FILL_RANK` 后升级为高危 `FCE4E4`；若后来的风险级别更低或相同，则跳过不降级。
   - **原文档样式兼容**：若原合同某 Run 已自带非空 `<w:highlight>`，不强制删除原高亮节点；若已有 `<w:shd>` 且 `w:fill` 属于我方三色则按优先级升级，若为 `auto`/`FFFFFF`/空则写入对应风险色，若为原合同自带的其他自定义底纹色（如重点灰底）则保留原底纹不覆盖。
3. **严格遵守 OOXML `<w:rPr>` Schema 子元素顺序**：
   - WordprocessingML 的 `CT_RPr` 对子元素顺序敏感，直接 `rPr.append(shd)` 在包含 `w:lang`/`w:eastAsianLayout`/`w:vertAlign`/`w:rtl`/`w:cs` 等属性的真实商业合同中可能触发 Word 弹窗提示“发现无法读取的内容”。
   - 在 `_apply_run_shading` 中按标准 Schema 位置插入 `<w:shd>`：若 `<w:rPr>` 内已存在 `w:shd` 则就地更新属性；否则查找首个属于后置元素集合 `{w:fitText, w:vertAlign, w:rtl, w:cs, w:em, w:lang, w:eastAsianLayout, w:specVanish, w:oMath, w:rPrChange}` 的子节点并在其之前插入（均不存在时追加至末尾）。
4. **全篇缺失与未命中兜底不染花标题**：
   - `_is_global_finding` 或未命中片段走 `_attach_to_first_paragraph` 挂载在文档首段时，**不调用 `_apply_run_shading`**，保持合同标题干净整洁。

### §3.2 扫描件 PDF Redline 回归确认
- `inject_pdf_highlights` 保持原有红/橙/黄高亮矩形 + 弹窗批注零退化；本卡只增强 `.docx` 侧。

---

## 4. 工程红线与兼容约束

1. **源文件逐字节只读**：`src_docx_path` 绝不就地覆盖，所有操作在内存 `BytesIO` 完成。
2. **零新增第三方依赖**：仅使用白名单内的 `python-docx`、`lxml`、`zipfile`。
3. **表格单元格兼容**：报价表/违约表内的 `<w:tc>` 段落已由 `_iter_all_paragraphs` 纳入匹配，本卡仅对命中的 `<w:r>` 写入字符级 `<w:shd>`，严禁改动 `<w:tcPr>` 整格底色。

---

## 5. 文件白名单

- **修改文件**：
  - `core/redline.py`（新增底纹常量、`_apply_run_shading` 及 `_try_attach_quote_in_paragraph` 注入调用）
  - `tests/test_redline.py`（新增高/中/低底纹 XML 校验、重叠命中高危不降级校验、`<w:rPr>` 含 `w:lang`/`w:eastAsianLayout`/`w:rPrChange` 时的元素顺序校验、原合同自带非三色底纹保留校验、表格内段落底纹校验、全篇缺失首段不加底纹校验）
  - `INTERFACE.md`（仅当末尾新增可选参数 `highlight_risks: bool = True` 时同步补记兼容说明）
- **文档同步**：`HANDOVER.md`

---

## 6. 验收标准

1. **自动化测试**：
   - `tests/test_redline.py` 解析输出 `.docx` 的 `word/document.xml`，断言高/中/低危对应 `<w:r>/<w:rPr>/<w:shd w:fill="...">` 为 `FCE4E4` / `FFF0DB` / `FFFBE0`；
   - 同句先后命中低危与高危（及高危与低危两种顺序），最终均保留高危 `FCE4E4`；
   - 包含 `w:eastAsianLayout`/`w:lang`/`w:rPrChange` 的 Run 注入后 `<w:shd>` 位于这些节点之前；原文档自带非三色自定义底纹（如 `D9D9D9`）时保持原底纹不被覆盖；
   - 表格单元格内匹配句子正确着色且 `<w:tcPr>` 原表头底色不受影响；全篇缺失挂载首段无新增 `<w:shd>`；
   - 全量后端测试 `.venv\Scripts\python -m pytest tests/ -q` 零回归通过。
2. **Office / WPS 实机验收**：
   - 用真实合同导出的 Redline `.docx` 在 Word 与 WPS 中打开，切换「简单标记（精简修订）」「所有标记（全文修订）」「无标记」三种视图：无“文档需要修复”弹窗、右侧批注气泡完整、命中风险正文底纹清晰可读。

---

## 7. 验收记录（2026-12-09 · 自动化测试已过，待实机复验）

- **改动文件**：`core/redline.py`、`tests/test_redline.py`（`inject_word_comments` 保持 4 参数原签名，`INTERFACE.md` 零改动）。
- **定向单测**：`.venv\Scripts\python -m pytest tests/test_redline.py -v` → **19 passed**（原 15 项零退化 + T77 新增 4 项底纹/优先级/Schema 顺序/自定义底纹/表格与首段保护用例全部通过）。
- **前端构建**：`npm --prefix frontend run build`（`vue-tsc --noEmit && vite build`）→ **1866 模块零错误**。
- **全量后端回归**：`.venv\Scripts\python -m pytest tests/ -q` → **392 passed** + 5 项既有缺 `PRIVATE_API_KEY` 环境配置项（较 `v2.0.38` 388 passed + 5 基线净增 4 项）。
- **待闭环项**：§6.2 Office / WPS 实机打开真实合同 Redline `.docx` 验证三视图与无报错弹窗（待实机确认后再定版本号与 commit）。