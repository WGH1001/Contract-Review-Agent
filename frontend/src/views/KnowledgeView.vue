<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'

import { knowledgeApi } from '@/api'
import type {
  StatuteItem,
  StatuteSortBy,
  StatuteSortOrder,
  TemplateMetaItem,
  TemplateUploadResponse,
} from '@/api/types'
import { useAuthStore } from '@/stores/auth'

const router = useRouter()
const authStore = useAuthStore()

// 顶部模式切换：statutes（法规条文库）| templates（我方标准合同模板）
const activeTab = ref<'statutes' | 'templates'>('statutes')

// ── 1. 法规条文库状态 ─────────────────────────────────────────────
const loadingStatutes = ref<boolean>(false)
const keywordFilter = ref<string>('')
const lawFilter = ref<string>('')
const statutesList = ref<StatuteItem[]>([])
const availableLaws = ref<string[]>([])
const statutesMeta = ref<{ count?: number; updated_at?: string; source?: string }>({})
const currentPage = ref<number>(1)
const pageSize = ref<number>(15)
const statuteSortBy = ref<StatuteSortBy>('created_at')
const statuteSortOrder = ref<StatuteSortOrder>('desc')

const statuteSortOptions = [
  { label: '添加时间', value: 'created_at' },
  { label: '修改时间', value: 'updated_at' },
  { label: '法规名称', value: 'law' },
  { label: '主旨简称', value: 'title' },
]

const pagedStatutes = computed<StatuteItem[]>(() => {
  const start = (currentPage.value - 1) * pageSize.value
  return statutesList.value.slice(start, start + pageSize.value)
})

// 新增/编辑单条法条弹窗状态
const statuteDialogVisible = ref<boolean>(false)
const isEditingStatute = ref<boolean>(false)
const savingStatute = ref<boolean>(false)
const targetLawOrig = ref<string>('')
const targetArticleOrig = ref<string>('')
const keywordsInputStr = ref<string>('')
const statuteForm = ref<StatuteItem>({
  law: '《中华人民共和国民法典》',
  article: '',
  title: '',
  keywords: [],
  content: '',
})

// JSON 批量导入弹窗状态
const importDialogVisible = ref<boolean>(false)
const importingBatch = ref<boolean>(false)
const importMode = ref<'append' | 'replace'>('append')
const importJsonText = ref<string>('')
const fileInputRef = ref<HTMLInputElement | null>(null)

// ── 2. 标准合同模板在线维护与 T52 自定义上传状态 ─────────────────
const loadingTemplates = ref<boolean>(false)
const savingTemplate = ref<boolean>(false)
const templatesMetaList = ref<TemplateMetaItem[]>([])
const selectedTemplateKey = ref<string>('采购')
const templateFilename = ref<string>('标准采购合同.md')
const templateUpdatedAt = ref<string | null>(null)
const templateContent = ref<string>('')
const templateOrigSnapshot = ref<string>('')

// T52 上传新模板弹窗状态
const uploadTplDialogVisible = ref<boolean>(false)
const uploadingTemplate = ref<boolean>(false)
const uploadTplType = ref<string>('')
const uploadSelectedFile = ref<File | null>(null)
const uploadResultStats = ref<TemplateUploadResponse | null>(null)

const isTemplateDirty = computed<boolean>(() => {
  return templateContent.value !== templateOrigSnapshot.value
})

const currentTemplateMeta = computed<TemplateMetaItem | undefined>(() => {
  return templatesMetaList.value.find((item) => item.type === selectedTemplateKey.value)
})

