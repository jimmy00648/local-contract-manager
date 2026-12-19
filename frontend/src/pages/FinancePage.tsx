import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Clock,
  CreditCard,
  Loader2,
  RotateCcw,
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
  type PaymentCandidateContract,
  type PaymentGuardrailResult,
  type PaymentScanResponse,
  type ReceiptRecord,
} from '../api/client'
import { MultiFilePicker } from '../components/MultiFilePicker'

const PAYMENT_DRAFT_KEY = 'qidun_draft_finance_payment_v1'
const RECEIPT_DRAFT_KEY = 'qidun_draft_finance_receipt_v1'

export interface FinanceFocusTarget {
  tab: 'payment' | 'receipt'
  contractId: number
  scheduleId?: number | null
}

interface FinancePageProps {
  selectedEntityId: string
  onNotify: (msg: string) => void
  onTaskSubmitted: (task: BackgroundTask) => void
  openedTask: BackgroundTask | null
  onConsumeOpenedTask: () => void
  focusTarget?: FinanceFocusTarget | null
  onConsumeFocusTarget?: () => void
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
  focusTarget,
  onConsumeFocusTarget,
}) => {
  const [tab, setTab] = useState<'payment' | 'receipt'>('payment')
  const [payableContracts, setPayableContracts] = useState<ArchivedContractSummary[]>([])
  const [receivableContracts, setReceivableContracts] = useState<ArchivedContractSummary[]>([])
  const [selectedContractDetail, setSelectedContractDetail] = useState<ArchivedContractDetail | null>(null)
  const [selectedRecContractDetail, setSelectedRecContractDetail] = useState<ArchivedContractDetail | null>(null)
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
  const [scanCandidates, setScanCandidates] = useState<PaymentCandidateContract[]>([])
  const [scanMatchConfidence, setScanMatchConfidence] = useState<'high' | 'medium' | 'low' | 'none' | null>(null)
  const [scanMatchMessage, setScanMatchMessage] = useState<string>('')
  const scanLoadedRef = useRef(false)
  const recFocusRef = useRef(false)

  // Receipt Form state
  const [recContractId, setRecContractId] = useState<string>('')
  const [recScheduleId, setRecScheduleId] = useState<string>('')
  const [recAmountYuan, setRecAmountYuan] = useState<string>('')
  const [recDate, setRecDate] = useState<string>(new Date().toISOString().slice(0, 10))
  const [recVoucher, setRecVoucher] = useState<string>('')
  const [recNote, setRecNote] = useState<string>('')

  // Draft hydration & banner states
  const [draftHydrated, setDraftHydrated] = useState(false)
  const [paymentDraftRestored, setPaymentDraftRestored] = useState(false)
  const [receiptDraftRestored, setReceiptDraftRestored] = useState(false)

  // 1) Mount-only draft restore (skipped if an explicit openedTask or focusTarget is arriving)
  useEffect(() => {
    if (!openedTask && !focusTarget) {
      let restoredPayment = false
      let restoredReceipt = false
      try {
        const rawPay = window.sessionStorage.getItem(PAYMENT_DRAFT_KEY)
        if (rawPay) {
          const d = JSON.parse(rawPay) as Record<string, string>
          const hasContent = Boolean(
            d.amountYuan || d.payeeName || d.bankAccount || d.purpose || d.applicant || d.overrideReason,
          )
          if (hasContent) {
            if (d.contractId) {
              scanLoadedRef.current = true
              setContractId(d.contractId)
            }
            if (d.scheduleId) setScheduleId(d.scheduleId)
            if (d.amountYuan) setAmountYuan(d.amountYuan)
            if (d.payeeName) setPayeeName(d.payeeName)
            if (d.bankName) setBankName(d.bankName)
            if (d.bankAccount) setBankAccount(d.bankAccount)
            if (d.applicant) setApplicant(d.applicant)
            if (d.applyDate) setApplyDate(d.applyDate)
            if (d.purpose) setPurpose(d.purpose)
            if (d.overrideReason) setOverrideReason(d.overrideReason)
            setPaymentDraftRestored(true)
            restoredPayment = true
          }
        }
      } catch {
        // ignore invalid draft json
      }
      try {
        const rawRec = window.sessionStorage.getItem(RECEIPT_DRAFT_KEY)
        if (rawRec) {
          const d = JSON.parse(rawRec) as Record<string, string>
          const hasContent = Boolean(d.recAmountYuan || d.recVoucher || d.recNote)
          if (hasContent) {
            if (d.recContractId) {
              recFocusRef.current = true
              setRecContractId(d.recContractId)
            }
            if (d.recScheduleId) setRecScheduleId(d.recScheduleId)
            if (d.recAmountYuan) setRecAmountYuan(d.recAmountYuan)
            if (d.recDate) setRecDate(d.recDate)
            if (d.recVoucher) setRecVoucher(d.recVoucher)
            if (d.recNote) setRecNote(d.recNote)
            setReceiptDraftRestored(true)
            restoredReceipt = true
          }
        }
      } catch {
        // ignore invalid draft json
      }
      if (restoredReceipt && !restoredPayment) {
        setTab('receipt')
      }
    }
    setDraftHydrated(true)
  }, [])

  // 2) Auto-save payment draft to sessionStorage
  useEffect(() => {
    if (!draftHydrated) return
    const hasContent = Boolean(
      amountYuan.trim() ||
        payeeName.trim() ||
        bankName.trim() ||
        bankAccount.trim() ||
        applicant.trim() ||
        purpose.trim() ||
        overrideReason.trim(),
    )
    try {
      if (hasContent) {
        window.sessionStorage.setItem(
          PAYMENT_DRAFT_KEY,
          JSON.stringify({
            contractId,
            scheduleId,
            amountYuan,
            payeeName,
            bankName,
            bankAccount,
            applicant,
            applyDate,
            purpose,
            overrideReason,
          }),
        )
      } else {
        window.sessionStorage.removeItem(PAYMENT_DRAFT_KEY)
      }
    } catch {
      // ignore storage quota errors
    }
  }, [
    draftHydrated,
    contractId,
    scheduleId,
    amountYuan,
    payeeName,
    bankName,
    bankAccount,
    applicant,
    applyDate,
    purpose,
    overrideReason,
  ])

  // 3) Auto-save receipt draft to sessionStorage
  useEffect(() => {
    if (!draftHydrated) return
    const hasContent = Boolean(recAmountYuan.trim() || recVoucher.trim() || recNote.trim())
    try {
      if (hasContent) {
        window.sessionStorage.setItem(
          RECEIPT_DRAFT_KEY,
          JSON.stringify({
            recContractId,
            recScheduleId,
            recAmountYuan,
            recDate,
            recVoucher,
            recNote,
          }),
        )
      } else {
        window.sessionStorage.removeItem(RECEIPT_DRAFT_KEY)
      }
    } catch {
      // ignore storage quota errors
    }
  }, [draftHydrated, recContractId, recScheduleId, recAmountYuan, recDate, recVoucher, recNote])

  const clearPaymentDraft = () => {
    setScheduleId('')
    setAmountYuan('')
    setPayeeName('')
    setBankName('')
    setBankAccount('')
    setApplicant('')
    setPurpose('')
    setOverrideReason('')
    setScanMeta({ path: '', sha: '' })
    setScanCandidates([])
    setScanMatchConfidence(null)
    setScanMatchMessage('')
    setGuardrail(null)
    setPaymentDraftRestored(false)
    try {
      window.sessionStorage.removeItem(PAYMENT_DRAFT_KEY)
    } catch {
      // ignore
    }
  }

  const clearReceiptDraft = () => {
    setRecScheduleId('')
    setRecAmountYuan('')
    setRecVoucher('')
    setRecNote('')
    setReceiptDraftRestored(false)
    try {
      window.sessionStorage.removeItem(RECEIPT_DRAFT_KEY)
    } catch {
      // ignore
    }
  }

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

      if (pays.length > 0 && !scanLoadedRef.current) {
        setContractId((prev) => prev || String(pays[0].id))
      }
      if (recs.length > 0 && !recFocusRef.current) {
        setRecContractId((prev) => prev || String(recs[0].id))
      }
    } catch (err: unknown) {
      onNotify(`加载资金数据失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  useEffect(() => {
    refreshAll()
  }, [selectedEntityId])

  // 当从工作台预警一键办理跳转过来时，精准定位合同与款项节点
  useEffect(() => {
    if (!focusTarget) return
    setTab(focusTarget.tab)
    if (focusTarget.tab === 'payment') {
      scanLoadedRef.current = true
      setPaymentDraftRestored(false)
      setScanCandidates([])
      setScanMatchConfidence(null)
      setScanMatchMessage('')
      setContractId(String(focusTarget.contractId))
      setScheduleId(focusTarget.scheduleId ? String(focusTarget.scheduleId) : '')
    } else {
      recFocusRef.current = true
      setReceiptDraftRestored(false)
      setRecContractId(String(focusTarget.contractId))
      setRecScheduleId(focusTarget.scheduleId ? String(focusTarget.scheduleId) : '')
    }
    onNotify(
      `已定位至合同 #${focusTarget.contractId}${focusTarget.scheduleId ? ' 及对应款项节点' : ''}，请核对后登记`,
    )
    onConsumeFocusTarget?.()
  }, [focusTarget])

  // 当用户从后台任务完成弹窗或任务列表点击「查看结果」时，全量重置整张表单，杜绝上笔识别结果残留
  useEffect(() => {
    if (!openedTask) return
    if (openedTask.task_type === 'payment_scan' && openedTask.result_data) {
      scanLoadedRef.current = true
      setPaymentDraftRestored(false)
      const res = openedTask.result_data as unknown as PaymentScanResponse
      setTab('payment')
      setSelectedContractDetail(null)
      setContractId(res.matched_contract_id ? String(res.matched_contract_id) : '')
      setScheduleId(res.matched_schedule_id ? String(res.matched_schedule_id) : '')
      setAmountYuan(res.amount_cents > 0 ? (res.amount_cents / 100).toFixed(2) : '')
      setPayeeName(res.payee_name_raw || '')
      setBankName(res.bank_name_raw || '')
      setBankAccount(res.bank_account_raw || '')
      setApplicant(res.applicant || '')
      setApplyDate(res.apply_date || new Date().toISOString().slice(0, 10))
      setPurpose(res.purpose || '')
      setScanMeta({ path: res.scan_file_path || '', sha: res.scan_file_sha256 || '' })
      setOverrideReason('')
      setGuardrail(res.guardrail || null)
      setScanCandidates(res.candidates || [])
      setScanMatchConfidence(res.match_confidence || null)
      setScanMatchMessage(res.match_status_message || '')
      if (!res.matched_contract_id) {
        onNotify(`⚠️ ${res.match_status_message || '未能高置信度自动匹配合同，请人工确认关联合同'}`)
      } else if (res.guardrail?.has_risk_alert) {
        onNotify(`🚨 已载入付款单识别结果：触发 ${res.guardrail.alerts.length} 项风控预警！`)
      } else {
        onNotify('✅ 已载入后台付款单 OCR 识别结果，请核对后提交')
      }
    }
    onConsumeOpenedTask()
  }, [openedTask])

  useEffect(() => {
    if (!contractId) {
      setSelectedContractDetail(null)
      return
    }
    let cancelled = false
    setSelectedContractDetail(null)
    api
      .getContractDetail(Number(contractId))
      .then((detail) => {
        if (cancelled) return
        setSelectedContractDetail(detail)
        setScheduleId((prev) => {
          if (!prev) return ''
          const valid = (detail.schedules || []).some((s) => s.id !== undefined && String(s.id) === prev)
          return valid ? prev : ''
        })
      })
      .catch(() => {
        if (!cancelled) setSelectedContractDetail(null)
      })
    return () => {
      cancelled = true
    }
  }, [contractId])

  useEffect(() => {
    if (!recContractId) {
      setSelectedRecContractDetail(null)
      return
    }
    let cancelled = false
    setSelectedRecContractDetail(null)
    api
      .getContractDetail(Number(recContractId))
      .then((detail) => {
        if (cancelled) return
        setSelectedRecContractDetail(detail)
        setRecScheduleId((prev) => {
          if (!prev) return ''
          const valid = (detail.schedules || []).some((s) => s.id !== undefined && String(s.id) === prev)
          return valid ? prev : ''
        })
      })
      .catch(() => {
        if (!cancelled) setSelectedRecContractDetail(null)
      })
    return () => {
      cancelled = true
    }
  }, [recContractId])

  const getValidatedScheduleId = (cid: number, sidStr: string): number | null => {
    if (!sidStr) return null
    const sid = Number(sidStr)
    if (!sid || Number.isNaN(sid)) return null
    if (selectedContractDetail && selectedContractDetail.id === cid) {
      const belongs = (selectedContractDetail.schedules || []).some((s) => s.id === sid)
      return belongs ? sid : null
    }
    return sid
  }

  // Real-time 4-layer guardrail evaluation whenever key payment inputs change
  useEffect(() => {
    const cid = Number(contractId)
    const cents = yuanStrToCents(amountYuan)
    if (!cid || cents <= 0) {
      setGuardrail(null)
      return
    }
    // 等待当前合同详情加载完毕后再带 schedule_id 校验，避免切换瞬间发送旧节点
    if (scheduleId && (!selectedContractDetail || selectedContractDetail.id !== cid)) {
      return
    }
    const validSid = getValidatedScheduleId(cid, scheduleId)
    let cancelled = false
    const timer = window.setTimeout(() => {
      api
        .checkPaymentGuardrails({
          contract_id: cid,
          schedule_id: validSid,
          amount_cents: cents,
          payee_name_raw: payeeName,
          bank_account_raw: bankAccount,
          apply_date: applyDate,
        })
        .then((res) => {
          if (!cancelled) setGuardrail(res)
        })
        .catch((err: unknown) => {
          if (!cancelled) {
            setGuardrail(null)
            onNotify(`风控校验失败：${err instanceof Error ? err.message : String(err)}`)
          }
        })
    }, 220)
    return () => {
      cancelled = true
      window.clearTimeout(timer)
    }
  }, [contractId, scheduleId, selectedContractDetail, amountYuan, payeeName, bankAccount, applyDate])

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
      const cid = Number(contractId)
      const validScheduleId = getValidatedScheduleId(cid, scheduleId)
      const created = await api.createPayment({
        contract_id: cid,
        schedule_id: validScheduleId,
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
      setScheduleId('')
      setAmountYuan('')
      setPayeeName('')
      setBankName('')
      setBankAccount('')
      setApplicant('')
      setPurpose('')
      setScanMeta({ path: '', sha: '' })
      setOverrideReason('')
      setGuardrail(null)
      setScanCandidates([])
      setScanMatchConfidence(null)
      setScanMatchMessage('')
      setPaymentDraftRestored(false)
      try {
        window.sessionStorage.removeItem(PAYMENT_DRAFT_KEY)
      } catch {
        // ignore
      }
      await refreshAll()
      if (cid) {
        api.getContractDetail(cid).then(setSelectedContractDetail).catch(() => {})
      }
      onNotify(
        created.has_risk_alert
          ? `⚠️ 已按特批理由留痕登记付款申请 ${created.apply_no}`
          : `✅ 付款申请 ${created.apply_no} 已登记待打款`,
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
    const cid = Number(recContractId)
    let validRecSid: number | null = null
    if (recScheduleId) {
      const sid = Number(recScheduleId)
      if (!Number.isNaN(sid) && sid > 0) {
        if (selectedRecContractDetail && selectedRecContractDetail.id === cid) {
          validRecSid = (selectedRecContractDetail.schedules || []).some((s) => s.id === sid) ? sid : null
        } else {
          validRecSid = sid
        }
      }
    }
    try {
      await api.createReceipt({
        contract_id: cid,
        schedule_id: validRecSid,
        amount_cents: cents,
        received_at: recDate,
        voucher_no: recVoucher,
        note: recNote,
      })
      setRecScheduleId('')
      setRecAmountYuan('')
      setRecVoucher('')
      setRecNote('')
      setReceiptDraftRestored(false)
      try {
        window.sessionStorage.removeItem(RECEIPT_DRAFT_KEY)
      } catch {
        // ignore
      }
      await refreshAll()
      api.getContractDetail(cid).then(setSelectedRecContractDetail).catch(() => {})
      onNotify(
        validRecSid
          ? '💰 收款登记成功，对应收款节点及客户台账应收余额已自动核减！'
          : '💰 收款登记成功（已记入合同总实收 / 未分配回款），客户台账应收余额已核减！',
      )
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

              {paymentDraftRestored && (
                <div className="flex items-center justify-between rounded-lg border border-indigo-200 bg-indigo-50 px-3 py-2 text-xs text-indigo-800">
                  <span>📝 已自动恢复上次未提交的付款草稿</span>
                  <button
                    type="button"
                    onClick={clearPaymentDraft}
                    className="inline-flex items-center gap-1 font-semibold text-indigo-700 hover:underline"
                  >
                    <RotateCcw className="h-3 w-3" /> 清空草稿
                  </button>
                </div>
              )}

              {(scanMatchMessage || scanCandidates.length > 0) && (
                <div
                  className={`rounded-lg border p-3 text-xs space-y-2 ${
                    !contractId || scanMatchConfidence === 'low' || scanMatchConfidence === 'none'
                      ? 'border-amber-300 bg-amber-50/80 text-amber-950'
                      : 'border-indigo-200 bg-indigo-50/60 text-indigo-950'
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-bold">
                      {!contractId || scanMatchConfidence === 'low' || scanMatchConfidence === 'none'
                        ? '⚠️ 智能匹配待人工确认'
                        : scanMatchConfidence === 'high'
                        ? '🎯 智能匹配 · 高置信度'
                        : '🔍 智能匹配 · 建议人工核对'}
                    </span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${
                        scanMatchConfidence === 'high'
                          ? 'bg-emerald-100 text-emerald-700'
                          : scanMatchConfidence === 'medium'
                          ? 'bg-indigo-100 text-indigo-700'
                          : 'bg-amber-200 text-amber-900'
                      }`}
                    >
                      {scanMatchConfidence === 'high'
                        ? '高置信度'
                        : scanMatchConfidence === 'medium'
                        ? '中置信度'
                        : scanMatchConfidence === 'low'
                        ? '低置信度 · 未自动绑定'
                        : '无强匹配 · 未自动绑定'}
                    </span>
                  </div>
                  {scanMatchMessage && <div className="text-[11.5px]">{scanMatchMessage}</div>}
                  {scanCandidates.length > 0 && (
                    <div className="space-y-1.5 pt-1">
                      {scanCandidates.slice(0, 4).map((cand) => {
                        const isSelected = contractId === String(cand.contract_id)
                        return (
                          <div
                            key={cand.contract_id}
                            className={`flex flex-wrap items-center justify-between gap-2 rounded-md border px-2.5 py-2 ${
                              isSelected ? 'border-indigo-400 bg-white' : 'border-slate-200 bg-white/90'
                            }`}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="flex flex-wrap items-center gap-1.5">
                                <span className="font-bold text-slate-900 truncate">
                                  {cand.contract_no || `#${cand.contract_id}`} · {cand.title}
                                </span>
                                <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[10.5px] text-slate-600">
                                  匹配分 {Math.round(cand.score * 100)}%
                                </span>
                              </div>
                              <div className="mt-1 flex flex-wrap gap-1">
                                {(cand.match_reasons && cand.match_reasons.length > 0
                                  ? cand.match_reasons
                                  : ['无强匹配依据（需人工核对）']
                                ).map((reason, rIdx) => (
                                  <span
                                    key={rIdx}
                                    className="rounded bg-slate-100 px-1.5 py-0.5 text-[10.5px] text-slate-600"
                                  >
                                    {reason}
                                  </span>
                                ))}
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() => {
                                setContractId(String(cand.contract_id))
                                setScheduleId('')
                              }}
                              className={`shrink-0 rounded-md px-2.5 py-1 text-[11px] font-semibold ${
                                isSelected
                                  ? 'bg-emerald-100 text-emerald-700'
                                  : 'bg-indigo-600 text-white hover:bg-indigo-700'
                              }`}
                            >
                              {isSelected ? '已绑定' : '确认绑定'}
                            </button>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
              )}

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
                        {s.milestone_name}（计划 {fmtCents(s.planned_amount_cents)}
                        {typeof s.remaining_amount_cents === 'number'
                          ? ` · 余 ${fmtCents(s.remaining_amount_cents)}`
                          : ''}
                        ）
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
                    guardrail?.has_risk_alert
                      ? 'bg-rose-600 hover:bg-rose-700'
                      : (guardrail?.pending_check_count ?? 0) > 0
                      ? 'bg-indigo-600 hover:bg-indigo-700'
                      : 'bg-emerald-600 hover:bg-emerald-700'
                  }`}
                >
                  {submitting && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {guardrail?.has_risk_alert
                    ? '⚠️ 填因特批并保存付款申请'
                    : (guardrail?.pending_check_count ?? 0) > 0
                    ? `保存付款申请（${guardrail?.pending_check_count} 项防线待补充）`
                    : '✅ 通过防线校验，登记待打款'}
                </button>
              </div>
            </form>

            {/* Right: Real-Time 4-Layer Guardrail Panel */}
            <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col">
              <div className="mb-3 flex items-center justify-between border-b border-slate-100 pb-3">
                <h3 className="flex items-center gap-1.5 text-sm font-bold text-slate-900">
                  {guardrail?.has_risk_alert ? (
                    <ShieldAlert className="h-4 w-4 text-rose-600" />
                  ) : (guardrail?.pending_check_count ?? 0) > 0 ? (
                    <Clock className="h-4 w-4 text-amber-600" />
                  ) : (
                    <ShieldCheck className="h-4 w-4 text-emerald-600" />
                  )}
                  实时四重财务风控防线校验
                </h3>
                {guardrail && (() => {
                  const passedCnt = guardrail.passed_check_count ?? 0
                  const pendingCnt = guardrail.pending_check_count ?? 0
                  const totalCnt = guardrail.total_check_count ?? 4
                  if (guardrail.has_risk_alert) {
                    return (
                      <span className="rounded-full bg-rose-100 px-2.5 py-0.5 text-xs font-bold text-rose-700">
                        触发 {guardrail.alerts.length} 项预警
                      </span>
                    )
                  }
                  if (pendingCnt > 0) {
                    return (
                      <span className="rounded-full bg-amber-100 px-2.5 py-0.5 text-xs font-bold text-amber-800">
                        已通过 {passedCnt}/{totalCnt} 项 · {pendingCnt} 项待补充
                      </span>
                    )
                  }
                  return (
                    <span className="rounded-full bg-emerald-100 px-2.5 py-0.5 text-xs font-bold text-emerald-700">
                      四重防线全通过（{passedCnt}/{totalCnt}）
                    </span>
                  )
                })()}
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

                  {/* Per-check 4-layer breakdown */}
                  {guardrail.checks && guardrail.checks.length > 0 && (
                    <div className="space-y-1.5">
                      {guardrail.checks.map((chk) => {
                        const badgeCls =
                          chk.status === 'passed'
                            ? 'bg-emerald-100 text-emerald-700'
                            : chk.status === 'pending_input'
                            ? 'bg-amber-100 text-amber-800'
                            : chk.status === 'alert'
                            ? 'bg-rose-100 text-rose-700'
                            : 'bg-slate-100 text-slate-600'
                        const badgeText =
                          chk.status === 'passed'
                            ? '已通过'
                            : chk.status === 'pending_input'
                            ? '待补充'
                            : chk.status === 'alert'
                            ? '异常预警'
                            : '免检'
                        return (
                          <div
                            key={chk.key}
                            className="flex items-start justify-between gap-2 rounded-lg border border-slate-200/80 bg-white px-3 py-2 text-xs"
                          >
                            <div className="min-w-0">
                              <div className="font-semibold text-slate-800">{chk.label}</div>
                              <div className="mt-0.5 text-[11px] text-slate-500">{chk.summary}</div>
                            </div>
                            <span className={`shrink-0 rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${badgeCls}`}>
                              {badgeText}
                            </span>
                          </div>
                        )
                      })}
                    </div>
                  )}

                  {guardrail.alerts.length > 0 ? (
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
                  ) : (guardrail.pending_check_count ?? 0) > 0 ? (
                    <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-900">
                      <Clock className="h-4 w-4 shrink-0 mt-0.5 text-amber-600" />
                      <span>
                        当前仅完成 {guardrail.passed_check_count ?? 0}/{guardrail.total_check_count ?? 4} 项校验，尚有{' '}
                        {guardrail.pending_check_count} 项待补充输入（如收款银行账号或付款节点），补充后将自动完成全部四重防线核验。
                      </span>
                    </div>
                  ) : (
                    <div className="flex items-start gap-2 rounded-lg border border-emerald-200 bg-emerald-50 p-3 text-xs text-emerald-800">
                      <CheckCircle2 className="h-4 w-4 shrink-0 mt-0.5" />
                      <span>四重风控防线校验全部通过，未发现超额、账号篡改或重复请款风险。</span>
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
            <h3 className="border-b border-slate-100 pb-3 text-sm font-bold text-slate-900">💰 登记客户回款（分期收款 & 节点核销）</h3>

            {receiptDraftRestored && (
              <div className="flex items-center justify-between rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-xs text-emerald-800">
                <span>📝 已自动恢复上次未提交的收款草稿</span>
                <button
                  type="button"
                  onClick={clearReceiptDraft}
                  className="inline-flex items-center gap-1 font-semibold text-emerald-700 hover:underline"
                >
                  <RotateCcw className="h-3 w-3" /> 清空草稿
                </button>
              </div>
            )}

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">选择收款合同 *</label>
              <select
                required
                value={recContractId}
                onChange={(e) => {
                  setRecContractId(e.target.value)
                  setRecScheduleId('')
                }}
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

            <div>
              <div className="mb-1 flex items-center justify-between">
                <label className="block text-xs font-semibold text-slate-600">对应收款节点（支持分期部分核销）</label>
                {(() => {
                  const selSched = (selectedRecContractDetail?.schedules || []).find(
                    (s) => s.id !== undefined && String(s.id) === recScheduleId,
                  )
                  const rem =
                    selSched && typeof selSched.remaining_amount_cents === 'number'
                      ? selSched.remaining_amount_cents
                      : selSched
                      ? Math.max(0, selSched.planned_amount_cents - (selSched.executed_amount_cents ?? 0))
                      : 0
                  if (!selSched || rem <= 0) return null
                  return (
                    <button
                      type="button"
                      onClick={() => setRecAmountYuan((rem / 100).toFixed(2))}
                      className="text-[11px] font-semibold text-emerald-700 hover:underline"
                    >
                      填入本节点剩余 {fmtCents(rem)}
                    </button>
                  )
                })()}
              </div>
              <select
                value={recScheduleId}
                onChange={(e) => setRecScheduleId(e.target.value)}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              >
                <option value="">不指定具体节点（记为未分配回款）</option>
                {(selectedRecContractDetail?.schedules || []).map((s, i) => {
                  const exec = s.executed_amount_cents ?? 0
                  const rem =
                    typeof s.remaining_amount_cents === 'number'
                      ? s.remaining_amount_cents
                      : Math.max(0, s.planned_amount_cents - exec)
                  const stText = s.status === 'paid' ? '已结清' : s.status === 'partial' ? '部分到账' : '待收款'
                  return (
                    <option key={s.id ?? i} value={s.id ? String(s.id) : ''}>
                      {s.milestone_name}（计划 {fmtCents(s.planned_amount_cents)} · 已收 {fmtCents(exec)} · 剩余 {fmtCents(rem)} · {stText}）
                    </option>
                  )
                })}
              </select>
            </div>

            {(selectedRecContractDetail?.unallocated_receipt_cents ?? 0) > 0 && (
              <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11.5px] text-amber-900">
                ℹ️ 该合同尚有未指定节点的历史回款{' '}
                <b className="font-mono">{fmtCents(selectedRecContractDetail!.unallocated_receipt_cents!)}</b>
                ，已计入合同总实收，但不自动冲抵具体分期节点。
              </div>
            )}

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
                  <th className="px-4 py-2.5">收款合同 / 核销节点</th>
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
                        <div className="mt-0.5 flex flex-wrap items-center gap-1.5 text-[11px] text-slate-400">
                          <span>{r.customer_name}</span>
                          {r.schedule_name ? (
                            <span className="rounded bg-emerald-50 px-1.5 py-0.5 font-medium text-emerald-700">
                              核销：{r.schedule_name}
                            </span>
                          ) : (
                            <span className="rounded bg-amber-50 px-1.5 py-0.5 font-medium text-amber-700">
                              未分配回款
                            </span>
                          )}
                        </div>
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
