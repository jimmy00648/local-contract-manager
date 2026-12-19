export interface HealthResponse {
  status: string
  db_ok: boolean
  llm_mode: 'api' | 'local'
  llm_model: string
  ocr_engine: 'rapidocr' | 'vlm' | 'paddleocr'
  password_enabled: boolean
  authenticated: boolean
  data_dir: string
  db_size_bytes: number
}

export interface AiSettings {
  llm_mode: 'api' | 'local'
  llm_base_url: string
  llm_model: string
  llm_api_key_masked: string
  llm_has_key: boolean
  llm_temperature: number
  llm_timeout_sec: number
  mask_pii: boolean
  ocr_engine: 'rapidocr' | 'vlm' | 'paddleocr'
  remove_red_stamp: boolean
  detect_seal: boolean
  vlm_base_url: string
  vlm_model: string
  vlm_api_key_masked: string
  vlm_has_key: boolean
}

export interface AiTestResult {
  ok: boolean
  latency_ms: number
  model: string
  message: string
  sample_reply: string
}

export interface AiModelPreset {
  id: string
  label: string
  provider: 'ollama' | 'local' | 'api'
  llm_mode: 'api' | 'local'
  llm_base_url: string
  llm_model: string
  recommended_timeout_sec: number
  recommended_temperature: number
  badge: string
  description: string
  online: boolean | null
}

export interface AiModelPresetsResponse {
  presets: AiModelPreset[]
  active_preset_id: string | null
}

export interface OurEntity {
  id: number
  name: string
  short_name: string
  tax_id: string
  default_bank_name: string
  default_bank_account: string
  is_default: boolean
  is_active: boolean
  created_at: string
}

export interface RedlineRule {
  code: string
  name: string
  severity: 'high' | 'medium' | 'low'
  type: string
  description: string
  enabled: boolean
}

export interface ReviewRulesSettings {
  rules: RedlineRule[]
  custom_preferences_text: string
}

export interface SecuritySettings {
  password_enabled: boolean
  has_password: boolean
  session_ttl_hours: number
  data_dir: string
  total_data_bytes: number
  file_count: number
}

export interface ParsedDocumentPreview {
  filename: string
  file_ext: string
  file_size_bytes: number
  file_sha256: string
  parser_engine: string
  page_count: number
  seal_detected: boolean | null
  char_count: number
  text_simhash: string
  clauses: Array<{ clause_id: string; ref: string; text: string }>
  normalized_text_preview: string
}

export interface ReviewQueueItem {
  contract_id: number
  title: string
  our_entity_id: number | null
  our_entity_name: string
  counterparty_name: string
  direction: 'payable' | 'receivable' | 'bilateral' | 'non_financial'
  status: string
  latest_version_no: number
  pending_risk_count: number
  modify_risk_count: number
  ignored_risk_count: number
  resolved_risk_count: number
  total_risk_count: number
  updated_at: string
}

export interface ReviewRisk {
  id: number
  version_id: number
  source: 'rule_engine' | 'llm'
  rule_code: string
  severity: 'high' | 'medium' | 'low'
  clause_id: string
  clause_ref: string
  original_excerpt: string
  risk_desc: string
  suggestion: string
  user_action: 'pending' | 'modify' | 'ignore' | 'resolved'
  ignore_reason: string
  resolved_by_version_id: number | null
  updated_at: string
}

export interface ClauseDiffItem {
  clause_id: string
  ref: string
  status: 'equal' | 'modified' | 'added' | 'removed'
  old_text: string
  new_text: string
  segments: Array<{ op: 'eq' | 'del' | 'ins'; text: string }>
}

export interface RevisionDiff {
  id: number
  source_version_no: number
  target_version_no: number
  similarity_score: number
  changed_clause_count: number
  items: ClauseDiffItem[]
}

export interface ReviewBatchFailure {
  batch_index: number
  clause_range: string
  error: string
}