const parsedTemplateClauses = computed<Array<{ title: string; body: string }>>(() => {
  const raw = (templateContent.value || '').trim()
  if (!raw) return []
  const lines = raw.split(/\r?\n/)
  const blocks: Array<{ title: string; body: string }>[] = []
  const resultBlocks: Array<{ title: string; body: string }> = []
  void blocks
  let currentTitle = '模板首部说明'
  let currentLines: string[] = []

  for (const line of lines) {
    const trimmed = line.trim()
    if (/^(?:#+\s*)?第[零一二三四五六七八九十百千万0-9]+[条章节]/.test(trimmed)) {
      if (currentLines.length > 0) {
        resultBlocks.push({ title: currentTitle, body: currentLines.join('\n').trim() })
      }
      currentTitle = trimmed.replace(/^#+\s*/, '')
      currentLines = []
    } else {
      currentLines.push(line)
    }
  }
  if (currentLines.length > 0) {
    resultBlocks.push({ title: currentTitle, body: currentLines.join('\n').trim() })
  }
  return resultBlocks
})

// ── 法规条文 CRUD 与导入方法 ──────────────────────────────────────
async function fetchStatutes(): Promise<void> {
  if (!authStore.isAdmin) return
  loadingStatutes.value = true
  try {
    const res = await knowledgeApi.listStatutes({
      keyword: keywordFilter.value.trim() || undefined,
      law: lawFilter.value.trim() || undefined,
      sort_by: statuteSortBy.value,
      order: statuteSortOrder.value,
    })
    statutesList.value = res.items || []
    availableLaws.value = res.available_laws || []
    statutesMeta.value = res.meta || {}
    currentPage.value = 1
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '加载法规库列表失败')
  } finally {
    loadingStatutes.value = false
  }
}

function handleSearchStatutes(): void {
  currentPage.value = 1
  fetchStatutes()
}

function handleStatuteSortChange(): void {
  currentPage.value = 1
  fetchStatutes()
}

function toggleStatuteSortOrder(): void {
  statuteSortOrder.value =
    statuteSortOrder.value === 'desc' ? 'asc' : 'desc'
  handleStatuteSortChange()
}

function openAddStatuteDialog(): void {
  isEditingStatute.value = false
  targetLawOrig.value = ''
  targetArticleOrig.value = ''
  keywordsInputStr.value = ''
  statuteForm.value = {
    law: '《中华人民共和国民法典》',
    article: '',
    title: '',
    keywords: [],
    content: '',
  }
  statuteDialogVisible.value = true
}

function openEditStatuteDialog(row: StatuteItem): void {
  isEditingStatute.value = true
  targetLawOrig.value = row.law
  targetArticleOrig.value = row.article
  keywordsInputStr.value = (row.keywords || []).join('，')
  statuteForm.value = {
    law: row.law,
    article: row.article,
    title: row.title,
    keywords: [...(row.keywords || [])],
    content: row.content,
  }
  statuteDialogVisible.value = true
}

async function handleSaveStatute(): Promise<void> {
  if (savingStatute.value) return
  const law = statuteForm.value.law.trim()
  const article = statuteForm.value.article.trim()
  const title = statuteForm.value.title.trim()
  const content = statuteForm.value.content.trim()

  if (!law || !article || !title || !content) {
    ElMessage.warning('请完整填写法规名称、条文号、主旨简称与条文正文')
    return
  }

  const parsedKeywords = keywordsInputStr.value
    .split(/[,，;；\s]+/)
    .map((s) => s.trim())
    .filter((s) => s.length > 0)

  savingStatute.value = true
  try {
    if (isEditingStatute.value) {
      const res = await knowledgeApi.updateStatute({
        law,
        article,
        target_law: targetLawOrig.value,
        target_article: targetArticleOrig.value,
        title,
        keywords: parsedKeywords,
        content,
      })
      ElMessage.success(res.message || '法条已更新并热刷新 BM25 索引')
    } else {
      const res = await knowledgeApi.addStatute({
        law,
        article,
        title,
        keywords: parsedKeywords,
        content,
      })
      ElMessage.success(res.message || '新法条已入库并热刷新 BM25 索引')
    }
    statuteDialogVisible.value = false
    await fetchStatutes()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '保存法条失败')
  } finally {
    savingStatute.value = false
  }
}

async function handleDeleteStatute(row: StatuteItem): Promise<void> {
  try {
    await ElMessageBox.confirm(
      `确定要从知识库中删除「${row.law} ${row.article}（${row.title}）」吗？删除前系统将自动备份旧版文件。`,
      '删除法条确认',
      {
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
    const res = await knowledgeApi.deleteStatute(row.law, row.article)
    ElMessage.success(res.message || '已删除法条并刷新检索索引')
    await fetchStatutes()
  } catch (err: unknown) {
    if (err === 'cancel' || err === 'close') return
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    if (axiosErr?.response?.data?.detail || axiosErr?.message) {
      ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '删除法条失败')
    }
  }
}

function openBatchImportDialog(): void {
  importMode.value = 'append'
  importJsonText.value = ''
  importDialogVisible.value = true
}

function triggerJsonFileSelect(): void {
  fileInputRef.value?.click()
}

function handleJsonFileChange(e: Event): void {
  const input = e.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  const reader = new FileReader()
  reader.onload = () => {
    importJsonText.value = String(reader.result || '')
    ElMessage.info(`已读取文件「${file.name}」，请核对后点击确认导入`)
  }
  reader.readAsText(file, 'utf-8')
  input.value = ''
}

function fillSampleImportJson(): void {
  const sample: StatuteItem[] = [
    {
      law: '《中华人民共和国招标投标法》',
      article: '第四十六条',
      title: '按招标文件订立书面合同',
      keywords: ['招标投标', '中标通知书', '三十日', '阴阳合同'],
      content:
        '招标人和中标人应当自中标通知书发出之日起三十日内，按照招标文件和中标人的投标文件订立书面合同。招标人和中标人不得再行订立背离合同实质性内容的其他协议。',
    },
  ]
  importJsonText.value = JSON.stringify(sample, null, 2)
}

async function handleConfirmBatchImport(): Promise<void> {
  if (importingBatch.value) return
  const raw = importJsonText.value.trim()
  if (!raw) {
    ElMessage.warning('请粘贴或选择要导入的法条 JSON 内容')
    return
  }

  let parsedArticles: StatuteItem[] = []
  try {
    const parsed = JSON.parse(raw) as unknown
    if (Array.isArray(parsed)) {
      parsedArticles = parsed as StatuteItem[]
    } else if (
      parsed &&
      typeof parsed === 'object' &&
      Array.isArray((parsed as { articles?: unknown }).articles)
    ) {
      parsedArticles = (parsed as { articles: StatuteItem[] }).articles
    } else {
      throw new Error('JSON 须为条文数组 [...] 或包含 articles 数组的对象 {"articles": [...]}')
    }
  } catch (err: unknown) {
    const msg = err instanceof Error ? err.message : 'JSON 语法错误'
    ElMessage.error(`JSON 解析失败：${msg}`)
    return
  }

  if (parsedArticles.length === 0) {
    ElMessage.warning('解析出的法条列表为空')
    return
  }

  importingBatch.value = true
  try {
    const res = await knowledgeApi.batchImportStatutes({
      mode: importMode.value,
      articles: parsedArticles,
    })
    ElMessage.success(
      `成功导入 ${res.imported_count} 条法条，当前知识库共 ${res.total_count} 条（BM25 索引已实时重建）`,
    )
    importDialogVisible.value = false
    await fetchStatutes()
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '批量导入法条失败')
  } finally {
    importingBatch.value = false
  }
}

