import axios from 'axios'
import http, { del, get, patch, post, put } from './http'
import { downloadBlob, extractBlobErrorDetail, parseContentDisposition } from './download'
import type {
  AdminUserCreatePayload,
  AdminUserOut,
  AdminUserResetPasswordPayload,
  AdminUserUpdatePayload,
  AuditLogListResponse,
  DashboardStats,
  FeedbackAction,
  FindingOut,
  ChangePasswordRequest,
  ChangePasswordResponse,
  LawSyncExportPackage,
  LawSyncResult,
  LoginResponse,
  MeResponse,
  QARequest,
  QAResponseOut,
  QaAttachmentExtractOut,
  ResolveStanceResponse,
  RuleConfigOut,
  RulesResponse,
  StatuteBatchImportRequest,
  StatuteBatchImportResponse,
  StatuteItem,
  StatuteMutationResponse,
  StatuteParseRequest,
  StatuteParseResponse,
  StatuteSortBy,
  StatuteSortOrder,
  StatutesListResponse,
  StatuteUpdateRequest,
  StatuteVerifyRequest,
  StatuteVerifyResult,
  TaskDetailResponse,
  TaskListResponse,
  TaskOut,
  TenantCreatePayload,
  TenantOption,
  TenantOut,
  TenantUpdatePayload,
  TemplateDetailResponse,
  TemplatesListResponse,
  TemplateUploadResponse,
  ContractDiffResponse,
  DiffAssessRequest,
  DiffAssessResponse,
  DiffRecordDetailOut,
  DiffRecordListResponse,
  ShareCreateOut,
  ShareCreatePayload,
  ShareListItemOut,
  SharePublicDetailOut,
  ProjectCreatePayload,
  ProjectListResponse,
  ProjectOut,
  ProjectUpdatePayload,
  UserModelConfigOut,
  UserModelConfigSavePayload,
  UserModelConfigTestPayload,
  UserModelConfigTestResult,
} from './types'

export const authApi = {
  login(username: string, password?: string): Promise<LoginResponse> {
    // T29：password 可选——演示快捷登录不传走免密，生产表单传入严格校验
    return post<LoginResponse>('/auth/login', password ? { username, password } : { username })
  },
  me(): Promise<MeResponse> {
    return get<MeResponse>('/auth/me')
  },
  // T47：设置或修改当前登录用户密码（首次设置不要求 old_password）
  async changePassword(payload: ChangePasswordRequest): Promise<ChangePasswordResponse> {
    return post<ChangePasswordResponse>('/auth/password', payload)
  },
  // T79：动态部门列表与部门/账号管理
  getTenantOptions(): Promise<TenantOption[]> {
    return get<TenantOption[]>('/auth/tenants/options')
  },
  listTenants(): Promise<TenantOut[]> {
    return get<TenantOut[]>('/auth/tenants')
  },
  createTenant(payload: TenantCreatePayload): Promise<TenantOut> {
    return post<TenantOut>('/auth/tenants', payload)
  },
  updateTenant(tenantId: number, payload: TenantUpdatePayload): Promise<TenantOut> {
    return patch<TenantOut>(`/auth/tenants/${tenantId}`, payload)
  },
  listUsers(params?: {
    tenant_id?: number
    role?: string
    include_inactive?: boolean
    keyword?: string
  }): Promise<AdminUserOut[]> {
    return get<AdminUserOut[]>('/auth/users', { params })
  },
  createUser(payload: AdminUserCreatePayload): Promise<AdminUserOut> {
    return post<AdminUserOut>('/auth/users', payload)
  },
  updateUser(userId: number, payload: AdminUserUpdatePayload): Promise<AdminUserOut> {
    return patch<AdminUserOut>(`/auth/users/${userId}`, payload)
  },
  resetUserPassword(
    userId: number,
    payload: AdminUserResetPasswordPayload,
  ): Promise<{ ok: boolean; message: string }> {
    return post<{ ok: boolean; message: string }>(`/auth/users/${userId}/reset-password`, payload)
  },
}

export const dashboardApi = {
  stats(tenantId?: number | null): Promise<DashboardStats> {
    const params = tenantId != null ? { tenant_id: tenantId } : undefined
    return get<DashboardStats>('/dashboard/stats', { params })
  },
}