export interface ReviewExecutionMeta {
  rule_engine_done: boolean
  rule_hit_count: number
  llm_status: 'completed' | 'partial' | 'failed' | 'skipped'
  total_clauses: number
  llm_covered_clauses: number
  llm_batch_count: number
  llm_failed_batches: ReviewBatchFailure[]
  llm_notice: string
}

export interface ReviewDetail {
  contract_id: number
  title: string
  our_entity_id: number | null
  our_entity_name: string
  counterparty_name: string
  direction: 'payable' | 'receivable' | 'bilateral' | 'non_financial'
  status: string
  latest_version_id: number
  latest_version_no: number
  versions: Array<{
    id: number
    version_no: number
    original_filename: string
    parser_engine: string
    page_count: number
    file_sha256: string
    created_at: string
  }>
  clauses: Array<{ clause_id: string; ref: string; text: string }>
  risks: ReviewRisk[]
  latest_diff: RevisionDiff | null
  can_approve: boolean
  approve_block_reason: string
  llm_used: boolean
  llm_notice: string
  review_meta?: ReviewExecutionMeta
  possible_parent_reviews: Array<{
    contract_id: number
    title: string
    latest_version_no: number
    similarity: number
  }>
}

export interface PreSealCandidate {
  contract_id: number
  title: string
  contract_no: string
  counterparty_name: string
  approved_version_no: number
  score: number
  status?: string
}

export interface SmartDiffItem {
  block_id: string
  clause_id: string
  ref: string
  category: 'substantive' | 'fillin' | 'noise'
  title: string
  reason: string
  old_text: string
  new_text: string
  segments: Array<{ op: 'eq' | 'del' | 'ins'; text: string }>
}

export interface SmartDiffReport {
  similarity_score: number
  has_substantive_diff: boolean
  substantive_count: number
  fillin_count: number
  noise_count: number
  summary: string
  items: SmartDiffItem[]
}

export interface ArchiveInspectResponse {
  staging_id: string
  filename: string
  parser_engine: string
  page_count: number
  seal_detected: boolean | null
  matched_contract_id: number | null
  matched_contract_title: string
  matched_candidates: PreSealCandidate[]
  unapproved_candidates?: PreSealCandidate[]
  ocr_char_count?: number
  ocr_text_preview?: string
  prefetch_status?: 'idle' | 'running' | 'ready' | 'failed'
  diff_report: SmartDiffReport | null
  llm_used: boolean
  llm_notice: string
}

export interface ArchivePartyInput {
  party_role: string
  party_name_raw: string
  is_our_entity: boolean
  our_entity_id: number | null
  bank_name: string
  bank_account: string
  is_designated_payee: boolean
}

export interface ArchiveScheduleInput {
  id?: number | null
  seq_no: number
  milestone_name: string
  ratio_percent: number | null
  planned_amount_cents: number
  executed_amount_cents?: number
  remaining_amount_cents?: number | null
  status?: string
  due_date: string | null
  trigger_condition: string
}

export interface MainContractOption {
  id: number
  contract_no: string
  title: string
  effective_amount_cents: number
  direction: string
}

export interface ArchiveExtractFormResponse {
  staging_id: string
  has_pre_seal_approval: boolean
  archived_with_diff_override: boolean
  diff_override_reason: string
  seal_detected: boolean | null
  llm_used: boolean
  llm_notice: string
  contract_no: string
  title: string
  our_entity_id: number | null
  contract_category: 'main' | 'supplement'
  parent_contract_id: number | null
  direction: 'payable' | 'receivable' | 'bilateral' | 'non_financial'
  is_multiparty: boolean
  pricing_mode: 'fixed_amount' | 'framework_open'
  currency: string
  tax_rate_percent: number | null
  original_amount_cents: number
  amount_change_direction?: 'increase' | 'decrease' | 'conflict' | 'none' | null
  amount_direction_conflict?: boolean
  amount_direction_conflict_reason?: string
  subject_matter: string
  sign_date: string | null
  effective_date: string | null
  expiry_date: string | null
  warranty_end_date: string | null
  parties: ArchivePartyInput[]
  schedules: ArchiveScheduleInput[]
  main_contract_options: MainContractOption[]
}