// ── 标准合同模板维护与 T52 自定义上传/删除方法 ────────────────────
async function fetchTemplatesListAndDetail(targetKey?: string): Promise<void> {
  if (!authStore.isAdmin) return
  loadingTemplates.value = true
  try {
    const listRes = await knowledgeApi.listTemplates()
    templatesMetaList.value = listRes.items || []
    const availableKeys = templatesMetaList.value.map((t) => t.type)
    let keyToLoad = targetKey || selectedTemplateKey.value || '采购'
    if (availableKeys.length > 0 && !availableKeys.includes(keyToLoad)) {
      keyToLoad = availableKeys[0]
    }
    selectedTemplateKey.value = keyToLoad

    const detail = await knowledgeApi.getTemplateDetail(keyToLoad)
    templateFilename.value = detail.filename
    templateUpdatedAt.value = detail.updated_at
    templateContent.value = detail.content
    templateOrigSnapshot.value = detail.content
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '读取标准合同模板失败')
  } finally {
    loadingTemplates.value = false
  }
}

async function handleSelectTemplateChange(newKey: string): Promise<void> {
  if (newKey === selectedTemplateKey.value) return
  if (isTemplateDirty.value) {
    try {
      await ElMessageBox.confirm(
        '当前模板有尚未保存的修改，切换模板将丢弃未保存内容，是否继续？',
        '未保存修改提醒',
        {
          confirmButtonText: '放弃修改并切换',
          cancelButtonText: '留在本模板',
          type: 'warning',
        },
      )
    } catch {
      return
    }
  }
  await fetchTemplatesListAndDetail(newKey)
}

async function handleSaveTemplate(): Promise<void> {
  if (savingTemplate.value) return
  const clean = templateContent.value.trim()
  if (!clean) {
    ElMessage.warning('模板 Markdown 内容不能为空')
    return
  }
  savingTemplate.value = true
  try {
    const res = await knowledgeApi.updateTemplate(selectedTemplateKey.value, templateContent.value)
    templateOrigSnapshot.value = templateContent.value
    ElMessage.success(res.message || '标准合同模板已保存并自动备份')
    await fetchTemplatesListAndDetail(selectedTemplateKey.value)
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '保存标准模板失败')
  } finally {
    savingTemplate.value = false
  }
}

function openUploadTemplateDialog(): void {
  uploadTplType.value = ''
  uploadSelectedFile.value = null
  uploadResultStats.value = null
  uploadTplDialogVisible.value = true
}

function handleUploadFileSelect(uploadFile: { raw?: File; name?: string }): void {
  if (uploadFile && uploadFile.raw) {
    uploadSelectedFile.value = uploadFile.raw
    // 若尚未填写类型名称，根据文件名智能推荐（剥离前缀“标准”与尾部“合同/范本”）
    if (!uploadTplType.value.trim() && uploadFile.name) {
      const stem = uploadFile.name.replace(/\.[^.]+$/, '').trim()
      const cleaned = stem
        .replace(/^标准/, '')
        .replace(/(?:合同|协议|范本|模板)+$/, '')
        .trim()
      if (cleaned && cleaned.length <= 16) {
        uploadTplType.value = cleaned
      }
    }
  }
}

function handleUploadFileRemove(): void {
  uploadSelectedFile.value = null
}

async function handleConfirmUploadTemplate(): Promise<void> {
  if (uploadingTemplate.value) return
  const rawType = uploadTplType.value.trim()
  if (!rawType) {
    ElMessage.warning('请输入合同模板类型名称（如：租赁、技术开发、劳务外包）')
    return
  }
  if (!uploadSelectedFile.value) {
    ElMessage.warning('请选择要上传的合同范本文件（.docx / .pdf / .md / .txt）')
    return
  }

  const fd = new FormData()
  fd.append('type', rawType)
  fd.append('file', uploadSelectedFile.value)

  uploadingTemplate.value = true
  try {
    const res = await knowledgeApi.uploadTemplate(fd)
    uploadResultStats.value = res
    ElMessage.success(res.message || `模板「${res.type}」上传解析成功`)
    await fetchTemplatesListAndDetail(res.type)
  } catch (err: unknown) {
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '上传并解析模板失败')
  } finally {
    uploadingTemplate.value = false
  }
}

