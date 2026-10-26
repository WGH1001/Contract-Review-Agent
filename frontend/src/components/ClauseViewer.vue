<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import type { ClauseBlock, FindingOut, SeverityLevel } from '@/api/types'

const props = defineProps<{
  clauses?: ClauseBlock[]
  findings: FindingOut[]
  selectedClauseNo?: string | null
  contractName?: string
}>()

const emit = defineEmits<{
  (e: 'select-clause', clauseNo: string | null): void
}>()

// E4 Redline 原生批注气泡预览开关（默认开启）
const showRedlineBubbles = ref<boolean>(true)
const searchKeyword = ref<string>('')
const clauseContainerRef = ref<HTMLElement | null>(null)

const SEVERITY_ZH: Record<SeverityLevel, string> = {
  high: '高',
  medium: '中',
  low: '低',
}

/**
 * T54 摘录窗口尾部半句/跨款截断观感修复：
 * 规则引擎固定 ±25 字上下文窗口可能把下一款开头（如真实-01 第十二条末的 "3、诉"）或半句残尾带入 quote。
 * 此函数按整句/整款边界剥离尾部跨款编号残片并显式补齐 "…" 省略号，避免视觉上像切错条款。
 */
function formatQuoteExcerpt(rawQuote?: string | null): string {
  let s = (rawQuote || '').trim()
  if (!s) return ''
  const orig = s

  // 1. 若摘录尾部（前文已有至少 6 字）出现下一款/下一条的编号起头残片（如 "3、诉"、"\n3、诉"、"（三）争"、"第十三条 违"），裁掉尾部残片
  s = s
    .replace(
      /^([\s\S]{6,}?)(?:[\r\n]+|\s+|[。！？；，,：:])?\s*(?:(?:[0-9]{1,2}|[一二三四五六七八九十]{1,3}|[（(][0-9一二三四五六七八九十]{1,3}[)）])[、.．]|第[零一二三四五六七八九十百0-9]{1,5}[条章节])\s*[^。！？；\r\n]{0,8}$/,
      '$1',
    )
    .trim()

  // 2. 若包含完整句号/分号（前文至少 6 字），且句末标点之后仅剩极短的半句残尾（1~6 字且无完结标点），按整句边界截断
  const sentMatch = s.match(/^([\s\S]{6,}[。！？；])\s*([^。！？；\r\n]{1,6})$/)
  if (sentMatch && sentMatch[1]) {
    s = sentMatch[1].trim()
  }

  // 3. 若尾部被裁切或未以完结标点/空白占位符收尾，显式补齐 "…" 省略号
  if (!/[。！？；…”」》）)_＿】]$/.test(s) || (s !== orig && !s.endsWith('…'))) {
    s = `${s}…`
  }
  return s
}

/**
 * 若父组件传入了 clauses 数组则直接使用；否则根据 findings 按条款聚合构建可溯源原文块，
 * 确保每条 finding.quote 均能在对应条款块中以 <mark> 精确标红并挂载 Redline 批注气泡。
 */
const normalizedClauses = computed<ClauseBlock[]>(() => {
  if (props.clauses && props.clauses.length > 0) {
    return props.clauses
  }
  const map = new Map<string, { quotes: string[]; categories: Set<string>; minPos: number }>()
  for (const f of props.findings) {
    const cno = (f.clause_no || '首部').trim()
    if (!map.has(cno)) {
      map.set(cno, {
        quotes: [],
        categories: new Set<string>(),
        minPos: f.pos >= 0 ? f.pos : 999999,
      })
    }
    const entry = map.get(cno)!
    if (f.pos >= 0 && f.pos < entry.minPos) {
      entry.minPos = f.pos
    }
    if (f.category) {
      entry.categories.add(f.category)
    }
    const displayQuote = formatQuoteExcerpt(f.quote)
    if (displayQuote && !entry.quotes.includes(displayQuote)) {
      entry.quotes.push(displayQuote)
    }
  }

  const blocks: Array<ClauseBlock & { order: number }> = []
  for (const [cno, info] of map.entries()) {
    const catTitle = Array.from(info.categories).join(' / ') || (cno === '全篇' ? '合同全篇完备性审查' : '合同核心条款')
    const combinedText =
      info.quotes.length > 0
        ? info.quotes.map((q) => `「${q}」`).join(' ； ')
        : cno === '全篇'
          ? '（全篇缺失类风险审查项：全文未检索到该必备保护条款约定，按 T17 Redline 规范自动挂载于文档首段全局批注）'
          : '（该条款命中风险规则，详见下方批注气泡）'
    blocks.push({
      clause_no: cno,
      title: catTitle,
      text: combinedText,
      order: cno === '全篇' ? -1 : info.minPos,
    })
  }

  blocks.sort((a, b) => a.order - b.order)
  return blocks.map(({ clause_no, title, text }) => ({ clause_no, title, text }))
})

