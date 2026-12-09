<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute } from 'vue-router'

import { sharesApi } from '@/api'
import type { ReviewDomain, SeverityLevel, SharePublicDetailOut, SharePublicFindingOut } from '@/api/types'
import { copyText, formatFindingShareText, formatShareMessageText } from '@/utils/clipboard'
import { DOMAIN_BADGE_CLASS, REVIEW_DOMAINS, resolveFindingDomain } from '@/utils/domainClassifier'

const route = useRoute()
const token = computed(() => String(route.params.token || '').trim())

const loading = ref<boolean>(true)
const shareData = ref<SharePublicDetailOut | null>(null)
const errorState = ref<{ code: number; message: string } | null>(null)

// 提取码验证状态
const needAccessCode = ref<boolean>(false)
const codeErrorHint = ref<string>('')
const accessCodeInput = ref<string>('')
const verifiedCode = ref<string>('')
const unlocking = ref<boolean>(false)

// 只读过滤状态
const activeSeverity = ref<'all' | SeverityLevel>('all')
const selectedDomains = ref<ReviewDomain[]>([])
const searchKeyword = ref<string>('')

const SEVERITY_LABEL: Record<string, string> = {
  high: '高危',
  medium: '中危',
  low: '低危',
}

function getFindingDomain(f: SharePublicFindingOut): ReviewDomain {
  return resolveFindingDomain({
    domain: (f.domain as ReviewDomain) || undefined,
    rule_id: '',
    category: f.category,
    rule_name: f.rule_name,
    message: f.message,
  })
}

