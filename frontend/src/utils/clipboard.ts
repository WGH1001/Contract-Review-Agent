/**
 * T78 HTTP/HTTPS 双兼容剪贴板复制工具与风险话术格式化辅助：
 * 优先走安全上下文下的 navigator.clipboard.writeText；
 * 在纯 HTTP 内网 IP 部署环境中自动降级 readonly <textarea> + execCommand('copy')。
 */
export async function copyText(text: string): Promise<boolean> {
  if (!text) return false

  if (
    typeof window !== 'undefined' &&
    window.isSecureContext &&
    typeof navigator !== 'undefined' &&
    navigator.clipboard &&
    typeof navigator.clipboard.writeText === 'function'
  ) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      // 安全上下文接口异常时继续走降级路径
    }
  }

  if (typeof document === 'undefined') return false

  let ta: HTMLTextAreaElement | null = null
  const prevActive = document.activeElement as HTMLElement | null
  try {
    ta = document.createElement('textarea')
    ta.value = text
    ta.setAttribute('readonly', '')
    ta.style.position = 'fixed'
    ta.style.top = '-9999px'
    ta.style.left = '-9999px'
    ta.style.opacity = '0'
    document.body.appendChild(ta)
    ta.focus()
    ta.select()
    ta.setSelectionRange(0, text.length)
    const ok = document.execCommand('copy')
    return Boolean(ok)
  } catch {
    return false
  } finally {
    if (ta && ta.parentNode) {
      ta.parentNode.removeChild(ta)
    }
    if (prevActive && typeof prevActive.focus === 'function') {
      try {
        prevActive.focus()
      } catch {
        // 忽略还原焦点异常
      }
    }
  }
}

export interface ShareableFindingLike {
  severity: string
  clause_no?: string | null
  rule_name?: string | null
  quote?: string | null
  message?: string | null
  suggestion?: string | null
  legal_basis?: string | null
}

const SEV_TEXT: Record<string, string> = {
  high: '高危',
  medium: '中危',
  low: '低危',
}

/** 格式化单条风险项沟通话术（可直接贴微信/企微发给客户或销售）。 */
export function formatFindingShareText(item: ShareableFindingLike, index?: number): string {
  const sev = SEV_TEXT[(item.severity || '').toLowerCase()] || '风险'
  const clause = (item.clause_no || '首部').trim()
  const title = (item.rule_name || '风险提示').trim()
  const prefix = index != null ? `${index}. ` : ''
  const lines: string[] = [`${prefix}【${sev}｜${clause}】${title}`]
  if (item.quote && item.quote.trim()) {
    lines.push(`▸ 原文：「${item.quote.trim()}」`)
  }
  if (item.message && item.message.trim()) {
    lines.push(`▸ 风险：${item.message.trim()}`)
  }
  if (item.suggestion && item.suggestion.trim()) {
    lines.push(`▸ 建议：${item.suggestion.trim()}`)
  }
  if (item.legal_basis && item.legal_basis.trim()) {
    lines.push(`▸ 依据：${item.legal_basis.trim()}`)
  }
  return lines.join('\n')
}

/** 组装多条风险清单的聊天分享话术（含合同标题、立场、分级统计与逐条内容）。 */
export function formatShareMessageText(opts: {
  title: string
  ourSide?: string | null
  scopeLabel?: string | null
  findings: ShareableFindingLike[]
}): string {
  const list = opts.findings || []
  const high = list.filter((f) => (f.severity || '').toLowerCase() === 'high').length
  const med = list.filter((f) => (f.severity || '').toLowerCase() === 'medium').length
  const low = list.filter((f) => (f.severity || '').toLowerCase() === 'low').length

  const headerParts = [`【合同风险提示】《${opts.title || '待审合同'}》`]
  const metaParts: string[] = []
  if (opts.ourSide && opts.ourSide.trim()) {
    metaParts.push(`我方立场：${opts.ourSide.trim()}`)
  }
  if (opts.scopeLabel && opts.scopeLabel.trim()) {
    metaParts.push(`范围：${opts.scopeLabel.trim()}`)
  }
  metaParts.push(`共 ${list.length} 条（高危 ${high} / 中危 ${med} / 低危 ${low}）`)
  headerParts.push(metaParts.join('｜'))

  if (list.length === 0) {
    headerParts.push('当前范围暂无有效风险条目。')
    return headerParts.join('\n')
  }

  const body = list.map((item, idx) => formatFindingShareText(item, idx + 1)).join('\n\n')
  return `${headerParts.join('\n')}\n\n${body}`
}
