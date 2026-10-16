/**
 * 通用二进制文件流下载与 Content-Disposition RFC 5987 中文文件名解码工具
 */

/**
 * 从响应头 Content-Disposition 解析文件名（优先支持 filename*=UTF-8''...）
 */
export function parseContentDisposition(
  header?: string | null,
  fallbackName = 'download_file',
): string {
  if (!header) {
    return fallbackName
  }

  // 1. 优先匹配 RFC 5987: filename*=UTF-8''%E5%AE%A1%E6%9F%A5...
  const utf8Match = header.match(/filename\*\s*=\s*UTF-8''([^;\r\n]+)/i)
  if (utf8Match && utf8Match[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim())
    } catch {
      return utf8Match[1].trim()
    }
  }

  // 2. 退化匹配普通 filename="..." 或 filename=...
  const plainMatch = header.match(/filename\s*=\s*"?([^";\r\n]+)"?/i)
  if (plainMatch && plainMatch[1]) {
    try {
      return decodeURIComponent(plainMatch[1].trim())
    } catch {
      return plainMatch[1].trim()
    }
  }

  return fallbackName
}

/**
 * 触发浏览器下载 Blob 对象并释放临时 URL
 */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = window.URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.style.display = 'none'
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  window.setTimeout(() => {
    window.URL.revokeObjectURL(url)
  }, 1000)
}

/**
 * 当 axios responseType='blob' 请求返回 4xx/5xx 时，尝试从错误 Blob 中提取后端 detail 人话提示
 */
export async function extractBlobErrorDetail(err: unknown, defaultMsg: string): Promise<string> {
  const axiosErr = err as {
    response?: {
      data?: Blob | { detail?: string }
    }
    message?: string
  }

  const resData = axiosErr?.response?.data
  if (resData instanceof Blob) {
    try {
      const text = await resData.text()
      const parsed = JSON.parse(text) as { detail?: string }
      if (parsed && typeof parsed.detail === 'string') {
        return parsed.detail
      }
    } catch {
      // 非 JSON 错误体忽略
    }
  } else if (resData && typeof resData === 'object' && 'detail' in resData && resData.detail) {
    return String(resData.detail)
  }

  return axiosErr?.message || defaultMsg
}