async function handleDeleteCustomTemplate(tpl: TemplateMetaItem): Promise<void> {
  if (tpl.is_builtin) {
    ElMessage.warning('系统内置标准模板受保护不可删除')
    return
  }
  try {
    await ElMessageBox.confirm(
      `确定要删除自定义标准模板「${tpl.name}（类型：${tpl.type}）」吗？删除前系统将自动备份至 backup/ 目录。`,
      '删除自定义模板确认',
      {
        confirmButtonText: '确认删除',
        cancelButtonText: '取消',
        type: 'warning',
      },
    )
    const res = await knowledgeApi.deleteTemplate(tpl.type)
    ElMessage.success(res.message || `已删除自定义模板「${tpl.type}」`)
    const nextKey = selectedTemplateKey.value === tpl.type ? '采购' : selectedTemplateKey.value
    await fetchTemplatesListAndDetail(nextKey)
  } catch (err: unknown) {
    if (err === 'cancel' || err === 'close') return
    const axiosErr = err as { response?: { data?: { detail?: string } }; message?: string }
    if (axiosErr?.response?.data?.detail || axiosErr?.message) {
      ElMessage.error(axiosErr?.response?.data?.detail || axiosErr?.message || '删除自定义模板失败')
    }
  }
}

function handleTabSwitch(tab: 'statutes' | 'templates'): void {
  activeTab.value = tab
  if (tab === 'templates' && templatesMetaList.value.length === 0) {
    fetchTemplatesListAndDetail('采购')
  }
}

onMounted(() => {
  if (authStore.isAdmin) {
    fetchStatutes()
  }
})
</script>