const filteredClauses = computed<ClauseBlock[]>(() => {
  const kw = searchKeyword.value.trim().toLowerCase()
  if (!kw) return normalizedClauses.value
  return normalizedClauses.value.filter(
    (c) =>
      c.clause_no.toLowerCase().includes(kw) ||
      c.title.toLowerCase().includes(kw) ||
      c.text.toLowerCase().includes(kw),
  )
})

function getFindingsForClause(clauseNo: string): FindingOut[] {
  return props.findings.filter((f) => (f.clause_no || '首部').trim() === clauseNo)
}

function getActiveFindingsCount(clauseNo: string): number {
  return getFindingsForClause(clauseNo).filter((f) => f.status !== 'suppressed').length
}

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
}

/**
 * 在条款文本中将所有命中 finding.quote 子串用 <mark class="hl-quote"> 包裹标红
 */
function renderHighlightedClauseText(clause: ClauseBlock): string {
  let html = escapeHtml(clause.text)
  const clauseFindings = getFindingsForClause(clause.clause_no)
  const quotes = clauseFindings
    .map((f) => ({
      rawQuote: (f.quote || '').trim(),
      formattedQuote: formatQuoteExcerpt(f.quote),
      suppressed: f.status === 'suppressed',
    }))
    .filter((q) => q.rawQuote.length > 0)
    .sort((a, b) => b.rawQuote.length - a.rawQuote.length)

  for (const item of quotes) {
    const markCls = item.suppressed ? 'hl-quote suppressed-mark' : 'hl-quote'
    const escapedFormatted = escapeHtml(item.formattedQuote)
    const escapedRaw = escapeHtml(item.rawQuote)
    if (escapedFormatted && html.includes(escapedFormatted)) {
      html = html.split(escapedFormatted).join(`<mark class="${markCls}">${escapedFormatted}</mark>`)
    } else if (escapedRaw && html.includes(escapedRaw)) {
      html = html.split(escapedRaw).join(`<mark class="${markCls}">${escapedRaw}</mark>`)
    }
  }
  return html
}

function handleClickClause(clauseNo: string): void {
  const next = props.selectedClauseNo === clauseNo ? null : clauseNo
  emit('select-clause', next)
}

function scrollToClause(clauseNo: string): void {
  if (!clauseContainerRef.value) return
  const target = clauseContainerRef.value.querySelector(
    `[data-clause="${CSS.escape(clauseNo)}"]`,
  ) as HTMLElement | null
  if (target) {
    target.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }
}

watch(
  () => props.selectedClauseNo,
  (newClause) => {
    if (newClause) {
      scrollToClause(newClause)
    }
  },
)

defineExpose({
  scrollToClause,
})
</script>