export interface ArchivedContractSummary {
  id: number
  contract_no: string
  title: string
  our_entity_id: number | null
  our_entity_name: string
  contract_category: 'main' | 'supplement'
  parent_contract_id: number | null
  status: string
  direction: string
  is_multiparty: boolean
  pricing_mode: string
  original_amount_cents: number
  effective_amount_cents: number
  subject_matter: string
  effective_date: string | null
  expiry_date: string | null
  has_pre_seal_approval: boolean
  archived_with_diff_override: boolean
  diff_override_reason: string
  supplement_count: number
  counterparty_names: string
  archived_version_id: number | null
  created_at: string
}

export interface PaymentGuardrailAlert {
  code: string
  level: 'rose' | 'amber'
  title: string
  detail: string
}

export interface PaymentGuardrailCheckItem {
  key: 'contract_limit' | 'schedule_limit' | 'payee_account' | 'duplicate_check'
  label: string
  status: 'passed' | 'pending_input' | 'skipped' | 'alert'
  summary: string
}

export interface PaymentGuardrailResult {
  contract_id: number
  contract_title: string
  pricing_mode: string
  effective_amount_cents: number
  paid_cents: number
  inflight_cents: number
  current_amount_cents: number
  projected_cents: number
  progress_percent: number
  expected_payee_name: string
  expected_bank_account: string
  has_risk_alert: boolean
  is_over_contract_limit: boolean
  is_over_schedule_limit: boolean
  is_account_mismatch: boolean
  is_suspected_duplicate: boolean
  alerts: PaymentGuardrailAlert[]
  checks?: PaymentGuardrailCheckItem[]
  passed_check_count?: number
  pending_check_count?: number
  total_check_count?: number
}

export interface PaymentCandidateContract {
  contract_id: number
  contract_no: string
  title: string
  pricing_mode: string
  effective_amount_cents: number
  paid_cents: number
  inflight_cents: number
  payee_name: string
  bank_account: string
  score: number
  confidence?: 'high' | 'medium' | 'low'
  match_reasons?: string[]
}

export interface PaymentScanResponse {
  scan_file_path: string
  scan_file_sha256: string
  parser_engine: string
  llm_used: boolean
  llm_notice: string
  apply_date: string
  applicant: string
  payee_name_raw: string
  bank_name_raw: string
  bank_account_raw: string
  amount_cents: number
  purpose: string
  referenced_contract_no: string
  referenced_contract_title: string
  matched_contract_id: number | null
  matched_schedule_id: number | null
  match_confidence?: 'high' | 'medium' | 'low' | 'none'
  match_status_message?: string
  candidates?: PaymentCandidateContract[]
  guardrail: PaymentGuardrailResult | null
}

export interface PaymentApplication {
  id: number
  apply_no: string
  contract_id: number
  contract_no: string
  contract_title: string
  schedule_id: number | null
  schedule_name: string
  applicant: string
  apply_date: string
  amount_cents: number
  payee_name_raw: string
  bank_name_raw: string
  bank_account_raw: string
  purpose: string
  has_risk_alert: boolean
  alerts: PaymentGuardrailAlert[]
  override_reason: string
  status: 'pending' | 'approved' | 'paid' | 'rejected'
  paid_at: string | null
  created_at: string
}

export interface ReceiptRecord {
  id: number
  receipt_no: string
  contract_id: number
  contract_no: string
  contract_title: string
  schedule_id: number | null
  schedule_name: string
  customer_name: string
  amount_cents: number
  received_at: string
  voucher_no: string
  note: string
  created_at: string
}