<template>
  <div class="page-container knowledge-page">
    <!-- 顶部标题与双资产切换导航 -->
    <div class="page-hd">
      <div>
        <h1>法规条文与标准合同模板知识库</h1>
        <div class="sub">
          在线维护法规条文库与我方标准合同模板 · 保存即自动备份并实时同步检索索引
        </div>
      </div>

      <div v-if="authStore.isAdmin" class="hd-controls">
        <el-radio-group
          :model-value="activeTab"
          size="default"
          @change="(val: string | number | boolean | undefined) => handleTabSwitch(val as 'statutes' | 'templates')"
        >
          <el-radio-button value="statutes">
            法规条文库 ({{ statutesList.length || statutesMeta.count || 65 }} 条)
          </el-radio-button>
          <el-radio-button value="templates">
            我方标准合同模板 ({{ templatesMetaList.length || 3 }} 套)
          </el-radio-button>
        </el-radio-group>
      </div>
    </div>

    <!-- 权限守卫：非 admin 渲染 403 无权限页（对齐 AuditLogView 模式） -->
    <div v-if="!authStore.isAdmin" class="cra-card forbidden-card">
      <el-result
        icon="error"
        title="403 权限不足"
        sub-title="法规与标准模板知识库热管理仅限系统管理员（admin）操作。当前账号为法务专员，无权修改底层法务知识库。"
      >
        <template #extra>
          <el-button type="primary" @click="router.push('/dashboard')">
            返回工作台大盘
          </el-button>
        </template>
      </el-result>
    </div>

    <!-- Admin 专属工作区 -->
    <template v-else>
      <!-- ══════════════ Tab 1：法规条文库管理 ══════════════ -->
      <template v-if="activeTab === 'statutes'">
        <div class="cra-card filter-toolbar">
          <el-input
            v-model="keywordFilter"
            placeholder="检索条文号、主旨、关键词或正文（如：第五百八十五条 / 违约金）…"
            clearable
            style="flex: 1; min-width: 220px; max-width: 340px"
            @clear="handleSearchStatutes"
            @keyup.enter="handleSearchStatutes"
          />

          <el-select
            v-model="lawFilter"
            placeholder="全部法律法规"
            clearable
            style="width: 220px"
            @change="handleSearchStatutes"
          >
            <el-option
              v-for="lawName in availableLaws"
              :key="lawName"
              :label="lawName"
              :value="lawName"
            />
          </el-select>

          <el-select
            v-model="statuteSortBy"
            style="width: 140px"
            @change="handleStatuteSortChange"
          >
            <el-option
              v-for="opt in statuteSortOptions"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>

          <el-button @click="toggleStatuteSortOrder">
            {{ statuteSortOrder === 'desc' ? '↓ 降序' : '↑ 升序' }}
          </el-button>

          <el-button type="primary" @click="handleSearchStatutes">检索条文</el-button>
          <el-button :loading="loadingStatutes" @click="fetchStatutes">刷新</el-button>

          <div class="toolbar-right">
            <el-button type="primary" plain @click="openBatchImportDialog">
              JSON 批量导入
            </el-button>
            <el-button type="primary" @click="openAddStatuteDialog">
              ＋ 新增单条法条
            </el-button>
          </div>
        </div>

        <div class="cra-card table-card">
          <div class="meta-strip">
            <span>
              当前匹配条文：<b>{{ statutesList.length }}</b> 条
              <template v-if="statutesMeta.updated_at">
                · 最近更新：<code>{{ statutesMeta.updated_at }}</code>
              </template>
            </span>
            <span class="meta-tip">
              新增或修改后的法条将立即同步至检索索引，法务问答与审查可即刻引用
            </span>
          </div>

          <el-table v-loading="loadingStatutes" :data="pagedStatutes" stripe style="width: 100%">
            <el-table-column prop="law" label="所属法律法规" width="210" show-overflow-tooltip>
              <template #default="{ row }">
                <span class="law-title">{{ row.law }}</span>
              </template>
            </el-table-column>

            <!-- T60 小修 1：条文号列 white-space: nowrap 防止“第五百六十六条”折行；168px 预留 9 字条文号（如“第一千二百三十四条”）避免溢出触发 text-overflow 渲染出被裁剪的“..”假省略号 -->
            <el-table-column prop="article" label="条文号" width="168">
              <template #default="{ row }">
                <code class="article-code statute-article-no">{{ row.article }}</code>
              </template>
            </el-table-column>

            <el-table-column prop="title" label="条文主旨" width="165" show-overflow-tooltip>
              <template #default="{ row }">
                <b>{{ row.title }}</b>
              </template>
            </el-table-column>

            <el-table-column label="更新时间" width="160">
              <template #default="{ row }">
                <div class="statute-time-cell" :title="`添加：${row.created_at || '—'}\n修改：${row.updated_at || '—'}`">
                  <span>{{ row.updated_at || row.created_at || '—' }}</span>
                </div>
              </template>
            </el-table-column>

            <!-- T60 小修 2：关键词 +N 徽标加 el-tooltip 悬停显示被折叠的全部关键词 -->
            <el-table-column label="检索关键词" width="210">
              <template #default="{ row }">
                <div class="kw-tags-wrap">
                  <span v-for="kw in (row.keywords || []).slice(0, 3)" :key="kw" class="kw-pill">
                    {{ kw }}
                  </span>
                  <el-tooltip
                    v-if="(row.keywords || []).length > 3"
                    :content="(row.keywords || []).slice(3).join('、')"
                    placement="top"
                  >
                    <span class="kw-pill kw-more kw-more-tag">
                      +{{ (row.keywords || []).length - 3 }}
                    </span>
                  </el-tooltip>
                </div>
              </template>
            </el-table-column>

            <el-table-column prop="content" label="法条正文原文" min-width="280">
              <template #default="{ row }">
                <!-- EP tooltip 替代原生 title：悬浮完整正文可滚动、可选中复制（原生 title 浮层不可复制） -->
                <el-tooltip
                  placement="top"
                  :show-after="250"
                  popper-class="statute-content-popper"
                >
                  <template #content>
                    <div class="statute-content-full">{{ row.content }}</div>
                  </template>
                  <div class="statute-content-cell">{{ row.content }}</div>
                </el-tooltip>
              </template>
            </el-table-column>

            <el-table-column label="操作" width="120" fixed="right">
              <template #default="{ row }">
                <div class="statute-op-cell">
                  <el-button size="small" link type="primary" @click="openEditStatuteDialog(row)">
                    编辑
                  </el-button>
                  <el-button size="small" link type="danger" @click="handleDeleteStatute(row)">
                    删除
                  </el-button>
                </div>
              </template>
            </el-table-column>
          </el-table>

          <div class="pagination-bar">
            <el-pagination
              v-model:current-page="currentPage"
              v-model:page-size="pageSize"
              :page-sizes="[10, 15, 30, 50]"
              :total="statutesList.length"
              layout="total, sizes, prev, pager, next"
            />
          </div>
        </div>
      </template>

      <!-- ══════════════ Tab 2：标准合同模板在线维护与 T52 自定义上传 ══════════════ -->
      <template v-else>
        <div class="cra-card tpl-Directory-card">
          <div class="filter-toolbar tpl-top-bar">
            <span class="tpl-label">我方标准合同模板库（共 {{ templatesMetaList.length }} 套）：</span>

            <span class="tpl-meta-info" v-if="templateFilename">
              当前文件：<code>data/knowledge/templates/{{ templateFilename }}</code>
              <template v-if="templateUpdatedAt"> · 更新于 {{ templateUpdatedAt }}</template>
            </span>

            <div class="toolbar-right">
              <el-button type="primary" plain @click="openUploadTemplateDialog">
                上传合同范本 (.docx/.pdf/.md/.txt)
              </el-button>
              <el-button
                v-if="currentTemplateMeta && !currentTemplateMeta.is_builtin"
                type="danger"
                plain
                @click="handleDeleteCustomTemplate(currentTemplateMeta)"
              >
                删除当前自定义模板
              </el-button>
              <el-button
                :disabled="!isTemplateDirty || loadingTemplates"
                @click="templateContent = templateOrigSnapshot"
              >
                放弃未保存修改
              </el-button>
              <el-button
                type="primary"
                :loading="savingTemplate"
                :disabled="loadingTemplates"
                @click="handleSaveTemplate"
              >
                保存并备份标准模板
              </el-button>
            </div>
          </div>

          <!-- T52 动态模板列表（内置显示内置徽标不可删，is_builtin=false 显示删除按钮） -->
          <div class="tpl-cards-strip">
            <div
              v-for="tpl in templatesMetaList"
              :key="tpl.type"
              class="tpl-item-chip"
              :class="{ active: tpl.type === selectedTemplateKey }"
              @click="handleSelectTemplateChange(tpl.type)"
            >
              <span class="tpl-chip-badge" :class="tpl.is_builtin ? 'builtin' : 'custom'">
                {{ tpl.is_builtin ? '内置' : '自定义' }}
              </span>
              <span class="tpl-chip-name">{{ tpl.name }}</span>
              <code class="tpl-chip-type">{{ tpl.type }}</code>
              <el-button
                v-if="!tpl.is_builtin"
                size="small"
                link
                type="danger"
                class="tpl-chip-del"
                @click.stop="handleDeleteCustomTemplate(tpl)"
              >
                删除
              </el-button>
            </div>
          </div>
        </div>

        <div class="tpl-editor-grid" v-loading="loadingTemplates">
          <!-- 左栏：Markdown 源码在线编辑 -->
          <div class="cra-card tpl-col">
            <div class="sec-hd">
              <h2>模板 Markdown 源码编辑（按 `# 第X条 标题` 分块）</h2>
              <span v-if="isTemplateDirty" class="dirty-pill">● 未保存修改</span>
            </div>
            <textarea
              v-model="templateContent"
              class="tpl-textarea"
              placeholder="请输入我方标准合同模板 Markdown 内容（以 # 第一条 ... 分隔条款，供模板比对工具自动调用）"
            ></textarea>
          </div>

          <!-- 右栏：切分条款结构实时预览 -->
          <div class="cra-card tpl-col">
            <div class="sec-hd">
              <h2>条款级切分实时预览（共 {{ parsedTemplateClauses.length }} 块）</h2>
            </div>
            <div class="tpl-preview-box">
              <div
                v-for="(blk, idx) in parsedTemplateClauses"
                :key="idx"
                class="tpl-clause-card"
              >
                <div class="tpl-clause-title">{{ blk.title }}</div>
                <div class="tpl-clause-body">{{ blk.body }}</div>
              </div>
              <el-empty v-if="parsedTemplateClauses.length === 0" description="暂无模板内容" />
            </div>
          </div>
        </div>
      </template>

      <!-- 新增/编辑单条法条弹窗 -->
      <el-dialog
        v-model="statuteDialogVisible"
        :title="isEditingStatute ? '编辑修订法规条文' : '新增法规或司法解释条文'"
        width="620px"
      >
        <div class="dialog-form">
          <div class="form-row2">
            <div class="field-item">
              <label class="field-label">1. 法律法规名称（含书名号）</label>
              <el-input
                v-model="statuteForm.law"
                placeholder="如：《中华人民共和国民法典》"
              />
            </div>
            <div class="field-item">
              <label class="field-label">2. 条文编号</label>
              <el-input
                v-model="statuteForm.article"
                placeholder="如：第五百八十五条"
              />
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">3. 条文主旨简称</label>
            <el-input
              v-model="statuteForm.title"
              placeholder="如：违约金约定与过高调减"
            />
          </div>

          <div class="field-item">
            <label class="field-label">4. 检索扩展关键词（多个词用逗号分隔）</label>
            <el-input
              v-model="keywordsInputStr"
              placeholder="如：违约金，请求调减，过分高于造成的损失，百分之三十"
            />
          </div>

          <div class="field-item">
            <label class="field-label">5. 法条全文</label>
            <el-input
              v-model="statuteForm.content"
              type="textarea"
              :rows="4"
              placeholder="请输入权威法条原文全文…"
            />
          </div>
        </div>

        <template #footer>
          <el-button @click="statuteDialogVisible = false">取消</el-button>
          <el-button type="primary" :loading="savingStatute" @click="handleSaveStatute">
            保存并刷新检索索引
          </el-button>
        </template>
      </el-dialog>

      <!-- JSON 法条包一键导入弹窗 -->
      <el-dialog
        v-model="importDialogVisible"
        title="批量导入 JSON 法条包"
        width="660px"
      >
        <div class="dialog-form">
          <div class="field-item">
            <label class="field-label">1. 导入合并策略</label>
            <div class="import-actions-row">
              <el-radio-group v-model="importMode">
                <el-radio-button value="append">
                  增量追加 / 同名覆盖（推荐）
                </el-radio-button>
                <el-radio-button value="replace">
                  全量替换整个法规库
                </el-radio-button>
              </el-radio-group>

              <div class="file-btn-group">
                <input
                  ref="fileInputRef"
                  type="file"
                  accept=".json,application/json"
                  style="display: none"
                  @change="handleJsonFileChange"
                />
                <el-button size="small" @click="triggerJsonFileSelect">
                  选择本地 .json 文件
                </el-button>
                <el-button size="small" type="primary" plain @click="fillSampleImportJson">
                  填入示例法条 JSON
                </el-button>
              </div>
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">
              2. 法条 JSON 内容（支持数组 <code>[{"law":..., "article":..., "title":..., "keywords":[...], "content":...}]</code>）
            </label>
            <el-input
              v-model="importJsonText"
              type="textarea"
              :rows="10"
              placeholder="请粘贴 JSON 数组，或点击上方「选择本地 .json 文件」/「填入示例法条 JSON」…"
            />
          </div>
        </div>

        <template #footer>
          <el-button @click="importDialogVisible = false">取消</el-button>
          <el-button
            type="primary"
            :loading="importingBatch"
            @click="handleConfirmBatchImport"
          >
            确认导入并重建索引
          </el-button>
        </template>
      </el-dialog>

      <!-- T52 上传标准合同模板弹窗 -->
      <el-dialog
        v-model="uploadTplDialogVisible"
        title="上传合同范本并转换为标准模板"
        width="620px"
      >
        <div
          class="dialog-form"
          v-loading="uploadingTemplate"
          element-loading-text="正在解析文档并切分条款（PDF/扫描件解析可能较慢，请耐心等待）…"
        >
          <el-alert
            title="支持上传 .docx / .pdf / .md / .txt 格式（≤5MB），系统将自动提取文本、按『# 第X条』切分生成标准模板。注：PDF/扫描件解析可能较慢。"
            type="info"
            show-icon
            :closable="false"
          />

          <div class="field-item">
            <label class="field-label">
              1. 模板业务类型名称（仅限中英文/数字/连字符，≤32 字符）
            </label>
            <el-input
              v-model="uploadTplType"
              placeholder="如：租赁、技术开发、劳务外包（或填 采购/销售/NDA 覆盖更新内置模板）"
              maxlength="32"
              show-word-limit
              clearable
            />
            <div class="quick-type-row">
              <span>快捷填入：</span>
              <span class="type-preset" @click="uploadTplType = '租赁'">租赁</span>
              <span class="type-preset" @click="uploadTplType = '技术开发'">技术开发</span>
              <span class="type-preset" @click="uploadTplType = '劳务外包'">劳务外包</span>
              <span class="type-preset" @click="uploadTplType = '采购'">采购(覆盖内置)</span>
              <span class="type-preset" @click="uploadTplType = '销售'">销售(覆盖内置)</span>
            </div>
          </div>

          <div class="field-item">
            <label class="field-label">2. 选择公司标准合同范本文件（≤5MB）</label>
            <el-upload
              drag
              action="#"
              :auto-upload="false"
              :limit="1"
              accept=".docx,.pdf,.md,.txt"
              :on-change="handleUploadFileSelect"
              :on-remove="handleUploadFileRemove"
            >
              <div class="upload-drop-inner">
                <div class="upload-main-txt">
                  将合同范本拖到此处，或 <b>点击选择文件</b>
                </div>
                <div class="upload-sub-txt">
                  支持 .docx / .pdf / .md / .txt（≤5MB · PDF/扫描件解析可能较慢）
                </div>
              </div>
            </el-upload>
          </div>

          <!-- 上传解析成功统计反馈区 -->
          <div v-if="uploadResultStats" class="upload-stats-box">
            <div class="stats-hd">
              <b>解析入库成功：</b><code>{{ uploadResultStats.filename }}</code>
              （共切分 <b>{{ uploadResultStats.clause_count }}</b> 条款 ·
              <b>{{ uploadResultStats.char_count }}</b> 字）
            </div>
            <div
              v-for="(prev, pIdx) in uploadResultStats.preview_clauses"
              :key="pIdx"
              class="stats-prev-line"
            >
              {{ pIdx + 1 }}. {{ prev }}
            </div>
          </div>
        </div>

        <template #footer>
          <el-button @click="uploadTplDialogVisible = false">关闭</el-button>
          <el-button
            type="primary"
            :loading="uploadingTemplate"
            @click="handleConfirmUploadTemplate"
          >
            上传并自动生成标准模板
          </el-button>
        </template>
      </el-dialog>
    </template>
  </div>