<template>
  <div class="clause-viewer-pane cra-card">
    <!-- 窗格头部：标题 + E4 Redline 原生批注气泡预览开关 -->
    <div class="pane-hd">
      <div class="pt">
        <span>📖 合同原文与命中溯源</span>
        <span v-if="selectedClauseNo" class="filter-pill" @click="emit('select-clause', null)">
          定位：{{ selectedClauseNo }} ✕
        </span>
      </div>

      <label class="redline-toggle-wrap" title="开启后在命中 Quote 旁实时预览 Word OOXML 修订批注气泡">
        <span
          class="tg"
          :class="{ on: showRedlineBubbles }"
          @click.prevent="showRedlineBubbles = !showRedlineBubbles"
        ></span>
        <span class="toggle-text">👀 预览 Word Redline 原生批注气泡</span>
      </label>
    </div>

    <!-- 条款内快速定位搜索框 -->
    <div class="clause-search-bar">
      <el-input
        v-model="searchKeyword"
        size="small"
        clearable
        placeholder="🔍 检索条款编号或原文摘录关键字…"
      />
    </div>

    <!-- 条款列表容器 -->
    <div
      ref="clauseContainerRef"
      class="clause-scroll-list"
      :class="{ 'show-redline': showRedlineBubbles }"
    >
      <el-empty
        v-if="filteredClauses.length === 0"
        description="本合同未检出风险命中条款，文本完备合规 ✓"
      />

      <div
        v-for="clause in filteredClauses"
        :key="clause.clause_no"
        :data-clause="clause.clause_no"
        class="clause-item"
        :class="{
          hit: getActiveFindingsCount(clause.clause_no) > 0,
          'active-clause': selectedClauseNo === clause.clause_no,
        }"
        @click="handleClickClause(clause.clause_no)"
      >
        <div class="clause-header-line">
          <span class="cn">{{ clause.clause_no }}</span>
          <span class="ctitle">{{ clause.title }}</span>
          <span v-if="getActiveFindingsCount(clause.clause_no) > 0" class="cb">
            ● 命中 {{ getActiveFindingsCount(clause.clause_no) }} 处风险
          </span>
          <span
            v-else-if="getFindingsForClause(clause.clause_no).length > 0"
            class="cb suppressed-cb"
          >
            已抑制误报
          </span>
        </div>

        <!-- 条款正文（含 <mark class="hl-quote"> 标红） -->
        <div class="ctext" v-html="renderHighlightedClauseText(clause)"></div>

        <!-- ★ E4 Word Redline 原生批注气泡预览（旗舰版三段式结构 + 连接线） -->
        <div
          v-for="f in getFindingsForClause(clause.clause_no)"
          :key="f.id"
          class="redline-bubble"
          :class="[f.severity, { 'suppressed-bubble': f.status === 'suppressed' }]"
          @click.stop
        >
          <div class="bubble-connector">↖ 指向原文批注锚点</div>
          <div class="rb-hd">
            <span class="rb-title">
              💬
              <template v-if="clause.clause_no === '全篇'">[全篇] </template>
              【{{ SEVERITY_ZH[f.severity] || '高' }}风险 · {{ f.rule_name }}】
            </span>
            <span v-if="f.status === 'suppressed'" class="rb-status-tag supp">
              🚫 已抑制误报
            </span>
            <span v-else-if="f.status === 'confirmed'" class="rb-status-tag conf">
              ✓ 已人工确认
            </span>
            <span v-else class="rb-author">AI法务初审员 · w:id="{{ f.id }}"</span>
          </div>

          <div class="rb-body-line">
            <b>风险说明：</b>{{ f.message }}
          </div>
          <div v-if="f.suggestion" class="rb-body-line rb-sugg">
            <b>修改建议：</b>{{ f.suggestion }}
          </div>
          <div v-if="f.legal_basis" class="rb-body-line rb-basis">
            <b>法律依据：</b>{{ f.legal_basis }}
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.clause-viewer-pane {
  padding: 16px;
  margin-bottom: 0;
  display: flex;
  flex-direction: column;
}

.pane-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  border-bottom: 1px solid var(--line);
  padding-bottom: 10px;
  margin-bottom: 10px;
  gap: 8px;
  flex-wrap: wrap;
}

.pane-hd .pt {
  font-size: 13.5px;
  font-weight: 800;
  color: var(--navy);
  display: flex;
  align-items: center;
  gap: 8px;
}

.filter-pill {
  font-size: 11px;
  background: var(--blue-soft);
  color: var(--blue);
  padding: 2px 8px;
  border-radius: 99px;
  cursor: pointer;
}

.redline-toggle-wrap {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  cursor: pointer;
  user-select: none;
}

.toggle-text {
  font-size: 12px;
  font-weight: 700;
  color: var(--red);
}

/* 旗舰版 .tg 胶囊开关 */
.tg {
  position: relative;
  width: 36px;
  height: 19px;
  background: #cbd5e1;
  border-radius: 99px;
  cursor: pointer;
  transition: 0.2s;
  flex-shrink: 0;
  display: inline-block;
}

.tg.on {
  background: var(--blue);
}