function formatTime(iso?: string | null): string {
  if (!iso) return '-'
  const dt = new Date(iso)
  if (Number.isNaN(dt.getTime())) return iso.slice(0, 16).replace('T', ' ')
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())} ${pad(dt.getHours())}:${pad(dt.getMinutes())}`
}

async function fetchShare(code?: string): Promise<void> {
  if (!token.value) {
    loading.value = false
    errorState.value = { code: 404, message: '分享链接格式无效，请联系发送人确认' }
    return
  }
  loading.value = !needAccessCode.value
  errorState.value = null
  try {
    const data = await sharesApi.getPublic(token.value, code)
    shareData.value = data
    needAccessCode.value = false
    codeErrorHint.value = ''
    if (code) verifiedCode.value = code
  } catch (err: unknown) {
    const resp = (err as {
      response?: {
        status?: number
        data?: { detail?: string; need_access_code?: boolean; code_error?: boolean }
      }
      message?: string
    })?.response
    const status = resp?.status || 500
    const body = resp?.data || {}

    if (status === 403 && body.need_access_code) {
      shareData.value = null
      needAccessCode.value = true
      codeErrorHint.value = body.code_error ? body.detail || '提取码错误，请重新输入' : ''
    } else if (status === 429) {
      shareData.value = null
      needAccessCode.value = true
      codeErrorHint.value = body.detail || '尝试次数过多，请稍后再试'
    } else if (status === 404 || status === 410) {
      shareData.value = null
      needAccessCode.value = false
      errorState.value = {
        code: status,
        message: body.detail || (status === 410 ? '该分享链接已撤销或已过期' : '分享链接不存在'),
      }
    } else {
      shareData.value = null
      needAccessCode.value = false
      errorState.value = {
        code: status,
        message: body.detail || '加载分享清单失败，请稍后刷新重试',
      }
    }
  } finally {
    loading.value = false
    unlocking.value = false
  }
}

async function handleUnlock(): Promise<void> {
  const code = accessCodeInput.value.trim()
  if (!code) {
    codeErrorHint.value = '请输入提取码后再查看'
    return
  }
  unlocking.value = true
  await fetchShare(code)
}

function toggleDomain(dom: ReviewDomain): void {
  if (selectedDomains.value.includes(dom)) {
    selectedDomains.value = selectedDomains.value.filter((d) => d !== dom)
  } else {
    selectedDomains.value = [...selectedDomains.value, dom]
  }
}

const domainCounts = computed<Record<ReviewDomain, number>>(() => {
  const counts: Record<ReviewDomain, number> = {
    合规: 0,
    财务账: 0,
    技术条款: 0,
    '销售+客户反馈': 0,
  }
  for (const f of shareData.value?.findings || []) {
    counts[getFindingDomain(f)] += 1
  }
  return counts
})

const displayedFindings = computed<SharePublicFindingOut[]>(() => {
  const list = shareData.value?.findings || []
  const kw = searchKeyword.value.trim().toLowerCase()
  return list.filter((f) => {
    if (activeSeverity.value !== 'all' && f.severity !== activeSeverity.value) {
      return false
    }
    if (selectedDomains.value.length > 0 && !selectedDomains.value.includes(getFindingDomain(f))) {
      return false
    }
    if (kw) {
      const hay = `${f.rule_name} ${f.clause_no} ${f.message} ${f.quote} ${f.suggestion}`.toLowerCase()
      if (!hay.includes(kw)) return false
    }
    return true
  })
})

async function handleCopySingle(f: SharePublicFindingOut): Promise<void> {
  const text = formatFindingShareText(f)
  const ok = await copyText(text)
  if (ok) {
    ElMessage.success('已复制该条风险与修改建议，可直接粘贴发给客户')
  } else {
    ElMessage.warning('自动复制受限，请手动选中文本复制')
  }
}

async function handleCopyAll(): Promise<void> {
  if (!shareData.value) return
  const list = displayedFindings.value
  const text = formatShareMessageText({
    title: shareData.value.title,
    ourSide: shareData.value.our_side,
    scopeLabel: shareData.value.domain_filter || '分享清单',
    findings: list,
  })
  const ok = await copyText(text)
  if (ok) {
    ElMessage.success(`已复制 ${list.length} 条风险清单到剪贴板，可直接粘贴到微信/企微`)
  } else {
    ElMessage.warning('自动复制受限，请手动选中复制')
  }
}

watch(token, () => {
  accessCodeInput.value = ''
  verifiedCode.value = ''
  needAccessCode.value = false
  activeSeverity.value = 'all'
  selectedDomains.value = []
  searchKeyword.value = ''
  void fetchShare()
})

onMounted(() => {
  void fetchShare()
})
</script>

<template>
  <div class="share-page">
    <div class="share-container">
      <!-- 顶部轻品牌栏（无任何内部系统导航链接） -->
      <header class="share-brand-bar">
        <div class="brand-left">
          <span class="brand-dot"></span>
          <span class="brand-name">合同风险清单 · 只读分享</span>
        </div>
        <span class="readonly-tip">免登录只读视图 · 仅展示风险摘要</span>
      </header>

      <!-- 初次加载骨架 -->
      <div v-if="loading" class="share-card">
        <el-skeleton :rows="8" animated />
      </div>

      <!-- 失效/撤销/404 友好提示 -->
      <div v-else-if="errorState" class="share-card state-box">
        <div class="state-code">HTTP {{ errorState.code }}</div>
        <h2 class="state-title">无法打开该分享清单</h2>
        <p class="state-desc">{{ errorState.message }}</p>
      </div>

      <!-- 提取码解锁卡片 -->
      <div v-else-if="needAccessCode" class="share-card unlock-card">
        <div class="unlock-badge">受保护分享</div>
        <h2 class="unlock-title">请输入访问提取码</h2>
        <p class="unlock-desc">发起人为本份风险清单设置了提取码保护，输入后即可只读查看。</p>
        <div class="unlock-form">
          <el-input
            v-model="accessCodeInput"
            placeholder="请输入提取码"
            maxlength="32"
            clearable
            size="large"
            @keyup.enter="handleUnlock"
          />
          <el-button
            type="primary"
            size="large"
            :loading="unlocking"
            @click="handleUnlock"
          >
            解锁查看
          </el-button>
        </div>
        <p v-if="codeErrorHint" class="unlock-error">{{ codeErrorHint }}</p>
      </div>

      <!-- 主内容：合同摘要 + 过滤条 + 风险列表 -->
      <template v-else-if="shareData">
        <section class="share-card summary-card">
          <div class="summary-top">
            <div class="summary-info">
              <div class="meta-pills">
                <span v-if="shareData.our_side" class="meta-pill">我方：{{ shareData.our_side }}</span>
                <span v-if="shareData.domain_filter" class="meta-pill scope">
                  范围：{{ shareData.domain_filter }}
                </span>
              </div>
              <h1 class="share-title">{{ shareData.title }}</h1>
              <div class="share-time">
                生成时间：{{ formatTime(shareData.created_at) }} · 有效期至：{{ formatTime(shareData.expires_at) }}
              </div>
            </div>

            <div class="summary-actions">
              <el-button type="primary" @click="handleCopyAll">
                复制{{ displayedFindings.length === shareData.findings.length ? '全部' : '当前' }}清单 ({{ displayedFindings.length }})
              </el-button>
            </div>
          </div>

          <div class="count-pills">
            <span class="cpill high">{{ shareData.high_count }} 高危红线</span>
            <span class="cpill medium">{{ shareData.medium_count }} 中危风险</span>
            <span class="cpill low">{{ shareData.low_count }} 低危提示</span>
          </div>
        </section>

        <!-- 过滤栏 -->
        <section class="share-card filter-card">
          <div class="filter-row">
            <div class="sev-tabs">
              <span
                class="ftab"
                :class="{ on: activeSeverity === 'all' }"
                @click="activeSeverity = 'all'"
              >
                全部 ({{ shareData.findings.length }})
              </span>
              <span
                class="ftab"
                :class="{ on: activeSeverity === 'high' }"
                @click="activeSeverity = 'high'"
              >
                高危 ({{ shareData.high_count }})
              </span>
              <span
                class="ftab"
                :class="{ on: activeSeverity === 'medium' }"
                @click="activeSeverity = 'medium'"
              >
                中危 ({{ shareData.medium_count }})
              </span>
              <span
                class="ftab"
                :class="{ on: activeSeverity === 'low' }"
                @click="activeSeverity = 'low'"
              >
                低危 ({{ shareData.low_count }})
              </span>
            </div>
            <el-input
              v-model="searchKeyword"
              size="small"
              clearable
              placeholder="搜条款/风险/建议关键字"
              class="search-input"
            />
          </div>

          <div class="domain-row">
            <span class="domain-lbl">业务维度：</span>
            <span
              class="dtab"
              :class="{ on: selectedDomains.length === 0 }"
              @click="selectedDomains = []"
            >
              全部
            </span>
            <span
              v-for="dom in REVIEW_DOMAINS"
              :key="dom"
              class="dtab"
              :class="[{ on: selectedDomains.includes(dom) }, DOMAIN_BADGE_CLASS[dom]]"
              @click="toggleDomain(dom)"
            >
              {{ dom }} ({{ domainCounts[dom] }})
            </span>
          </div>
        </section>

        <!-- 风险卡片逐条区 -->
        <section class="findings-list">
          <div v-if="displayedFindings.length === 0" class="share-card">
            <el-empty description="当前筛选条件下暂无风险条目" />
          </div>

          <article
            v-for="(f, idx) in displayedFindings"
            :key="f.id"
            class="share-card finding-card"
            :class="f.severity"
          >
            <div class="fc-head">
              <span class="fc-index">#{{ idx + 1 }}</span>
              <span class="sev-badge" :class="f.severity">
                {{ SEVERITY_LABEL[f.severity] || '风险' }}
              </span>
              <span class="domain-badge" :class="DOMAIN_BADGE_CLASS[getFindingDomain(f)]">
                {{ getFindingDomain(f) }}
              </span>
              <span class="clause-pill">{{ f.clause_no || '首部' }}</span>
              <span class="rule-name">{{ f.rule_name }}</span>

              <el-button
                size="small"
                type="primary"
                plain
                class="copy-single-btn"
                @click="handleCopySingle(f)"
              >
                复制此条发客户
              </el-button>
            </div>

            <div class="fc-msg">{{ f.message }}</div>

            <div v-if="f.quote" class="fc-quote">
              <b>原文摘录：</b>“{{ f.quote }}”
            </div>

            <div v-if="f.suggestion" class="fc-sug">
              <b>修改建议：</b>{{ f.suggestion }}
            </div>

            <div v-if="f.legal_basis" class="fc-basis">
              <b>法规/红线依据：</b>{{ f.legal_basis }}
            </div>
          </article>
        </section>

        <footer class="share-footer">
          仅展示脱敏后的合同风险摘要 · 不包含完整原合同与内部系统入口
        </footer>
      </template>
    </div>
  </div>
</template>

<style scoped>
.share-page {
  min-height: 100vh;
  background: #f1f5f9;
  color: #0f172a;
  padding: 20px 14px 40px;
}

.share-container {
  max-width: 860px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.share-brand-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding: 4px 2px;
}

.brand-left {
  display: flex;
  align-items: center;
  gap: 8px;
}

.brand-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #2563eb;
}

.brand-name {
  font-size: 14px;
  font-weight: 800;
  color: #0f172a;
}

.readonly-tip {
  font-size: 12px;
  color: #64748b;
}

.share-card {
  background: #ffffff;
  border: 1px solid #e2e8f0;
  border-radius: 12px;
  padding: 18px;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.04);
}

.state-box {
  text-align: center;
  padding: 44px 20px;
}

.state-code {
  display: inline-block;
  font-size: 12px;
  font-weight: 700;
  color: #dc2626;
  background: #fef2f2;
  padding: 2px 10px;
  border-radius: 99px;
  margin-bottom: 10px;
}

.state-title {
  margin: 0 0 8px;
  font-size: 18px;
  color: #0f172a;
}

.state-desc {
  margin: 0;
  font-size: 14px;
  color: #475569;
}

.unlock-card {
  max-width: 460px;
  width: 100%;
  margin: 36px auto;
  text-align: center;
  padding: 28px 24px;
}

.unlock-badge {
  display: inline-block;
  font-size: 11.5px;
  font-weight: 700;
  color: #1d4ed8;
  background: #eff6ff;
  padding: 3px 10px;
  border-radius: 99px;
  margin-bottom: 10px;
}

.unlock-title {
  margin: 0 0 8px;
  font-size: 18px;
  font-weight: 800;
}

.unlock-desc {
  margin: 0 0 18px;
  font-size: 13px;
  color: #64748b;
}

.unlock-form {
  display: flex;
  gap: 10px;
}

.unlock-error {
  margin: 12px 0 0;
  font-size: 13px;
  color: #dc2626;
  font-weight: 600;
}

.summary-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.meta-pills {
  display: flex;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.meta-pill {
  font-size: 11.5px;
  font-weight: 700;
  background: #eff6ff;
  color: #1d4ed8;
  padding: 2px 9px;
  border-radius: 99px;
}

.meta-pill.scope {
  background: #f1f5f9;
  color: #334155;
}

.share-title {
  margin: 0 0 6px;
  font-size: 19px;
  font-weight: 800;
  color: #0f172a;
  line-height: 1.35;
}

.share-time {
  font-size: 12px;
  color: #64748b;
}

.count-pills {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  margin-top: 14px;
  padding-top: 12px;
  border-top: 1px dashed #e2e8f0;
}

.cpill {
  font-size: 12px;
  font-weight: 700;
  padding: 3px 10px;
  border-radius: 99px;
}

.cpill.high {
  background: #fef2f2;
  color: #dc2626;
}

.cpill.medium {
  background: #fff7ed;
  color: #ea580c;
}

.cpill.low {
  background: #fefce8;
  color: #ca8a04;
}

.filter-card {
  display: flex;
  flex-direction: column;
  gap: 10px;
  padding: 14px 16px;
}

.filter-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.sev-tabs,
.domain-row {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.ftab,
.dtab {
  padding: 4px 10px;
  border-radius: 99px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  background: #f1f5f9;
  color: #475569;
  transition: 0.15s;
}

.ftab.on {
  background: #0f172a;
  color: #ffffff;
}

.dtab {
  background: #ffffff;
  border: 1px solid #e2e8f0;
}

.dtab.on {
  background: #2563eb;
  border-color: #2563eb;
  color: #ffffff;
}

.domain-lbl {
  font-size: 12px;
  font-weight: 700;
  color: #475569;
}

.search-input {
  width: 210px;
  max-width: 100%;
}

.findings-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.finding-card {
  border-left: 4px solid #94a3b8;
  padding: 14px 16px;
}

.finding-card.high {
  border-left-color: #dc2626;
}

.finding-card.medium {
  border-left-color: #ea580c;
}

.finding-card.low {
  border-left-color: #ca8a04;
}

.fc-head {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}

.fc-index {
  font-size: 12px;
  font-weight: 800;
  color: #64748b;
}

.sev-badge {
  font-size: 11px;
  padding: 2px 8px;
  border-radius: 6px;
  color: #ffffff;
  font-weight: 700;
}

.sev-badge.high {
  background: #dc2626;
}

.sev-badge.medium {
  background: #ea580c;
}

.sev-badge.low {
  background: #ca8a04;
}

.domain-badge {
  font-size: 11px;
  padding: 1px 8px;
  border-radius: 6px;
  font-weight: 700;
  border: 1px solid transparent;
}

.domain-badge.dom-compliance {
  background: #eff6ff;
  color: #1d4ed8;
  border-color: #bfdbfe;
}

.domain-badge.dom-finance {
  background: #fef3c7;
  color: #b45309;
  border-color: #fde68a;
}

.domain-badge.dom-tech {
  background: #ecfeff;
  color: #0e7490;
  border-color: #a5f3fc;
}

.domain-badge.dom-sales {
  background: #fdf2f8;
  color: #be185d;
  border-color: #fbcfe8;
}

.clause-pill {
  font-size: 11.5px;
  font-weight: 700;
  color: #1d4ed8;
  background: #eff6ff;
  padding: 2px 8px;
  border-radius: 99px;
}

.rule-name {
  font-size: 14px;
  font-weight: 800;
  color: #0f172a;
}

.copy-single-btn {
  margin-left: auto;
}

.fc-msg {
  margin-top: 8px;
  font-size: 13px;
  color: #334155;
  line-height: 1.6;
}

.fc-quote {
  margin-top: 8px;
  font-size: 12px;
  color: #475569;
  background: #f8fafc;
  border-left: 3px solid #cbd5e1;
  padding: 6px 10px;
  border-radius: 0 6px 6px 0;
}

.fc-sug {
  margin-top: 8px;
  font-size: 12.5px;
  color: #166534;
  background: #f0fdf4;
  border: 1px solid #bbf7d0;
  padding: 8px 10px;
  border-radius: 7px;
  line-height: 1.55;
}

.fc-basis {
  margin-top: 7px;
  font-size: 12px;
  color: #64748b;
}

.share-footer {
  text-align: center;
  font-size: 12px;
  color: #94a3b8;
  padding-top: 8px;
}

@media (max-width: 640px) {
  .share-page {
    padding: 12px 10px 28px;
  }
  .share-card {
    padding: 14px;
  }
  .copy-single-btn {
    margin-left: 0;
  }
  .unlock-form {
    flex-direction: column;
  }
}
</style>