export interface ContractLedgerRow {
  id: number
  contract_no: string
  title: string
  our_entity_id: number | null
  our_entity_name: string
  direction: string
  is_multiparty: boolean
  pricing_mode: string
  counterparty_names: string
  subject_matter: string
  original_amount_cents: number
  effective_amount_cents: number
  supplement_count: number
  executed_cents: number
  inflight_cents: number
  unallocated_receipt_cents?: number
  remaining_cents: number | null
  progress_percent: number
  effective_date: string | null
  expiry_date: string | null
  has_pre_seal_approval: boolean
  archived_with_diff_override: boolean
  diff_override_reason: string
  status: string
  archived_version_id: number | null
}

export interface CashflowLedgerRow {
  record_type: 'payment' | 'receipt'
  record_id: number
  doc_no: string
  biz_date: string
  contract_id: number
  contract_no: string
  contract_title: string
  our_entity_name: string
  counterparty_name: string
  amount_cents: number
  status: string
  has_risk_alert: boolean
  override_reason: string
  note: string
}

export interface CounterpartyLedgerRow {
  counterparty_id: number
  name: string
  roles: Array<'vendor' | 'customer' | 'participant'>
  contract_count: number
  payable_total_cents: number
  paid_cents: number
  payable_remaining_cents: number
  receivable_total_cents: number
  received_cents: number
  receivable_remaining_cents: number
  alert_count: number
  default_bank_account: string
  needs_allocation_review?: boolean
  allocation_note?: string
}

export interface DashboardSummary {
  active_contract_count: number
  active_effective_total_cents: number
  payable_remaining_cents: number
  inflight_payable_cents: number
  receivable_remaining_cents: number
  received_total_cents: number
  unallocated_receipt_total_cents?: number
  pending_review_count: number
  approved_pre_seal_count: number
  high_risk_identified_count: number
  tamper_blocked_count: number
  payment_alert_count: number
  upcoming_alerts: Array<{
    alert_type: string
    badge_label: string
    severity: 'rose' | 'amber' | 'emerald' | 'indigo'
    contract_id: number
    schedule_id?: number | null
    direction?: string
    contract_title: string
    counterparty_name: string
    due_date: string
    days_left: number
    amount_cents: number | null
    description: string
  }>
  pending_reviews: Array<{ id: number; title: string; status: string; updated_at: string }>
}

export interface ArchivedContractDetail extends ArchivedContractSummary {
  parties: ArchivePartyInput[]
  schedules: Array<ArchiveScheduleInput & { id?: number }>
  unallocated_receipt_cents?: number
}