</template>

<style scoped>
.forbidden-card {
  padding: 40px 20px;
}

.filter-toolbar {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding: 14px 18px;
}

.toolbar-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 8px;
}

.table-card {
  padding: 12px 18px 18px;
}

.meta-strip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding-bottom: 10px;
  margin-bottom: 8px;
  border-bottom: 1px dashed var(--line);
  font-size: 12.5px;
  color: var(--txt-sec);
}

.meta-tip {
  font-size: 11.5px;
  color: var(--mut);
}

.law-title {
  font-weight: 700;
  color: var(--navy);
  font-size: 12.5px;
}

.article-code {
  display: inline-block;
  white-space: nowrap;
  color: var(--blue);
  background: var(--blue-soft);
  border: 1px solid #bfdbfe;
  padding: 2px 7px;
  border-radius: 6px;
  font-weight: 700;
  font-family: Consolas, monospace;
}

.statute-article-no {
  white-space: nowrap;
}

.kw-tags-wrap {
  display: flex;
  gap: 5px;
  flex-wrap: wrap;
  align-items: center;
}

.kw-pill {
  background: #f1f5f9;
  border: 1px solid var(--line);
  color: var(--txt-sec);
  font-size: 11px;
  padding: 1px 7px;
  border-radius: 99px;
  font-weight: 600;
  white-space: nowrap;
}