export const findingsApi = {
  /**
   * 风险发现反馈：标记误报 (false_positive) / 确认风险 (confirmed) / 恢复显示 (reset)
   * 对接 POST /api/tasks/{task_id}/findings/{finding_id}/feedback (Form action)
   */
  feedback(taskId: number, findingId: number, action: FeedbackAction): Promise<FindingOut> {
    const fd = new FormData()
    fd.append('action', action)
    return post<FindingOut>(`/tasks/${taskId}/findings/${findingId}/feedback`, fd)
  },
}

export const tasksApi = {
  list(params?: {
    tenant_id?: number
    status?: string
    keyword?: string
    project_id?: number
    page?: number
    page_size?: number
  }): Promise<TaskListResponse> {
    return get<TaskListResponse>('/tasks', { params })
  },
  detail(taskId: number): Promise<TaskDetailResponse> {
    return get<TaskDetailResponse>(`/tasks/${taskId}`)
  },
  create(formData: FormData): Promise<TaskOut[]> {
    return post<TaskOut[]>('/tasks', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  resolveStance(formData: FormData): Promise<ResolveStanceResponse> {
    return post<ResolveStanceResponse>('/tasks/resolve-stance', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  feedback(taskId: number, findingId: number, action: FeedbackAction): Promise<FindingOut> {
    return findingsApi.feedback(taskId, findingId, action)
  },
  /** T30 失败任务重试：重置 pending 重新入队（可选切换审查模式）。
   * T29 后 parser 对扫描件自动 OCR，重试即自动走 OCR 兜底。 */
  retry(taskId: number, mode?: string): Promise<TaskOut> {
    const fd = new FormData()
    if (mode) fd.append('mode', mode)
    return post<TaskOut>(`/tasks/${taskId}/retry`, fd)
  },
  /** T75 协作式中断排队/运行中任务（终态任务返回 409）。 */
  cancel(taskId: number): Promise<{ ok: boolean; task_id: number; status: string; message: string }> {
    return post(`/tasks/${taskId}/cancel`)
  },
  /** T76 基于原文件与当前规则配置创建一条新的重新审查任务（原任务结果保留）。 */
  recheck(taskId: number): Promise<TaskOut> {
    return post<TaskOut>(`/tasks/${taskId}/recheck`)
  },
  /** T30 删除任务记录（仅终态可删），返回清理掉的文件名清单。 */
  remove(taskId: number): Promise<{ ok: boolean; deleted_task_id: number; removed_files: string[] }> {
    return del(`/tasks/${taskId}`)
  },
}

export const reportsApi = {
  async downloadRedline(taskId: number, fallbackFileName = '合同.docx'): Promise<string> {
    try {
      const response = await http.get<Blob>(`/reports/${taskId}/redline`, {
        responseType: 'blob',
      })
      const cd = response.headers['content-disposition'] as string | undefined
      const filename = parseContentDisposition(cd, `Redline批注_${fallbackFileName}`)
      downloadBlob(response.data, filename)
      return filename
    } catch (err: unknown) {
      const detail = await extractBlobErrorDetail(
        err,
        '生成或下载 Redline 批注副本失败，请检查源文件是否存在',
      )
      throw new Error(detail)
    }
  },
  async downloadDocx(
    taskId: number,
    fallbackFileName = '合同.docx',
    filters?: { domain?: string },
  ): Promise<string> {
    try {
      const response = await http.get<Blob>(`/reports/${taskId}/docx`, {
        params: filters?.domain ? { domain: filters.domain } : undefined,
        responseType: 'blob',
      })
      const cd = response.headers['content-disposition'] as string | undefined
      const filename = parseContentDisposition(cd, `审查报告_${fallbackFileName}`)
      downloadBlob(response.data, filename)
      return filename
    } catch (err: unknown) {
      const detail = await extractBlobErrorDetail(err, '下载 Word 审查报告失败')
      throw new Error(detail)
    }
  },
  async downloadCsv(
    taskId: number,
    fallbackFileName = '合同.csv',
    filters?: { domain?: string; severity?: string; status?: string; include_stance?: boolean },
  ): Promise<string> {
    try {
      const params: Record<string, string | boolean> = {}
      if (filters?.domain) params.domain = filters.domain
      if (filters?.severity) params.severity = filters.severity
      if (filters?.status) params.status = filters.status
      if (filters?.include_stance) params.include_stance = true
      const response = await http.get<Blob>(`/reports/${taskId}/csv`, {
        params: Object.keys(params).length ? params : undefined,
        responseType: 'blob',
      })
      const cd = response.headers['content-disposition'] as string | undefined
      const stem = fallbackFileName.replace(/\.[^.]+$/, '') || '合同'
      const filename = parseContentDisposition(cd, `风险明细_${stem}.csv`)
      downloadBlob(response.data, filename)
      return filename
    } catch (err: unknown) {
      const detail = await extractBlobErrorDetail(err, '下载 CSV 风险明细失败')
      throw new Error(detail)
    }
  },
  /** T56 批量打包下载审查报告 ZIP（可选 formats：docx / csv / redline） */
  async downloadBatchZip(taskIds: number[], formats?: string[]): Promise<string> {
    try {
      const payload =
        formats && formats.length > 0
          ? { task_ids: taskIds, formats }
          : { task_ids: taskIds }
      const response = await http.post<Blob>(
        '/reports/export-zip',
        payload,
        { responseType: 'blob' },
      )
      const cd = response.headers['content-disposition'] as string | undefined
      const filename = parseContentDisposition(cd, '审查报告批量打包.zip')
      downloadBlob(response.data, filename)
      return filename
    } catch (err: unknown) {
      const detail = await extractBlobErrorDetail(err, '批量打包下载审查报告失败')
      throw new Error(detail)
    }
  },
}

export const qaApi = {
  ask(payload: QARequest, signal?: AbortSignal): Promise<QAResponseOut> {
    return post<QAResponseOut>('/qa/ask', payload, signal ? { signal } : undefined)
  },
  /** T85 POST /api/qa/attachments/extract：临时提取补充附件纯文本（不落盘 data/uploads） */
  extractAttachment(file: File): Promise<QaAttachmentExtractOut> {
    const fd = new FormData()
    fd.append('file', file)
    return post<QaAttachmentExtractOut>('/qa/attachments/extract', fd, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
}

export const rulesApi = {
  getRules(tenantId: number): Promise<RulesResponse> {
    return get<RulesResponse>('/rules', { params: { tenant_id: tenantId } })
  },
  updateRules(payload: RuleConfigOut): Promise<RulesResponse> {
    return put<RulesResponse>('/rules', payload)
  },
}

export const auditApi = {
  listLogs(params?: {
    user_name?: string
    action?: string
    tenant_id?: number
    page?: number
    page_size?: number
  }): Promise<AuditLogListResponse> {
    return get<AuditLogListResponse>('/audit/logs', { params })
  },
  /** T56 导出安全审计合规日志 CSV（带当前筛选条件，utf-8-sig BOM 供 Excel 直开） */
  async exportCsv(params?: {
    user_name?: string
    action?: string
    tenant_id?: number
    date_from?: string
    date_to?: string
  }): Promise<string> {
    try {
      const response = await http.get<Blob>('/audit/export.csv', {
        params,
        responseType: 'blob',
      })
      const cd = response.headers['content-disposition'] as string | undefined
      const filename = parseContentDisposition(cd, '审计日志.csv')
      downloadBlob(response.data, filename)
      return filename
    } catch (err: unknown) {
      const detail = await extractBlobErrorDetail(err, '导出安全审计日志 CSV 失败')
      throw new Error(detail)
    }
  },
}

/** T49/T51/T52/T63/T64 法规与标准模板知识库热管理 API */
export const knowledgeApi = {
  listStatutes(params?: {
    keyword?: string
    law?: string
    sort_by?: StatuteSortBy
    order?: StatuteSortOrder
  }): Promise<StatutesListResponse> {
    return get<StatutesListResponse>('/knowledge/statutes', { params })
  },
  addStatute(payload: StatuteItem): Promise<StatuteMutationResponse> {
    return post<StatuteMutationResponse>('/knowledge/statutes', payload)
  },
  updateStatute(payload: StatuteUpdateRequest): Promise<StatuteMutationResponse> {
    return put<StatuteMutationResponse>('/knowledge/statutes', payload)
  },
  deleteStatute(law: string, article: string): Promise<{ status: string; message: string }> {
    return del<{ status: string; message: string }>('/knowledge/statutes', {
      params: { law, article },
    })
  },
  batchImportStatutes(payload: StatuteBatchImportRequest): Promise<StatuteBatchImportResponse> {
    return post<StatuteBatchImportResponse>('/knowledge/statutes/batch', payload)
  },
  /** T63 AI 辅助智能拆解法条文本并执行官方底表真伪核验（不直接入库） */
  parse(payload: StatuteParseRequest): Promise<StatuteParseResponse> {
    return post<StatuteParseResponse>('/knowledge/statutes/parse', payload)
  },
  /** T63 parseStatutes 别名（与 parse 等价，便于语义调用） */
  parseStatutes(payload: StatuteParseRequest): Promise<StatuteParseResponse> {
    return post<StatuteParseResponse>('/knowledge/statutes/parse', payload)
  },
  /** T63 单条法条保存前真伪与格式核验 */
  verifyStatute(payload: StatuteVerifyRequest): Promise<StatuteVerifyResult> {
    return post<StatuteVerifyResult>('/knowledge/statutes/verify', payload)
  },
  /** T64 按白名单一键同步权威法条库（0 Token 正则切条 + 双账 diff 入库） */
  syncLaws(laws?: string[]): Promise<LawSyncResult> {
    const body = laws && laws.length > 0 ? { laws } : {}
    return post<LawSyncResult>('/knowledge/sync', body)
  },
  /** T64 获取上次法条同步记录与更新清单 */
  getLastSync(): Promise<LawSyncResult> {
    return get<LawSyncResult>('/knowledge/sync/last')
  },
  /** T64 导出官方底表离线升级包 JSON */
  exportSyncPackage(): Promise<LawSyncExportPackage> {
    return get<LawSyncExportPackage>('/knowledge/sync/export-package')
  },
  /** T64 导入官方底表离线包（JSON 对象或含 .json/.docx/.pdf/.txt 的 FormData） */
  importSyncPackage(
    payloadOrForm: FormData | Record<string, unknown>,
  ): Promise<LawSyncResult> {
    if (typeof FormData !== 'undefined' && payloadOrForm instanceof FormData) {
      return post<LawSyncResult>('/knowledge/sync/import-package', payloadOrForm, {
        headers: { 'Content-Type': 'multipart/form-data' },
      })
    }
    return post<LawSyncResult>('/knowledge/sync/import-package', payloadOrForm)
  },
  listTemplates(): Promise<TemplatesListResponse> {
    return get<TemplatesListResponse>('/knowledge/templates')
  },
  getTemplateDetail(templateKey: string): Promise<TemplateDetailResponse> {
    return get<TemplateDetailResponse>(`/knowledge/templates/${encodeURIComponent(templateKey)}`)
  },
  updateTemplate(
    templateKey: string,
    content: string,
  ): Promise<{ status: string; message: string }> {
    return put<{ status: string; message: string }>(
      `/knowledge/templates/${encodeURIComponent(templateKey)}`,
      { content },
    )
  },
  /** T52 上传 .docx/.pdf/.md/.txt 合同范本自动解析并切分条款生成标准模板 */
  uploadTemplate(formData: FormData): Promise<TemplateUploadResponse> {
    return post<TemplateUploadResponse>('/knowledge/templates/upload', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  /** T52 删除自定义标准合同模板（内置 3 套不可删） */
  deleteTemplate(
    templateKey: string,
  ): Promise<{ status: string; message: string; deleted_type?: string }> {
    return del<{ status: string; message: string; deleted_type?: string }>(
      `/knowledge/templates/${encodeURIComponent(templateKey)}`,
    )
  },
  /** T68 自定义标准模板改名（内置模板受保护，同名冲突 409） */
  renameTemplate(
    templateKey: string,
    newType: string,
  ): Promise<{ status: string; message: string; old_type: string; new_type: string; filename: string }> {
    return put<{ status: string; message: string; old_type: string; new_type: string; filename: string }>(
      `/knowledge/templates/${encodeURIComponent(templateKey)}/rename`,
      { new_type: newType },
    )
  },
}

/** T57 双版本合同比对与防暗改 API */
export const diffApi = {
  /** POST /api/diff/compare：确定性条款级对齐 + 暗改雷达 + 增量规则复审（0 Token） */
  compare(formData: FormData): Promise<ContractDiffResponse> {
    return post<ContractDiffResponse>('/diff/compare', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  /** POST /api/diff/assess：按需调用 LLM 评估变更条款利弊与回击话术 */
  assess(payload: DiffAssessRequest): Promise<DiffAssessResponse> {
    return post<DiffAssessResponse>('/diff/assess', payload)
  },
  /** T83 GET /api/diff/records：分页获取双版本比对历史记录 */
  listRecords(params?: {
    page?: number
    page_size?: number
    keyword?: string
    tenant_id?: number
  }): Promise<DiffRecordListResponse> {
    return get<DiffRecordListResponse>('/diff/records', { params })
  },
  /** T83 GET /api/diff/records/{record_id}：回看单条比对历史详情（含 AI 评估回写） */
  getRecord(recordId: number): Promise<DiffRecordDetailOut> {
    return get<DiffRecordDetailOut>(`/diff/records/${recordId}`)
  },
  /** T83 DELETE /api/diff/records/{record_id}：删除单条比对历史记录 */
  deleteRecord(recordId: number): Promise<{ ok: boolean; deleted_id: number }> {
    return del<{ ok: boolean; deleted_id: number }>(`/diff/records/${recordId}`)
  },
}

/** T60 用户级模型页面配置 API */
export const modelConfigApi = {
  /** 获取当前登录用户的模型配置（Key 仅回显尾 4 位） */
  getMyConfig(): Promise<UserModelConfigOut> {
    return get<UserModelConfigOut>('/model-config/my')
  },
  /** 保存/更新当前用户的模型配置 */
  saveMyConfig(payload: UserModelConfigSavePayload): Promise<UserModelConfigOut> {
    return put<UserModelConfigOut>('/model-config/my', payload)
  },
  /** 清除当前用户的模型配置，回退系统默认 models.yaml */
  deleteMyConfig(): Promise<{ ok: boolean; configured?: boolean; message: string }> {
    return del<{ ok: boolean; configured?: boolean; message: string }>('/model-config/my')
  },
  /** 真实发送一次最小 chat 请求验证连通性 */
  testConnection(payload: UserModelConfigTestPayload): Promise<UserModelConfigTestResult> {
    return post<UserModelConfigTestResult>('/model-config/test', payload)
  },
}

/** T78 风险清单免登录受控只读分享 API */
export const sharesApi = {
  create(taskId: number, payload: ShareCreatePayload): Promise<ShareCreateOut> {
    return post<ShareCreateOut>(`/tasks/${taskId}/shares`, payload)
  },
  listByTask(taskId: number): Promise<ShareListItemOut[]> {
    return get<ShareListItemOut[]>(`/tasks/${taskId}/shares`)
  },
  revoke(shareId: number): Promise<{ ok: boolean; share_id: number; revoked: boolean }> {
    return post<{ ok: boolean; share_id: number; revoked: boolean }>(`/shares/${shareId}/revoke`)
  },
  /** 免登录公开读取（独立 axios 调用，不挂载认证拦截器，防止残留过期 Token 干扰） */
  async getPublic(token: string, accessCode?: string): Promise<SharePublicDetailOut> {
    const cleanCode = (accessCode || '').trim()
    const res = await axios.get<SharePublicDetailOut>(
      `/api/shares/${encodeURIComponent(token)}`,
      {
        timeout: 30000,
        headers: cleanCode ? { 'X-Share-Code': cleanCode } : undefined,
      },
    )
    return res.data
  },
}

/** T80 合同主任务多版本迭代与最终生效版 API */
export const projectsApi = {
  list(params?: {
    tenant_id?: number
    biz_status?: string
    keyword?: string
    customer_name?: string
    sales_owner?: string
    page?: number
    page_size?: number
  }): Promise<ProjectListResponse> {
    return get<ProjectListResponse>('/projects', { params })
  },
  create(payload: ProjectCreatePayload): Promise<ProjectOut> {
    return post<ProjectOut>('/projects', payload)
  },
  detail(projectId: number): Promise<ProjectOut> {
    return get<ProjectOut>(`/projects/${projectId}`)
  },
  update(projectId: number, payload: ProjectUpdatePayload): Promise<ProjectOut> {
    return patch<ProjectOut>(`/projects/${projectId}`, payload)
  },
  uploadVersion(projectId: number, formData: FormData): Promise<TaskOut> {
    return post<TaskOut>(`/projects/${projectId}/versions`, formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    })
  },
  setFinalVersion(projectId: number, taskId: number | null): Promise<ProjectOut> {
    return post<ProjectOut>(`/projects/${projectId}/final-version`, { task_id: taskId })
  },
  remove(projectId: number): Promise<{
    ok: boolean
    deleted_project_id: number
    deleted_task_ids: number[]
    removed_files: string[]
  }> {
    return del<{
      ok: boolean
      deleted_project_id: number
      deleted_task_ids: number[]
      removed_files: string[]
    }>(`/projects/${projectId}`)
  },
}