export interface BackgroundTask {
  id: string
  task_type: 'review_upload' | 'review_revision' | 'archive_inspect' | 'archive_extract' | 'payment_scan' | string
  title: string
  status: 'queued' | 'running' | 'completed' | 'failed'
  progress: number
  stage_message: string
  result_nav: 'review' | 'archive' | 'finance' | ''
  result_ref_id: string
  result_data: Record<string, unknown>
  error_message: string
  is_read: boolean
  created_at: string
  updated_at: string
  finished_at: string | null
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    credentials: 'include',
    ...init,
  })
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`
    try {
      const data = await res.json()
      msg = data?.detail?.message || data?.message || msg
    } catch {
      // ignore non-json error body
    }
    throw new Error(msg)
  }
  return res.json() as Promise<T>
}

export const api = {
  getHealth: () => request<HealthResponse>('/api/v1/health'),
  login: (password: string) =>
    request<{ password_enabled: boolean; authenticated: boolean }>('/api/v1/auth/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ password }),
    }),
  logout: () =>
    request<{ password_enabled: boolean; authenticated: boolean }>('/api/v1/auth/logout', {
      method: 'POST',
    }),

  getAiSettings: () => request<AiSettings>('/api/v1/settings/ai'),
  listAiPresets: () => request<AiModelPresetsResponse>('/api/v1/settings/ai/presets'),
  updateAiSettings: (payload: Record<string, unknown>) =>
    request<AiSettings>('/api/v1/settings/ai', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  testAiSettings: (payload?: Record<string, unknown>) =>
    request<AiTestResult>('/api/v1/settings/ai/test', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload ?? {}),
    }),

  listOurEntities: () => request<OurEntity[]>('/api/v1/settings/our-entities'),
  createOurEntity: (payload: Partial<OurEntity>) =>
    request<OurEntity>('/api/v1/settings/our-entities', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  updateOurEntity: (id: number, payload: Partial<OurEntity>) =>
    request<OurEntity>(`/api/v1/settings/our-entities/${id}`, {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  deleteOurEntity: (id: number) =>
    request<{ ok: boolean }>(`/api/v1/settings/our-entities/${id}`, {
      method: 'DELETE',
    }),

  getReviewRules: () => request<ReviewRulesSettings>('/api/v1/settings/review-rules'),
  updateReviewRules: (enabled_rule_ids: string[], custom_preferences_text: string) =>
    request<ReviewRulesSettings>('/api/v1/settings/review-rules', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ enabled_rule_ids, custom_preferences_text }),
    }),

  getSecuritySettings: () => request<SecuritySettings>('/api/v1/settings/security'),
  updateSecuritySettings: (payload: Record<string, unknown>) =>
    request<SecuritySettings>('/api/v1/settings/security', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  previewParseDocument: (files: File[]) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    return request<ParsedDocumentPreview>('/api/v1/parser/preview', {
      method: 'POST',
      body: fd,
    })
  },

  exportBackup: async () => {
    const res = await fetch('/api/v1/backup/export', { method: 'POST', credentials: 'include' })
    if (!res.ok) throw new Error('导出备份失败')
    const blob = await res.blob()
    const disposition = res.headers.get('content-disposition') || ''
    const match = disposition.match(/filename="([^"]+)"/)
    const filename = match ? match[1] : 'contract-backup.zip'
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = filename
    a.click()
    URL.revokeObjectURL(url)
    return filename
  },

  restoreBackup: (file: File) => {
    const fd = new FormData()
    fd.append('file', file)
    return request<{ ok: boolean; restored_files_count: number; message: string }>('/api/v1/backup/restore', {
      method: 'POST',
      body: fd,
    })
  },

  // Phase 1: Pre-Seal Review
  listReviews: (params?: { status?: string; our_entity_id?: string }) => {
    const qs = new URLSearchParams()
    if (params?.status && params.status !== 'ALL') qs.set('status', params.status)
    if (params?.our_entity_id && params.our_entity_id !== 'ALL') qs.set('our_entity_id', params.our_entity_id)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<ReviewQueueItem[]>(`/api/v1/reviews${suffix}`)
  },
  getReviewDetail: (contractId: number) => request<ReviewDetail>(`/api/v1/reviews/${contractId}`),
  uploadReviewContractAsync: (files: File[], ourEntityId?: string, directionHint?: string, titleHint?: string) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    if (ourEntityId && ourEntityId !== 'ALL') fd.append('our_entity_id', ourEntityId)
    if (directionHint) fd.append('direction_hint', directionHint)
    if (titleHint) fd.append('title_hint', titleHint)
    return request<BackgroundTask>('/api/v1/reviews/upload?async_mode=true', { method: 'POST', body: fd })
  },
  updateRiskAction: (contractId: number, riskId: number, user_action: 'pending' | 'modify' | 'ignore', ignore_reason = '') =>
    request<ReviewDetail>(`/api/v1/reviews/${contractId}/risks/${riskId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ user_action, ignore_reason }),
    }),
  uploadReviewRevisionAsync: (contractId: number, files: File[]) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    return request<BackgroundTask>(`/api/v1/reviews/${contractId}/revisions?async_mode=true`, { method: 'POST', body: fd })
  },
  approveReview: (contractId: number, confirm_note = '') =>
    request<ReviewDetail>(`/api/v1/reviews/${contractId}/approve`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ confirm_note }),
    }),
  exportReviewComments: async (contractId: number, format: 'docx' | 'markdown' = 'docx') => {
    const res = await fetch(`/api/v1/reviews/${contractId}/export-comments?format=${format}`, {
      credentials: 'include',
    })
    if (!res.ok) throw new Error('导出审阅意见失败')
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `review_${contractId}.${format === 'docx' ? 'docx' : 'md'}`
    a.click()
    URL.revokeObjectURL(url)
  },

  // Phase 2: Post-Seal Archive & Contracts
  inspectArchiveFilesAsync: (files: File[], manualPreSealContractId?: number | null) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    if (manualPreSealContractId) fd.append('manual_pre_seal_contract_id', String(manualPreSealContractId))
    return request<BackgroundTask>('/api/v1/archive/inspect?async_mode=true', { method: 'POST', body: fd })
  },
  getArchiveStaging: (stagingId: string, triggerPrefetch = false) =>
    request<ArchiveInspectResponse>(
      `/api/v1/archive/staging/${stagingId}${triggerPrefetch ? '?trigger_prefetch=true' : ''}`,
    ),
  rematchArchiveStaging: (stagingId: string, pre_seal_contract_id: number | null) =>
    request<ArchiveInspectResponse>(`/api/v1/archive/staging/${stagingId}/rematch`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ pre_seal_contract_id }),
    }),
  cancelArchiveStaging: (stagingId: string, note = '') =>
    request<{ ok: boolean; tamper_blocked: boolean }>(`/api/v1/archive/staging/${stagingId}/cancel`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ note }),
    }),
  extractArchiveStagingSync: (
    stagingId: string,
    override_diff = false,
    override_reason = '',
    skip_ai = false,
  ) =>
    request<ArchiveExtractFormResponse>(`/api/v1/archive/staging/${stagingId}/extract`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ override_diff, override_reason, skip_ai }),
    }),
  extractArchiveStagingAsync: (
    stagingId: string,
    override_diff = false,
    override_reason = '',
    skip_ai = false,
  ) =>
    request<BackgroundTask>(`/api/v1/archive/staging/${stagingId}/extract?async_mode=true`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ override_diff, override_reason, skip_ai }),
    }),
  commitArchiveStaging: (stagingId: string, payload: Record<string, unknown>) =>
    request<ArchivedContractSummary>(`/api/v1/archive/staging/${stagingId}/commit`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listArchivedContracts: (params?: { our_entity_id?: string; direction?: string; keyword?: string }) => {
    const qs = new URLSearchParams()
    if (params?.our_entity_id && params.our_entity_id !== 'ALL') qs.set('our_entity_id', params.our_entity_id)
    if (params?.direction && params.direction !== 'ALL') qs.set('direction', params.direction)
    if (params?.keyword) qs.set('keyword', params.keyword)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<ArchivedContractSummary[]>(`/api/v1/contracts${suffix}`)
  },
  getContractDetail: (contractId: number) => request<ArchivedContractDetail>(`/api/v1/contracts/${contractId}`),

  // Phase 3: Finance, Reports & Dashboard
  scanPaymentFilesAsync: (files: File[]) => {
    const fd = new FormData()
    files.forEach((f) => fd.append('files', f))
    return request<BackgroundTask>('/api/v1/payments/scan?async_mode=true', { method: 'POST', body: fd })
  },
  checkPaymentGuardrails: (payload: Record<string, unknown>) =>
    request<PaymentGuardrailResult>('/api/v1/payments/check-guardrails', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  createPayment: (payload: Record<string, unknown>) =>
    request<PaymentApplication>('/api/v1/payments', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listPayments: (params?: { status?: string; keyword?: string }) => {
    const qs = new URLSearchParams()
    if (params?.status && params.status !== 'ALL') qs.set('status', params.status)
    if (params?.keyword) qs.set('keyword', params.keyword)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<PaymentApplication[]>(`/api/v1/payments${suffix}`)
  },
  updatePaymentStatus: (paymentId: number, status: 'approved' | 'paid' | 'rejected', paid_at?: string) =>
    request<PaymentApplication>(`/api/v1/payments/${paymentId}/status`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status, paid_at }),
    }),
  createReceipt: (payload: Record<string, unknown>) =>
    request<ReceiptRecord>('/api/v1/receipts', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),
  listReceipts: () => request<ReceiptRecord[]>('/api/v1/receipts'),

  getDashboardSummary: (ourEntityId?: string) => {
    const qs = ourEntityId && ourEntityId !== 'ALL' ? `?our_entity_id=${ourEntityId}` : ''
    return request<DashboardSummary>(`/api/v1/dashboard/summary${qs}`)
  },
  getContractLedger: (params?: { our_entity_id?: string; direction?: string; keyword?: string }) => {
    const qs = new URLSearchParams()
    if (params?.our_entity_id && params.our_entity_id !== 'ALL') qs.set('our_entity_id', params.our_entity_id)
    if (params?.direction && params.direction !== 'ALL') qs.set('direction', params.direction)
    if (params?.keyword) qs.set('keyword', params.keyword)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<ContractLedgerRow[]>(`/api/v1/reports/contracts${suffix}`)
  },
  getCashflowLedger: (params?: { type?: string; our_entity_id?: string; only_alerts?: boolean; keyword?: string }) => {
    const qs = new URLSearchParams()
    if (params?.type) qs.set('type', params.type)
    if (params?.our_entity_id && params.our_entity_id !== 'ALL') qs.set('our_entity_id', params.our_entity_id)
    if (params?.only_alerts) qs.set('only_alerts', 'true')
    if (params?.keyword) qs.set('keyword', params.keyword)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<CashflowLedgerRow[]>(`/api/v1/reports/cashflow${suffix}`)
  },
  getCounterpartyLedger: (params?: { role?: string; our_entity_id?: string; keyword?: string }) => {
    const qs = new URLSearchParams()
    if (params?.role) qs.set('role', params.role)
    if (params?.our_entity_id && params.our_entity_id !== 'ALL') qs.set('our_entity_id', params.our_entity_id)
    if (params?.keyword) qs.set('keyword', params.keyword)
    const suffix = qs.toString() ? `?${qs.toString()}` : ''
    return request<CounterpartyLedgerRow[]>(`/api/v1/reports/counterparties${suffix}`)
  },
  exportLedgerExcel: async (
    ledger: 'contracts' | 'cashflow' | 'counterparties',
    params?: {
      our_entity_id?: string
      direction?: string
      role?: string
      only_alerts?: boolean
      cf_type?: string
      keyword?: string
    },
  ) => {
    const qs = new URLSearchParams({ ledger })
    if (params?.our_entity_id && params.our_entity_id !== 'ALL') qs.set('our_entity_id', params.our_entity_id)
    if (params?.direction && params.direction !== 'ALL') qs.set('direction', params.direction)
    if (params?.role && params.role !== 'all') qs.set('role', params.role)
    if (params?.only_alerts) qs.set('only_alerts', 'true')
    if (params?.cf_type && params.cf_type !== 'all') qs.set('cf_type', params.cf_type)
    if (params?.keyword) qs.set('keyword', params.keyword)
    const res = await fetch(`/api/v1/reports/export?${qs.toString()}`, { credentials: 'include' })
    if (!res.ok) throw new Error('导出 Excel 失败')
    const blob = await res.blob()
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${ledger}_ledger.xlsx`
    a.click()
    URL.revokeObjectURL(url)
  },

  // Background Task Queue
  listTasks: (limit = 30) => request<BackgroundTask[]>(`/api/v1/tasks?limit=${limit}`),
  getTask: (taskId: string) => request<BackgroundTask>(`/api/v1/tasks/${taskId}`),
  ackTask: (taskId: string) => request<BackgroundTask>(`/api/v1/tasks/${taskId}/ack`, { method: 'POST' }),
  deleteTask: (taskId: string) => request<{ ok: boolean }>(`/api/v1/tasks/${taskId}`, { method: 'DELETE' }),
}