.kw-pill.kw-more,
.kw-more-tag {
  background: var(--blue-soft);
  color: var(--blue);
  border-color: #bfdbfe;
  cursor: pointer;
  white-space: nowrap;
}

.statute-time-cell {
  display: flex;
  flex-direction: column;
  gap: 2px;
  font-size: 11.5px;
  color: var(--txt-sec);
  font-family: Consolas, monospace;
  white-space: nowrap;
}

.statute-content-cell {
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--txt);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.statute-op-cell {
  display: flex;
  align-items: center;
  gap: 8px;
  white-space: nowrap;
}
.statute-op-cell .el-button + .el-button {
  margin-left: 0;
}

.pagination-bar {
  margin-top: 16px;
  display: flex;
  justify-content: flex-end;
}

/* ── 标准模板目录卡片与编辑器双栏样式 ── */
.tpl-Directory-card {
  padding: 12px 18px;
  margin-bottom: 16px;
}

.tpl-top-bar {
  padding: 0 0 10px 0;
  border-bottom: 1px dashed var(--line);
}

.tpl-cards-strip {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  padding-top: 10px;
}

.tpl-item-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 6px 12px;
  border-radius: 8px;
  border: 1.5px solid var(--line);
  background: #f8fafc;
  cursor: pointer;
  transition: all 0.15s;
}

