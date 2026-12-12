import React, { useEffect, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  CreditCard,
  Loader2,
  ShieldAlert,
  ShieldCheck,
  Upload,
  Wallet,
} from 'lucide-react'
import {
  api,
  type ArchivedContractDetail,
  type ArchivedContractSummary,
  type BackgroundTask,
  type PaymentApplication,
  type PaymentGuardrailResult,
  type PaymentScanResponse,
  type ReceiptRecord,
} from '../api/client'
import { MultiFilePicker } from '../components/MultiFilePicker'

interface FinancePageProps {
  selectedEntityId: string
  onNotify: (msg: string) => void
  onTaskSubmitted: (task: BackgroundTask) => void
  openedTask: BackgroundTask | null
  onConsumeOpenedTask: () => void
}

function fmtCents(c: number): string {
  return '¥' + (c / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function yuanStrToCents(val: string): number {
  const cleaned = val.replace(/,/g, '').trim()
  if (!cleaned || isNaN(Number(cleaned))) return 0
  const [intPart, decPart = ''] = cleaned.split('.')
  return Math.max(0, Number(intPart || '0') * 100 + Number((decPart + '00').slice(0, 2)))
}

export const FinancePage: React.FC<FinancePageProps> = ({
  selectedEntityId,
  onNotify,
  onTaskSubmitted,
  openedTask,
  onConsumeOpenedTask,
}) => {
  const [tab, setTab] = useState<'payment' | 'receipt'>('payment')
  const [payableContracts, setPayableContracts] = useState<ArchivedContractSummary[]>([])
  const [receivableContracts, setReceivableContracts] = useState<ArchivedContractSummary[]>([])
  const [selectedContractDetail, setSelectedContractDetail] = useState<ArchivedContractDetail | null>(null)
  const [payments, setPayments] = useState<PaymentApplication[]>([])
  const [receipts, setReceipts] = useState<ReceiptRecord[]>([])

  // Multi-file Payment Scan modal state
  const [showScanModal, setShowScanModal] = useState(false)
  const [scanFiles, setScanFiles] = useState<File[]>([])
  const [scanning, setScanning] = useState(false)
  const [submitting, setSubmitting] = useState(false)
  const [contractId, setContractId] = useState<string>('')
  const [scheduleId, setScheduleId] = useState<string>('')
  const [amountYuan, setAmountYuan] = useState<string>('')
  const [payeeName, setPayeeName] = useState<string>('')
  const [bankName, setBankName] = useState<string>('')
  const [bankAccount, setBankAccount] = useState<string>('')
  const [applicant, setApplicant] = useState<string>('')
  const [applyDate, setApplyDate] = useState<string>(new Date().toISOString().slice(0, 10))
  const [purpose, setPurpose] = useState<string>('')
  const [scanMeta, setScanMeta] = useState<{ path: string; sha: string }>({ path: '', sha: '' })
  const [overrideReason, setOverrideReason] = useState<string>('')
  const [guardrail, setGuardrail] = useState<PaymentGuardrailResult | null>(null)

  // Receipt Form state
  const [recContractId, setRecContractId] = useState<string>('')
  const [recAmountYuan, setRecAmountYuan] = useState<string>('')
  const [recDate, setRecDate] = useState<string>(new Date().toISOString().slice(0, 10))
  const [recVoucher, setRecVoucher] = useState<string>('')
  const [recNote, setRecNote] = useState<string>('')

  const refreshAll = async () => {
    try {
      const [allC, payList, recList] = await Promise.all([
        api.listArchivedContracts({ our_entity_id: selectedEntityId }),
        api.listPayments(),
        api.listReceipts(),
      ])
      const mains = allC.filter((c) => c.contract_category === 'main')
      const pays = mains.filter((c) => c.direction === 'payable' || c.direction === 'bilateral')
      const recs = mains.filter((c) => c.direction === 'receivable' || c.direction === 'bilateral')
      setPayableContracts(pays)
      setReceivableContracts(recs)
      setPayments(payList)
      setReceipts(recList)

      if (!contractId && pays.length > 0) setContractId(String(pays[0].id))
      if (!recContractId && recs.length > 0) setRecContractId(String(recs[0].id))
    } catch (err: unknown) {
      onNotify(`加载资金数据失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  useEffect(() => {
    refreshAll()
  }, [selectedEntityId])

  // 当用户从后台任务完成弹窗或任务列表点击「查看结果」时自动回填付款申请单
  useEffect(() => {
    if (!openedTask) return
    if (openedTask.task_type === 'payment_scan' && openedTask.result_data) {
      const res = openedTask.result_data as unknown as PaymentScanResponse
      setTab('payment')
      if (res.matched_contract_id) setContractId(String(res.matched_contract_id))
      if (res.matched_schedule_id) setScheduleId(String(res.matched_schedule_id))
      setAmountYuan(res.amount_cents > 0 ? (res.amount_cents / 100).toFixed(2) : '')
      setPayeeName(res.payee_name_raw || '')
      setBankName(res.bank_name_raw || '')
      setBankAccount(res.bank_account_raw || '')
      setApplicant(res.applicant || '')
      setApplyDate(res.apply_date || new Date().toISOString().slice(0, 10))
      setPurpose(res.purpose || '')
      setScanMeta({ path: res.scan_file_path || '', sha: res.scan_file_sha256 || '' })
      if (res.guardrail) setGuardrail(res.guardrail)
      onNotify(
        res.guardrail?.has_risk_alert
          ? `🚨 已载入付款单识别结果：触发 ${res.guardrail.alerts.length} 项风控预警！`
          : '✅ 已载入后台付款单 OCR 识别结果，请核对后提交',
      )
    }
    onConsumeOpenedTask()
  }, [openedTask])

  useEffect(() => {
    if (!contractId) {
      setSelectedContractDetail(null)
      return
    }
    api.getContractDetail(Number(contractId)).then(setSelectedContractDetail).catch(() => {})
  }, [contractId])

  // Real-time 4-layer guardrail evaluation whenever key payment inputs change
  useEffect(() => {
    const cid = Number(contractId)
    const cents = yuanStrToCents(amountYuan)
    if (!cid || cents <= 0) {
      setGuardrail(null)
      return
    }
    const timer = window.setTimeout(() => {
      api
        .checkPaymentGuardrails({
          contract_id: cid,
          schedule_id: scheduleId ? Number(scheduleId) : null,
          amount_cents: cents,
          payee_name_raw: payeeName,
          bank_account_raw: bankAccount,
          apply_date: applyDate,
        })
        .then(setGuardrail)
        .catch(() => {})
    }, 220)
    return () => window.clearTimeout(timer)
  }, [contractId, scheduleId, amountYuan, payeeName, bankAccount, applyDate])

  const handleScanPaymentSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (scanFiles.length === 0) return
    setScanning(true)
    try {
      const task = await api.scanPaymentFilesAsync(scanFiles)
      setShowScanModal(false)
      setScanFiles([])
      onTaskSubmitted(task)
    } catch (err: unknown) {
      onNotify(`提交付款单后台识别失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setScanning(false)
    }
  }

  const handleSubmitPayment = async (e: React.FormEvent) => {
    e.preventDefault()
    const cents = yuanStrToCents(amountYuan)
    if (!contractId || cents <= 0 || !payeeName.trim()) {
      onNotify('请先选择关联合同并填写有效金额和收款单位')
      return
    }
    if (guardrail?.has_risk_alert && !overrideReason.trim()) {
      onNotify('⚠️ 当前触发风控预警，必须填写特批放行原因才能提交！')
      return
    }
    setSubmitting(true)
    try {
      const created = await api.createPayment({
        contract_id: Number(contractId),
        schedule_id: scheduleId ? Number(scheduleId) : null,
        applicant,
        apply_date: applyDate,
        amount_cents: cents,
        payee_name_raw: payeeName,
        bank_name_raw: bankName,
        bank_account_raw: bankAccount,
        purpose,
        scan_file_path: scanMeta.path,
        scan_file_sha256: scanMeta.sha,
        override_reason: overrideReason,
      })
      setAmountYuan('')
      setOverrideReason('')
      setGuardrail(null)
      await refreshAll()
      onNotify(
        created.has_risk_alert
          ? `⚠️ 已按特批理由留痕登记付款申请 ${created.apply_no}`
          : `✅ 付款申请 ${created.apply_no} 已通过四重防线并登记待打款`,
      )
    } catch (err: unknown) {
      onNotify(`提交付款申请失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setSubmitting(false)
    }
  }

  const handleUpdatePayStatus = async (id: number, status: 'paid' | 'rejected') => {
    try {
      await api.updatePaymentStatus(id, status)
      await refreshAll()
      onNotify(status === 'paid' ? '💸 已标记为实际打款，合同台账与供应商台账已实时回写！' : '已驳回作废该付款申请')
    } catch (err: unknown) {
      onNotify(`状态更新失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleSubmitReceipt = async (e: React.FormEvent) => {
    e.preventDefault()
    const cents = yuanStrToCents(recAmountYuan)
    if (!recContractId || cents <= 0) {
      onNotify('请选择收款合同并输入有效到账金额')
      return
    }
    try {
      await api.createReceipt({
        contract_id: Number(recContractId),
        amount_cents: cents,
        received_at: recDate,
        voucher_no: recVoucher,
        note: recNote,
      })
      setRecAmountYuan('')
      setRecVoucher('')
      setRecNote('')
      await refreshAll()
      onNotify('💰 收款登记成功，客户台账应收余额已自动核减！')
    } catch (err: unknown) {
      onNotify(`登记收款失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex gap-2 border-b border-slate-200 pb-2">
        <button
          onClick={() => setTab('payment')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold ${
            tab === 'payment' ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 border border-slate-200'
          }`}
        >
          <CreditCard className="h-4 w-4" /> 付款申请（扫描录入 + 四重防线）
        </button>
        <button
          onClick={() => setTab('receipt')}
          className={`inline-flex items-center gap-2 rounded-lg px-4 py-2 text-sm font-semibold ${
            tab === 'receipt' ? 'bg-emerald-600 text-white' : 'bg-white text-slate-600 border border-slate-200'
          }`}
        >
          <Wallet className="h-4 w-4" /> 轻量收款登记（应收核销）
        </button>
      </div>

      {tab === 'payment' ? (
        <div className="space-y-5">
          <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
            {/* Left: Scan & Form */}
            <form onSubmit={handleSubmitPayment} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-3.5">
              <div className="flex items-center justify-between border-b border-slate-100 pb-3">
                <h3 className="text-sm font-bold text-slate-900">扫描 / 录入付款申请单</h3>
                <button
                  type="button"
                  onClick={() => {
                    setScanFiles([])
                    setShowScanModal(true)
                  }}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                >
                  <Upload className="h-3.5 w-3.5" /> 扫描上传付款单（支持多图）
                </button>
              </div>

              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">匹配归档付款合同 *</label>
                <select
                  required
                  value={contractId}
                  onChange={(e) => {
                    setContractId(e.target.value)
                    setScheduleId('')
                  }}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                >
                  <option value="">请选择已归档付款合同...</option>
                  {payableContracts.map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.contract_no || `#${c.id}`} · {c.title}（
                      {c.pricing_mode === 'framework_open' ? '框架无总额' : `生效额 ${fmtCents(c.effective_amount_cents)}`}）
                    </option>
                  ))}
                </select>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-xs font-semibold text-slate-600">对应付款节点（可选）</label>
                  <select
                    value={scheduleId}
                    onChange={(e) => setScheduleId(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs"
                  >
                    <option value="">不指定具体节点</option>
                    {(selectedContractDetail?.schedules || []).map((s, i) => (
                      <option key={s.id ?? i} value={s.id ? String(s.id) : ''}>
                        {s.milestone_name}（计划 {fmtCents(s.planned_amount_cents)}）
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-xs font-semibold text-slate-600">本次申请金额（元）*</label>
                  <input
                    required
                    value={amountYuan}
                    onChange={(e) => setAmountYuan(e.target.value)}
                    placeholder="如 150000.00"
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-xs font-semibold text-slate-600">收款单位全称 *</label>
                  <input
                    required
                    value={payeeName}
                    onChange={(e) => setPayeeName(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-semibold text-slate-600">收款银行账号</label>
                  <input
                    value={bankAccount}
                    onChange={(e) => setBankAccount(e.target.value)}
                    placeholder="将自动比对合同约定账号"
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
                  />
                </div>
              </div>

              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="mb-1 block text-xs font-semibold text-slate-600">申请人 / 部门</label>
                  <input
                    value={applicant}
                    onChange={(e) => setApplicant(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-xs font-semibold text-slate-600">申请日期 *</label>
                  <input
                    type="date"
                    required
                    value={applyDate}
                    onChange={(e) => setApplyDate(e.target.value)}
                    className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                  />
                </div>
              </div>

              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">付款事由 / 摘要</label>
                <input
                  value={purpose}
                  onChange={(e) => setPurpose(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                />
              </div>

              {guardrail?.has_risk_alert && (
                <div className="rounded-lg border border-rose-200 bg-rose-50 p-3 space-y-1.5">
                  <label className="block text-xs font-bold text-rose-800">
                    柔性拦截：触发风控预警，如需特批放行必须填写说明（永久留痕）*
                  </label>
                  <input
                    value={overrideReason}
                    onChange={(e) => setOverrideReason(e.target.value)}
                    placeholder="如：已电话确认更换账号并经老板书面特批..."
                    className="w-full rounded border border-rose-300 bg-white px-3 py-1.5 text-xs"
                  />
                </div>
              )}

              <div className="flex justify-end pt-1">
                <button
                  type="submit"
                  disabled={submitting}
                  className={`inline-flex items-center gap-1.5 rounded-lg px-5 py-2 text-xs font-semibold text-white disabled:opacity-50 ${
                    guardrail?.has_risk_alert ? 'bg-rose-600 hover:bg-rose-700' : 'bg-emerald-600 hover:bg-emerald-700'
                  }`}
                >
                  {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {guardrail?.has_risk_alert ? '⚠️ 填因特批并保存付款申请' : '✅ 通过防线校验，登记待打款'}
                </button>
              </div>
            </form>

            {/* Right: Real-Time 4-Layer Guardrail Panel */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col">
              <div className="mb-3 flex items-center justify-between border-b border-slate-100 pb-3">
                <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
                  {guardrail?.has_risk_alert ? (
                    <ShieldAlert className="h-4 w-4 text-rose-600" />
                  ) : (
                    <ShieldCheck className="h-4 w-4 text-emerald-600" />
                  )}
                  实时四重财务风控防线校验
                </h3>
                {guardrail && (
                  <span
                    className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
                      guardrail.has_risk_alert ? 'bg-rose-100 text-rose-700' : 'bg-emerald-100 text-emerald-700'
                    }`}
                  >
                    {guardrail.has_risk_alert ? `触发 ${guardrail.alerts.length} 项预警` : '四重防线全通过'}
                  </span>
                )}
              </div>

              {!guardrail ? (
                <div className="flex flex-1 flex-col items-center justify-center py-12 text-center text-xs text-slate-400">
                  上传付款申请单或填写左侧合同与金额后，系统将实时校验：
                  <br />① 超合同生效总额（含在途） ② 超节点余额 ③ 户名/银行账号防诈 ④ 7天内重复申请
                </div>
              ) : (
                <div className="space-y-3">
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 space-y-2 text-xs">
                    <div className="flex justify-between">
                      <span className="text-slate-600">累计口径（已实付 + 在途 + 本次）</span>
                      <span className="font-mono font-bold text-slate-900">
                        {fmtCents(guardrail.projected_cents)} /{' '}
                        {guardrail.pricing_mode === 'framework_open'
                          ? '框架无固定上限'
                          : fmtCents(guardrail.effective_amount_cents)}
                      </span>
                    </div>
                    {guardrail.pricing_mode === 'fixed_amount' && (
                      <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-200">
                        <div
                          className={`h-full rounded-full ${
                            guardrail.is_over_contract_limit
                              ? 'bg-rose-600'
                              : guardrail.progress_percent > 85
                              ? 'bg-amber-500'
                              : 'bg-indigo-600'
                          }`}
                          style={{ width: `${guardrail.progress_percent}%` }}
                        />
                      </div>
                    )}
                    <div className="flex flex-wrap gap-4 text-[11.5px] text-slate-500">
                      <span>已实付：{fmtCents(guardrail.paid_cents)}</span>
                      <span>在途待打款：{fmtCents(guardrail.inflight_cents)}</span>
                      <span>本次申请：{fmtCents(guardrail.current_amount_cents)}</span>
                    </div>
                    {guardrail.expected_bank_account && (
                      <div className="border-t border-slate-200 pt-1.5 text-[11px] text-slate-500">
                        合同约定收款基准：{guardrail.expected_payee_name} ·{' '}
                        <code className="font-mono text-slate-700">{guardrail.expected_bank_account}</code>
                      </div>
                    )}
                  </div>

                  {guardrail.alerts.length === 0 ? (
                    <div className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
                      <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
                      <span>四重风控防线校验全部通过，未发现超额、账号篡改或重复请款风险。</span>
                    </div>
                  ) : (
                    <div className="space-y-2">
                      {guardrail.alerts.map((a, i) => (
                        <div
                          key={i}
                          className={`flex items-start gap-2 rounded-lg border p-3 text-xs ${
                            a.level === 'rose'
                              ? 'border-rose-200 bg-rose-50 text-rose-900'
                              : 'border-amber-200 bg-amber-50 text-amber-900'
                          }`}
                        >
                          <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                          <div>
                            <div className="font-bold">{a.title}</div>
                            <div className="mt-0.5">{a.detail}</div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Payment List Table */}
          <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="border-b border-slate-200 px-5 py-3 text-sm font-bold text-slate-900">
              付款申请与打款执行列表（共 {payments.length} 笔）
            </div>
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                  <tr>
                    <th className="px-4 py-2.5">申请单号 / 日期</th>
                    <th className="px-4 py-2.5">关联合同</th>
                    <th className="px-4 py-2.5">收款单位 / 账号</th>
                    <th className="px-4 py-2.5">金额</th>
                    <th className="px-4 py-2.5">风控结果</th>
                    <th className="px-4 py-2.5">执行状态</th>
                    <th className="px-4 py-2.5 text-right">操作</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {payments.length === 0 ? (
                    <tr>
                      <td colSpan={7} className="px-4 py-8 text-center text-slate-400">
                        暂无付款申请记录。
                      </td>
                    </tr>
                  ) : (
                    payments.map((p) => (
                      <tr key={p.id} className="hover:bg-slate-50">
                        <td className="px-4 py-3 font-mono">
                          <div className="font-bold text-slate-900">{p.apply_no}</div>
                          <div className="text-[11px] text-slate-400">{p.apply_date}</div>
                        </td>
                        <td className="px-4 py-3">
                          <div className="font-semibold text-slate-800">{p.contract_title}</div>
                          {p.schedule_name && <div className="text-[11px] text-slate-400">{p.schedule_name}</div>}
                        </td>
                        <td className="px-4 py-3">
                          <div>{p.payee_name_raw}</div>
                          <div className="font-mono text-[11px] text-slate-400">{p.bank_account_raw || '—'}</div>
                        </td>
                        <td className="px-4 py-3 font-mono font-bold text-slate-900">{fmtCents(p.amount_cents)}</td>
                        <td className="px-4 py-3">
                          {p.has_risk_alert ? (
                            <div>
                              <span className="rounded-full bg-rose-100 px-2 py-0.5 font-semibold text-rose-700">⚠️ 特批放行</span>
                              <div className="mt-0.5 text-[11px] text-rose-600">{p.override_reason}</div>
                            </div>
                          ) : (
                            <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700">校验正常</span>
                          )}
                        </td>
                        <td className="px-4 py-3">
                          <span
                            className={`rounded-full px-2 py-0.5 font-semibold ${
                              p.status === 'paid'
                                ? 'bg-emerald-50 text-emerald-700'
                                : p.status === 'rejected'
                                ? 'bg-slate-100 text-slate-500'
                                : 'bg-amber-50 text-amber-700'
                            }`}
                          >
                            {p.status === 'paid' ? `已实付 (${p.paid_at || ''})` : p.status === 'rejected' ? '已驳回' : '待打款(在途)'}
                          </span>
                        </td>
                        <td className="px-4 py-3 text-right space-x-2">
                          {(p.status === 'pending' || p.status === 'approved') && (
                            <>
                              <button
                                onClick={() => handleUpdatePayStatus(p.id, 'paid')}
                                className="rounded bg-indigo-600 px-2.5 py-1 font-semibold text-white hover:bg-indigo-700"
                              >
                                确认已打款
                              </button>
                              <button
                                onClick={() => handleUpdatePayStatus(p.id, 'rejected')}
                                className="rounded border border-slate-300 px-2 py-1 text-slate-600 hover:bg-slate-50"
                              >
                                驳回
                              </button>
                            </>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      ) : (
        /* TAB 2: RECEIPT REGISTRATION */
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <form onSubmit={handleSubmitReceipt} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-3.5">
            <h3 className="border-b border-slate-100 pb-3 text-sm font-bold text-slate-900">💰 登记客户回款（核销销售合同应收）</h3>
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">选择收款合同 *</label>
              <select
                required
                value={recContractId}
                onChange={(e) => setRecContractId(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              >
                <option value="">请选择已归档收款合同...</option>
                {receivableContracts.map((c) => (
                  <option key={c.id} value={String(c.id)}>
                    {c.contract_no || `#${c.id}`} · {c.title}（总额 {fmtCents(c.effective_amount_cents)}）
                  </option>
                ))}
              </select>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">本次到账金额（元）*</label>
                <input
                  required
                  value={recAmountYuan}
                  onChange={(e) => setRecAmountYuan(e.target.value)}
                  placeholder="如 120000.00"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">实际到账日期 *</label>
                <input
                  type="date"
                  required
                  value={recDate}
                  onChange={(e) => setRecDate(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
                />
              </div>
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">银行回单号（可选）</label>
              <input
                value={recVoucher}
                onChange={(e) => setRecVoucher(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">回款备注</label>
              <input
                value={recNote}
                onChange={(e) => setRecNote(e.target.value)}
                placeholder="如：第1期项目启动款"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              />
            </div>
            <div className="flex justify-end pt-1">
              <button
                type="submit"
                className="rounded-lg bg-emerald-600 px-5 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
              >
                ✅ 确认登记收款并回写客户台账
              </button>
            </div>
          </form>

          <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
            <div className="border-b border-slate-200 px-5 py-3 text-sm font-bold text-slate-900">
              近期收款核销记录（共 {receipts.length} 笔）
            </div>
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="px-4 py-2.5">单号 / 到账日</th>
                  <th className="px-4 py-2.5">收款合同 / 客户</th>
                  <th className="px-4 py-2.5">实收金额</th>
                  <th className="px-4 py-2.5">备注</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {receipts.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="px-4 py-8 text-center text-slate-400">
                      暂无收款登记记录。
                    </td>
                  </tr>
                ) : (
                  receipts.map((r) => (
                    <tr key={r.id}>
                      <td className="px-4 py-3 font-mono">
                        <div className="font-bold">{r.receipt_no}</div>
                        <div className="text-[11px] text-slate-400">{r.received_at}</div>
                      </td>
                      <td className="px-4 py-3">
                        <div className="font-semibold">{r.contract_title}</div>
                        <div className="text-[11px] text-slate-400">{r.customer_name}</div>
                      </td>
                      <td className="px-4 py-3 font-mono font-bold text-emerald-600">+{fmtCents(r.amount_cents)}</td>
                      <td className="px-4 py-3 text-slate-500">{r.note || r.voucher_no || '—'}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {/* Multi-file Payment Scan Modal */}
      {showScanModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleScanPaymentSubmit} className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="font-bold text-slate-900 text-sm">上传付款申请单扫描件（支持多页图片/附件 · 后台 OCR 识别）</div>
              <button type="button" onClick={() => setShowScanModal(false)} className="text-slate-400 hover:text-slate-600">
                ✕
              </button>
            </div>
            <MultiFilePicker
              files={scanFiles}
              onChange={setScanFiles}
              compact
              hint="可同时上传多张付款申请表、审批单或收款信息截图，后台识别完成后将弹窗提示一键回填"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowScanModal(false)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={scanning || scanFiles.length === 0}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {scanning && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                提交后台识别与防线校验（{scanFiles.length} 个文件）
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