.tg::after {
  content: '';
  position: absolute;
  top: 2px;
  left: 2px;
  width: 15px;
  height: 15px;
  background: #ffffff;
  border-radius: 50%;
  transition: 0.2s;
}

.tg.on::after {
  left: 19px;
}

.clause-search-bar {
  margin-bottom: 10px;
}

.clause-scroll-list {
  max-height: 640px;
  overflow-y: auto;
  padding-right: 4px;
}

.clause-item {
  font-size: 12.5px;
  padding: 11px 13px;
  border-radius: 9px;
  cursor: pointer;
  border: 1px solid var(--line);
  margin-bottom: 10px;
  transition: all 0.15s;
  background: #ffffff;
  position: relative;
}

.clause-item:hover {
  background: #f8fafc;
}

.clause-item.hit {
  background: #fffafb;
  border-color: #fecdd3;
}

.clause-item.active-clause {
  border-color: var(--blue);
  box-shadow: 0 0 0 2px rgba(37, 99, 235, 0.16);
}

.clause-header-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.cn {
  font-weight: 800;
  color: var(--navy);
  font-size: 13px;
}

.ctitle {
  font-weight: 600;
  color: var(--txt-sec);
  font-size: 12px;
}

.cb {
  margin-left: auto;
  font-size: 11px;
  font-weight: 700;
  color: var(--red);
  background: #fee2e2;
  padding: 1px 8px;
  border-radius: 99px;
}

.cb.suppressed-cb {
  color: var(--mut);
  background: #f1f5f9;
}

.ctext {
  color: #334155;
  margin-top: 6px;
  line-height: 1.68;
  word-break: break-word;
}

:deep(.hl-quote) {
  background: #fef08a;
  color: #991b1b;
  padding: 1px 5px;
  border-radius: 4px;
  border-bottom: 2px solid var(--red);
  font-weight: 700;
}

:deep(.hl-quote.suppressed-mark) {
  background: #e2e8f0;
  color: #64748b;
  border-bottom-color: #94a3b8;
  text-decoration: line-through;
}

/* Word 原生右侧 OOXML 批注气泡预览样式（旗舰版还原） */
.redline-bubble {
  margin-top: 9px;
  margin-left: 14px;
  padding: 9px 12px;
  background: #ffffff;
  border: 1px solid #fda4af;
  border-left: 4px solid var(--red);
  border-radius: 8px;
  font-size: 11.5px;
  color: var(--txt);
  display: none;
  box-shadow: var(--shadow-sm);
  position: relative;
}

.redline-bubble.medium {
  border-color: #fdba74;
  border-left-color: var(--orange);
}

.redline-bubble.low {
  border-color: #fde68a;
  border-left-color: var(--amber);
}

.redline-bubble.suppressed-bubble {
  background: #f8fafc;
  border-color: #cbd5e1;
  border-left-color: #94a3b8;
  opacity: 0.72;
}

.show-redline .redline-bubble {
  display: block;
  animation: craFadeIn 0.2s ease-out;
}

.bubble-connector {
  font-size: 10px;
  color: var(--red);
  font-weight: 700;
  margin-bottom: 3px;
}

.redline-bubble.suppressed-bubble .bubble-connector {
  color: var(--mut);
}

.rb-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
  flex-wrap: wrap;
}

.rb-title {
  font-weight: 800;
  color: #881337;
}

.redline-bubble.medium .rb-title {
  color: #9a3412;
}

.redline-bubble.low .rb-title {
  color: #92400e;
}

.redline-bubble.suppressed-bubble .rb-title {
  color: var(--mut);
  text-decoration: line-through;
}

.rb-author {
  font-size: 10.5px;
  color: var(--mut);
  font-family: Consolas, monospace;
}

.rb-status-tag {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 7px;
  border-radius: 99px;
}

.rb-status-tag.supp {
  background: #e2e8f0;
  color: #475569;
}

.rb-status-tag.conf {
  background: #dcfce7;
  color: #15803d;
}

.rb-body-line {
  margin-top: 3px;
  line-height: 1.5;
  color: var(--txt-sec);
}

.rb-sugg {
  color: #166534;
  background: var(--green-soft);
  padding: 3px 7px;
  border-radius: 5px;
  margin-top: 4px;
}

.rb-basis {
  color: var(--mut);
  font-size: 11px;
}
</style>