.tpl-item-chip:hover {
  border-color: var(--blue);
  background: var(--blue-soft);
}

.tpl-item-chip.active {
  border-color: var(--blue);
  background: var(--blue-soft);
  box-shadow: 0 2px 8px rgba(37, 99, 235, 0.15);
}

.tpl-chip-badge {
  font-size: 10.5px;
  font-weight: 700;
  padding: 1px 6px;
  border-radius: 4px;
}

.tpl-chip-badge.builtin {
  background: #dbeafe;
  color: #1e40af;
}

.tpl-chip-badge.custom {
  background: #f1f5f9;
  color: #334155;
}

.tpl-chip-name {
  font-size: 13px;
  font-weight: 800;
  color: var(--navy);
}

.tpl-chip-type {
  font-size: 11px;
  color: var(--mut);
  background: #ffffff;
  border: 1px solid var(--line);
  padding: 0 5px;
  border-radius: 4px;
}

.tpl-chip-del {
  margin-left: 2px;
}

.tpl-label {
  font-size: 13px;
  font-weight: 800;
  color: var(--navy);
}

.tpl-meta-info {
  font-size: 12px;
  color: var(--mut);
}

.tpl-editor-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}

@media (max-width: 1024px) {
  .tpl-editor-grid {
    grid-template-columns: 1fr;
  }
}

.tpl-col {
  display: flex;
  flex-direction: column;
  height: calc(100vh - 280px);
  min-height: 480px;
  margin-bottom: 0;
}

.sec-hd {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 10px;
  margin-bottom: 10px;
  border-bottom: 1px solid var(--line);
}

.sec-hd h2 {
  font-size: 14.5px;
  font-weight: 800;
  color: var(--navy);
  margin: 0;
}

.dirty-pill {
  font-size: 12px;
  font-weight: 700;
  color: var(--amber);
}

.tpl-textarea {
  flex: 1;
  width: 100%;
  resize: none;
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
  font-size: 13px;
  line-height: 1.65;
  font-family: Consolas, 'PingFang SC', 'Microsoft YaHei', monospace;
  background: #fafbfc;
  color: var(--navy);
  outline: none;
}

.tpl-textarea:focus {
  border-color: var(--blue);
  background: #ffffff;
}

.tpl-preview-box {
  flex: 1;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding-right: 4px;
}

.tpl-clause-card {
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 10px 12px;
  background: #f8fafc;
}

.tpl-clause-title {
  font-weight: 800;
  font-size: 13px;
  color: var(--blue);
  margin-bottom: 4px;
}

.tpl-clause-body {
  font-size: 12.5px;
  color: var(--txt-sec);
  white-space: pre-wrap;
  line-height: 1.6;
}

/* ── 弹窗表单样式 ── */
.dialog-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.form-row2 {
  display: grid;
  grid-template-columns: 1.3fr 1fr;
  gap: 12px;
}

.field-label {
  display: block;
  font-weight: 800;
  font-size: 13px;
  color: var(--navy);
  margin-bottom: 6px;
}

.import-actions-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.file-btn-group {
  display: flex;
  gap: 8px;
}

.quick-type-row {
  margin-top: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-size: 11.5px;
  color: var(--mut);
}

.type-preset {
  background: #f1f5f9;
  border: 1px solid var(--line);
  padding: 1px 8px;
  border-radius: 99px;
  cursor: pointer;
  color: var(--txt-sec);
  font-weight: 600;
}

.type-preset:hover {
  border-color: var(--blue);
  color: var(--blue);
  background: var(--blue-soft);
}

.upload-drop-inner {
  padding: 12px 0;
}

.upload-icon {
  font-size: 28px;
  margin-bottom: 4px;
}

.upload-main-txt {
  font-size: 13.5px;
  color: var(--navy);
}

.upload-sub-txt {
  font-size: 11.5px;
  color: var(--mut);
  margin-top: 4px;
}

.upload-stats-box {
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  border-radius: 8px;
  padding: 10px 12px;
  font-size: 12px;
  color: #166534;
}

.stats-hd {
  margin-bottom: 6px;
}

.stats-prev-line {
  font-size: 11.5px;
  color: #15803d;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  line-height: 1.6;
}
</style>
<style>
/* 法条正文 tooltip（teleport 到 body，须用非 scoped 样式）：可滚动 + 可选中复制 */
.statute-content-popper {
  max-width: 520px !important;
}

.statute-content-popper .statute-content-full {
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 12.5px;
  line-height: 1.7;
  max-height: 320px;
  overflow-y: auto;
  user-select: text;
  cursor: text;
}
</style>
