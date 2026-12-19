import React, { useEffect, useState } from 'react'
import {
  AlertOctagon,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  Download,
  FileCheck,
  FileText,
  GitCompare,
  Loader2,
  Plus,
  ShieldAlert,
  ShieldCheck,
  Trash2,
  Upload,
  Zap,
} from 'lucide-react'
import {
  api,
  type ArchivedContractSummary,
  type ArchiveExtractFormResponse,
  type ArchiveInspectResponse,
  type ArchivePartyInput,
  type ArchiveScheduleInput,
  type BackgroundTask,
  type OurEntity,
  type ReviewQueueItem,
} from '../api/client'
import { MultiFilePicker } from '../components/MultiFilePicker'

interface ArchivePageProps {
  entities: OurEntity[]
  selectedEntityId: string
  onNotify: (msg: string) => void
  onTaskSubmitted: (task: BackgroundTask) => void
  openedTask: BackgroundTask | null
  onConsumeOpenedTask: () => void
  onOpenReviewContract?: (contractId: number) => void
  focusMatchContractId?: number | null
  onConsumeFocusMatchContract?: () => void
}

const ARCHIVE_SESSION_KEY = 'contract_mgr_active_staging_id'
const ARCHIVE_STEP3_DRAFT_KEY = 'qidun_draft_archive_step3_v1'

function formatCents(cents: number): string {
  return '¥' + (cents / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

function yuanStrToCents(val: string): number {
  const cleaned = val.replace(/,/g, '').trim()
  if (!cleaned || isNaN(Number(cleaned))) return 0
  const neg = cleaned.startsWith('-')
  const absStr = neg ? cleaned.slice(1) : cleaned
  const [intPart, decPart = ''] = absStr.split('.')
  const cents = Number(intPart || '0') * 100 + Number((decPart + '00').slice(0, 2))
  return neg ? -cents : cents
}

function centsToYuanStr(cents: number): string {
  return (cents / 100).toFixed(2)
}

export const ArchivePage: React.FC<ArchivePageProps> = ({
  entities,
  selectedEntityId,
  onNotify,
  onTaskSubmitted,
  openedTask,
  onConsumeOpenedTask,
  onOpenReviewContract,
  focusMatchContractId,
  onConsumeFocusMatchContract,
}) => {
  const [approvedList, setApprovedList] = useState<ReviewQueueItem[]>([])
  const [unapprovedReviews, setUnapprovedReviews] = useState<ReviewQueueItem[]>([])
  const [archivedList, setArchivedList] = useState<ArchivedContractSummary[]>([])
  const [manualMatchId, setManualMatchId] = useState<string>('')
  const [stampedFiles, setStampedFiles] = useState<File[]>([])
  const [inspecting, setInspecting] = useState(false)
  const [extracting, setExtracting] = useState(false)
  const [committing, setCommitting] = useState(false)

  const [inspectRes, setInspectRes] = useState<ArchiveInspectResponse | null>(null)
  const [showUploader, setShowUploader] = useState(true)
  const [showNoise, setShowNoise] = useState(false)
  const [showOcrPreview, setShowOcrPreview] = useState(false)
  const [showForceBox, setShowForceBox] = useState(false)
  const [overrideReason, setOverrideReason] = useState('')
  const [loadedBanner, setLoadedBanner] = useState('')

  const [form, setForm] = useState<ArchiveExtractFormResponse | null>(null)
  const [amountYuanInput, setAmountYuanInput] = useState('0.00')
  const [supplementDirection, setSupplementDirection] = useState<'increase' | 'decrease' | ''>('increase')
  const [draftHydrated, setDraftHydrated] = useState(false)
  const [step3DraftRestored, setStep3DraftRestored] = useState(false)

  const applyExtractedForm = (extracted: ArchiveExtractFormResponse) => {
    setForm(extracted)
    setStep3DraftRestored(false)
    setShowUploader(false)
    setShowForceBox(false)
    try {
      window.sessionStorage.setItem(ARCHIVE_SESSION_KEY, extracted.staging_id)
    } catch {
      // ignore storage quota errors
    }
    if (extracted.contract_category === 'supplement') {
      const absCents = Math.abs(extracted.original_amount_cents)
      setAmountYuanInput(centsToYuanStr(absCents))
      if (extracted.amount_direction_conflict || extracted.amount_change_direction === 'conflict') {
        setSupplementDirection('')
      } else if (extracted.original_amount_cents < 0 || extracted.amount_change_direction === 'decrease') {
        setSupplementDirection('decrease')
      } else {
        setSupplementDirection('increase')
      }
    } else {
      setAmountYuanInput(centsToYuanStr(extracted.original_amount_cents))
      setSupplementDirection('increase')
    }
  }

  const refreshLists = async () => {
    try {
      const [allReviews, ar] = await Promise.all([
        api.listReviews({ status: 'ALL', our_entity_id: selectedEntityId }),
        api.listArchivedContracts({ our_entity_id: selectedEntityId }),
      ])
      setApprovedList(allReviews.filter((r) => r.status === 'approved_pre_seal'))
      setUnapprovedReviews(allReviews.filter((r) => r.status === 'reviewing' || r.status === 'pending_revision'))
      setArchivedList(ar)
    } catch (err: unknown) {
      onNotify(`加载归档数据失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  useEffect(() => {
    refreshLists()
  }, [selectedEntityId])

  const applyInspectResult = (res: ArchiveInspectResponse, bannerText?: string) => {
    setInspectRes(res)
    setForm(null)
    setStep3DraftRestored(false)
    setShowUploader(false)
    setShowForceBox(false)
    setOverrideReason('')
    setShowOcrPreview(!res.diff_report && Boolean(res.ocr_text_preview))
    if (bannerText) setLoadedBanner(bannerText)
    try {
      window.sessionStorage.setItem(ARCHIVE_SESSION_KEY, res.staging_id)
      window.sessionStorage.removeItem(ARCHIVE_STEP3_DRAFT_KEY)
    } catch {
      // ignore storage quota errors
    }
  }

  // 从工作台「去归档」直达时预选对应待盖章合同并展开上传区
  useEffect(() => {
    if (!focusMatchContractId) return
    setManualMatchId(String(focusMatchContractId))
    setShowUploader(true)
    onNotify(`已预选待盖章合同 #${focusMatchContractId}，请上传盖章扫描件进行防篡改比对与归档`)
    onConsumeFocusMatchContract?.()
  }, [focusMatchContractId])

  // 页面重新切回时，优先恢复未提交的 Step 3 草稿（校验暂存仍存在），否则恢复 Step 2 识别结果
  useEffect(() => {
    if (openedTask || focusMatchContractId || inspectRes || form) {
      setDraftHydrated(true)
      return
    }
    let rawStep3 = ''
    let savedId = ''
    try {
      rawStep3 = window.sessionStorage.getItem(ARCHIVE_STEP3_DRAFT_KEY) || ''
      savedId = window.sessionStorage.getItem(ARCHIVE_SESSION_KEY) || ''
    } catch {
      setDraftHydrated(true)
      return
    }

    if (rawStep3) {
      try {
        const draft = JSON.parse(rawStep3) as {
          form?: ArchiveExtractFormResponse
          amountYuanInput?: string
          supplementDirection?: 'increase' | 'decrease' | ''
        }
        if (draft.form?.staging_id) {
          const sid = draft.form.staging_id
          api
            .getArchiveStaging(sid, true)
            .then((live) => {
              setInspectRes(live)
              setForm(draft.form!)
              setAmountYuanInput(draft.amountYuanInput ?? centsToYuanStr(draft.form!.original_amount_cents))
              setSupplementDirection(draft.supplementDirection ?? 'increase')
              setShowUploader(false)
              setShowForceBox(false)
              setStep3DraftRestored(true)
              setLoadedBanner(`📝 已自动恢复上次未提交的归档表单草稿：《${draft.form!.title}》`)
              setDraftHydrated(true)
            })
            .catch(() => {
              try {
                window.sessionStorage.removeItem(ARCHIVE_STEP3_DRAFT_KEY)
                window.sessionStorage.removeItem(ARCHIVE_SESSION_KEY)
              } catch {
                // ignore
              }
              setDraftHydrated(true)
            })
          return
        }
      } catch {
        try {
          window.sessionStorage.removeItem(ARCHIVE_STEP3_DRAFT_KEY)
        } catch {
          // ignore
        }
      }
    }

    if (!savedId) {
      setDraftHydrated(true)
      return
    }
    api
      .getArchiveStaging(savedId, true)
      .then((live) => {
        applyInspectResult(live)
        setDraftHydrated(true)
      })
      .catch(() => {
        try {
          window.sessionStorage.removeItem(ARCHIVE_SESSION_KEY)
        } catch {
          // ignore
        }
        setDraftHydrated(true)
      })
  }, [])

  // 自动暂存 Step 3 编辑中的表单草稿，切走页面再切回不丢数据
  useEffect(() => {
    if (!draftHydrated) return
    if (!form) return
    try {
      window.sessionStorage.setItem(
        ARCHIVE_STEP3_DRAFT_KEY,
        JSON.stringify({
          form,
          amountYuanInput,
          supplementDirection,
        }),
      )
    } catch {
      // ignore storage quota errors
    }
  }, [draftHydrated, form, amountYuanInput, supplementDirection])

  // 静默轮询后台预抽取进度：看差异的十几秒内预抽完成即自动切换为「秒开就绪」
  useEffect(() => {
    if (!inspectRes || form || inspectRes.prefetch_status !== 'running') return
    const sid = inspectRes.staging_id
    const timer = window.setInterval(() => {
      api
        .getArchiveStaging(sid)
        .then((live) => {
          setInspectRes((prev) =>
            prev && prev.staging_id === sid ? { ...prev, prefetch_status: live.prefetch_status } : prev,
          )
        })
        .catch(() => {})
    }, 2500)
    return () => window.clearInterval(timer)
  }, [inspectRes?.staging_id, inspectRes?.prefetch_status, form])

  // 从后台任务完成弹窗或任务列表点击「查看结果」时还原比对结果或要素抽取表单（并实时刷新暂存详情）
  useEffect(() => {
    if (!openedTask) return
    const taskSnapshot = openedTask
    onConsumeOpenedTask()

    if (taskSnapshot.task_type === 'archive_inspect') {
      const sid = String(taskSnapshot.result_data?.staging_id || taskSnapshot.result_ref_id || '')
      const fallbackRes = taskSnapshot.result_data?.staging_id
        ? (taskSnapshot.result_data as unknown as ArchiveInspectResponse)
        : null
      if (fallbackRes) {
        applyInspectResult(
          fallbackRes,
          `已载入后台识别结果：${fallbackRes.filename}（${fallbackRes.page_count} 页）`,
        )
        onNotify(`✅ 已载入《${fallbackRes.filename}》后台识别与比对结果`)
      }
      if (sid) {
        api
          .getArchiveStaging(sid, true)
          .then((live) => {
            applyInspectResult(
              live,
              `已载入后台识别结果：${live.filename}（${live.page_count} 页 · 已识别 ${live.ocr_char_count ?? 0} 字）`,
            )
            if (!fallbackRes) {
              onNotify(`✅ 已载入《${live.filename}》后台识别与比对结果`)
            }
          })
          .catch(() => {
            if (!fallbackRes) {
              onNotify('⚠️ 该历史识别会话已过期或已归档，请重新上传盖章扫描件')
            }
          })
      }
    } else if (taskSnapshot.task_type === 'archive_extract' && taskSnapshot.result_data?.staging_id) {
      const extracted = taskSnapshot.result_data as unknown as ArchiveExtractFormResponse
      applyExtractedForm(extracted)
      setLoadedBanner(`已载入后台 AI 要素抽取结果：《${extracted.title}》，请核对下方表单后正式入账`)
      onNotify(`✅ 已载入《${extracted.title}》AI 结构化要素表单，请核对后正式归档`)
    }
  }, [openedTask])

  const clearActiveStaging = () => {
    setInspectRes(null)
    setForm(null)
    setStep3DraftRestored(false)
    setShowUploader(true)
    setLoadedBanner('')
    try {
      window.sessionStorage.removeItem(ARCHIVE_SESSION_KEY)
      window.sessionStorage.removeItem(ARCHIVE_STEP3_DRAFT_KEY)
    } catch {
      // ignore
    }
  }

  const handleUploadStamped = async () => {
    if (stampedFiles.length === 0) return
    setInspecting(true)
    try {
      const task = await api.inspectArchiveFilesAsync(stampedFiles, manualMatchId ? Number(manualMatchId) : null)
      setStampedFiles([])
      onTaskSubmitted(task)
    } catch (err: unknown) {
      onNotify(`提交后台比对失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setInspecting(false)
    }
  }

  const handleRematch = async (val: string) => {
    if (!inspectRes) return
    setInspecting(true)
    setForm(null)
    setShowForceBox(false)
    try {
      const res = await api.rematchArchiveStaging(inspectRes.staging_id, val ? Number(val) : null)
      applyInspectResult(
        res,
        val
          ? `已完成防篡改比对：对比目标 #${res.matched_contract_id}《${res.matched_contract_title}》`
          : '已切换为「无前置审批直归档」模式',
      )
      onNotify(val ? `✅ 已与《${res.matched_contract_title}》完成防篡改比对` : '已切换为“无前置审批直归档”模式')
    } catch (err: unknown) {
      onNotify(`切换比对失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setInspecting(false)
    }
  }

  const handleCancelStaging = async () => {
    if (!inspectRes) return
    try {
      const r = await api.cancelArchiveStaging(inspectRes.staging_id, '检测到实质差异，用户撤销归档')
      clearActiveStaging()
      onNotify(r.tamper_blocked ? '🛡️ 已撤销高危盖章件归档并记入防篡改拦截日志' : '已取消本次归档')
    } catch (err: unknown) {
      onNotify(`撤销失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleProceedExtract = async (isForce = false, skipAi = false) => {
    if (!inspectRes) return
    if (isForce && !overrideReason.trim()) {
      onNotify('⚠️ 强制保存必须填写特批或核实说明！')
      return
    }
    setExtracting(true)
    try {
      // 命中后台静默预抽取缓存 或 用户选择「免等 AI 快速预填」-> 0 秒直接打开 Step 3 表单！
      if (skipAi || inspectRes.prefetch_status === 'ready') {
        const extracted = await api.extractArchiveStagingSync(
          inspectRes.staging_id,
          isForce,
          overrideReason,
          skipAi,
        )
        applyExtractedForm(extracted)
        setLoadedBanner(
          skipAi
            ? `⚡ 已用本地规则秒开《${extracted.title}》核对表单（跳过大模型等待），请核对后入账`
            : `⚡ 已命中后台预抽取缓存，秒开《${extracted.title}》AI 预填表单，请核对后入账`,
        )
        onNotify(
          skipAi
            ? `⚡ 已使用本地规则秒开《${extracted.title}》核对表单`
            : `⚡ 已秒开后台预抽取的《${extracted.title}》核对表单`,
        )
      } else {
        const task = await api.extractArchiveStagingAsync(
          inspectRes.staging_id,
          isForce,
          overrideReason,
          false,
        )
        setShowForceBox(false)
        onTaskSubmitted(task)
      }
    } catch (err: unknown) {
      onNotify(`获取归档核对表单失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setExtracting(false)
    }
  }

  const computeSignedOriginalAmountCents = (): number => {
    if (!form || form.pricing_mode === 'framework_open') return 0
    const rawCents = yuanStrToCents(amountYuanInput)
    if (form.contract_category === 'supplement') {
      const absCents = Math.abs(rawCents)
      if (absCents === 0) return 0
      return supplementDirection === 'decrease' ? -absCents : absCents
    }
    return rawCents
  }

  const handleCommit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!form) return
    if (
      form.contract_category === 'supplement' &&
      form.pricing_mode !== 'framework_open' &&
      Math.abs(yuanStrToCents(amountYuanInput)) > 0 &&
      !supplementDirection
    ) {
      onNotify('⚠️ 补充协议金额存在增减方向冲突或未明确方向，请先选择「调增 (+)」或「调减 (-)」后再入账！')
      return
    }
    setCommitting(true)
    try {
      const payload = {
        contract_no: form.contract_no,
        title: form.title,
        our_entity_id: form.our_entity_id,
        contract_category: form.contract_category,
        parent_contract_id: form.contract_category === 'supplement' ? form.parent_contract_id : null,
        direction: form.direction,
        is_multiparty: form.is_multiparty || form.parties.length >= 3,
        pricing_mode: form.pricing_mode,
        currency: form.currency,
        tax_rate_percent: form.tax_rate_percent,
        original_amount_cents: computeSignedOriginalAmountCents(),
        subject_matter: form.subject_matter,
        sign_date: form.sign_date || null,
        effective_date: form.effective_date || null,
        expiry_date: form.expiry_date || null,
        warranty_end_date: form.warranty_end_date || null,
        parties: form.parties,
        schedules: form.schedules,
      }
      const saved = await api.commitArchiveStaging(form.staging_id, payload)
      clearActiveStaging()
      await refreshLists()
      onNotify(`🎉 《${saved.title}》已正式归档写入合同台账与客商库！`)
    } catch (err: unknown) {
      onNotify(`正式入账失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setCommitting(false)
    }
  }

  const updateParty = (idx: number, patch: Partial<ArchivePartyInput>) => {
    if (!form) return
    const next = form.parties.map((p, i) => (i === idx ? { ...p, ...patch } : p))
    setForm({ ...form, parties: next, is_multiparty: next.length >= 3 })
  }

  const updateSchedule = (idx: number, patch: Partial<ArchiveScheduleInput>) => {
    if (!form) return
    setForm({ ...form, schedules: form.schedules.map((s, i) => (i === idx ? { ...s, ...patch } : s)) })
  }

  const unapprovedCandidates = inspectRes?.unapproved_candidates || []

  return (
    <div className="space-y-5">
      {/* Loaded Task Confirmation Banner */}
      {loadedBanner && (inspectRes || form) && (
        <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-emerald-300 bg-emerald-50 px-4 py-3 text-xs text-emerald-900 shadow-sm">
          <div className="flex items-center gap-2 font-semibold">
            <CheckCircle2 className="h-4 w-4 shrink-0 text-emerald-600" />
            <span>{loadedBanner}</span>
          </div>
          <button
            type="button"
            onClick={() => setShowUploader(!showUploader)}
            className="rounded-lg border border-emerald-300 bg-white px-2.5 py-1 text-[11.5px] font-semibold text-emerald-800 hover:bg-emerald-100"
          >
            {showUploader ? '收起上传区' : '上传其他盖章件'}
          </button>
        </div>
      )}

      {/* Step 1: Upload Stamped Contract (Auto-collapsed when Step 2/3 result is active) */}
      {(inspectRes || form) && !showUploader ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white px-5 py-3 shadow-sm">
          <div className="flex items-center gap-2 text-xs text-slate-600">
            <span className="rounded bg-indigo-50 px-2 py-0.5 font-bold text-indigo-700">Step 1 已完成</span>
            <span>
              当前正在核对：
              <b className="text-slate-900">{inspectRes?.filename || form?.title || '后台识别结果'}</b>
            </span>
          </div>
          <button
            type="button"
            onClick={() => setShowUploader(true)}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
          >
            <Upload className="h-3.5 w-3.5" /> 重新上传其他盖章件
          </button>
        </div>
      ) : (
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-3.5">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-bold text-slate-900">
                Step 1 · 上传盖章后合同扫描件（支持一次选多张图片/PDF · 后台去红章 OCR + 防篡改比对）
              </h3>
              <p className="text-xs text-slate-500">
                多张扫描图片将按顺序自动合成为单份多页 PDF 归档原件；提交后在后台执行，你可以先去处理其他台账或审批。
              </p>
            </div>
            <div className="flex items-center gap-2">
              <select
                value={manualMatchId}
                onChange={(e) => setManualMatchId(e.target.value)}
                className="rounded-lg border border-slate-300 px-2.5 py-2 text-xs text-slate-700"
              >
                <option value="">自动检索匹配盖章前终稿（已通过 {approvedList.length} 份）</option>
                {approvedList.length > 0 && (
                  <optgroup label="已通过盖章前审批（待盖章终稿）">
                    {approvedList.map((a) => (
                      <option key={a.contract_id} value={String(a.contract_id)}>
                        指定比对：#{a.contract_id} {a.title}
                      </option>
                    ))}
                  </optgroup>
                )}
                {unapprovedReviews.length > 0 && (
                  <optgroup label="审阅中 / 待修改（尚未点审批通过）">
                    {unapprovedReviews.map((u) => (
                      <option key={u.contract_id} value={String(u.contract_id)}>
                        比对待审稿：#{u.contract_id} {u.title}（{u.status === 'pending_revision' ? '待修改' : '审阅中'}）
                      </option>
                    ))}
                  </optgroup>
                )}
              </select>
              {(inspectRes || form) && (
                <button
                  type="button"
                  onClick={() => setShowUploader(false)}
                  className="rounded-lg border border-slate-200 px-2.5 py-2 text-xs text-slate-500 hover:bg-slate-50"
                >
                  收起
                </button>
              )}
            </div>
          </div>

          <MultiFilePicker
            files={stampedFiles}
            onChange={setStampedFiles}
            compact
            hint="可一次多选或拖入盖章合同的每一页拍照图片（JPG/PNG）或扫描 PDF，支持调整页序"
          />

          <div className="flex justify-end">
            <button
              type="button"
              disabled={inspecting || stampedFiles.length === 0}
              onClick={handleUploadStamped}
              className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-45"
            >
              {inspecting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
              {inspecting ? '正在提交后台...' : `提交后台 OCR 与防篡改比对（${stampedFiles.length} 个文件）`}
            </button>
          </div>
        </div>
      )}

      {/* Step 2: Dual-Stage Smart Diff Result */}
      {inspectRes && (
        <div
          className={`rounded-xl border-2 bg-white p-5 shadow-sm space-y-4 ${
            inspectRes.diff_report?.has_substantive_diff
              ? 'border-rose-300'
              : inspectRes.matched_contract_id
              ? 'border-emerald-300'
              : 'border-indigo-300'
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-100 pb-3">
            <div className="flex items-center gap-2">
              {inspectRes.diff_report?.has_substantive_diff ? (
                <AlertOctagon className="h-5 w-5 text-rose-600" />
              ) : (
                <FileCheck className="h-5 w-5 text-emerald-600" />
              )}
              <div>
                <div className="text-sm font-bold text-slate-900">
                  Step 2 · 盖章件识别与比对结果：{inspectRes.filename}
                </div>
                <div className="text-xs text-slate-500">
                  解析引擎：{inspectRes.parser_engine} · 共 {inspectRes.page_count} 页
                  {typeof inspectRes.ocr_char_count === 'number' && inspectRes.ocr_char_count > 0
                    ? ` · 已识别 ${inspectRes.ocr_char_count.toLocaleString()} 字`
                    : ''}
                </div>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              {inspectRes.seal_detected === true && (
                <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-1 text-xs font-semibold text-emerald-700">
                  <ShieldCheck className="h-3.5 w-3.5" /> 检测到红章 ✓
                </span>
              )}
              {inspectRes.seal_detected === false && (
                <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2.5 py-1 text-xs font-semibold text-amber-700">
                  <ShieldAlert className="h-3.5 w-3.5" /> 未检测到红章（请确认是否已盖章）
                </span>
              )}

              <select
                disabled={inspecting}
                value={inspectRes.matched_contract_id ? String(inspectRes.matched_contract_id) : ''}
                onChange={(e) => handleRematch(e.target.value)}
                className="rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
              >
                <option value="">无前置审批（按直接归档处理）</option>
                {inspectRes.matched_candidates.length > 0 && (
                  <optgroup label="自动召回的盖章前终稿">
                    {inspectRes.matched_candidates.map((c) => (
                      <option key={`mc-${c.contract_id}`} value={String(c.contract_id)}>
                        对比：#{c.contract_id} {c.title}（匹配度 {Math.round(c.score * 100)}%）
                      </option>
                    ))}
                  </optgroup>
                )}
                {approvedList.filter((a) => !inspectRes.matched_candidates.some((c) => c.contract_id === a.contract_id))
                  .length > 0 && (
                  <optgroup label="其他已通过审批（待盖章终稿）">
                    {approvedList
                      .filter((a) => !inspectRes.matched_candidates.some((c) => c.contract_id === a.contract_id))
                      .map((a) => (
                        <option key={`ap-${a.contract_id}`} value={String(a.contract_id)}>
                          手动对比终稿：#{a.contract_id} {a.title}
                        </option>
                      ))}
                  </optgroup>
                )}
                {unapprovedReviews.filter(
                  (u) => !inspectRes.matched_candidates.some((c) => c.contract_id === u.contract_id),
                ).length > 0 && (
                  <optgroup label="审阅中 / 待修改合同（尚未点确认通过）">
                    {unapprovedReviews
                      .filter((u) => !inspectRes.matched_candidates.some((c) => c.contract_id === u.contract_id))
                      .map((u) => (
                        <option key={`un-${u.contract_id}`} value={String(u.contract_id)}>
                          比对待审稿：#{u.contract_id} {u.title}（{u.status === 'pending_revision' ? '待修改' : '审阅中'}）
                        </option>
                      ))}
                  </optgroup>
                )}
              </select>
            </div>
          </div>

          {inspecting && (
            <div className="flex items-center gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-4 py-3 text-xs font-semibold text-indigo-800">
              <Loader2 className="h-4 w-4 animate-spin" /> 正在重新执行条款级防篡改智能比对，请稍候...
            </div>
          )}

          {inspectRes.diff_report ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-2 text-xs">
                <span className="rounded-full bg-indigo-100 px-3 py-1 font-bold text-indigo-800">
                  对比目标：#{inspectRes.matched_contract_id} {inspectRes.matched_contract_title}
                </span>
                <span className="rounded-full bg-rose-100 px-3 py-1 font-bold text-rose-700">
                  🔴 实质性差异：{inspectRes.diff_report.substantive_count} 处
                </span>
                <span className="rounded-full bg-amber-100 px-3 py-1 font-bold text-amber-800">
                  🟡 签署补填项：{inspectRes.diff_report.fillin_count} 处
                </span>
                <button
                  type="button"
                  onClick={() => setShowNoise(!showNoise)}
                  className="inline-flex items-center gap-1 rounded-full bg-slate-100 px-3 py-1 font-semibold text-slate-600 hover:bg-slate-200"
                >
                  ⚪ 排版 / OCR 噪点：{inspectRes.diff_report.noise_count} 处（{showNoise ? '收起' : '展开查看'}）
                  {showNoise ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                </button>
              </div>

              {inspectRes.diff_report.summary && (
                <div
                  className={`rounded-lg border px-3.5 py-2.5 text-xs font-medium ${
                    inspectRes.diff_report.has_substantive_diff
                      ? 'border-rose-200 bg-rose-50 text-rose-800'
                      : 'border-emerald-200 bg-emerald-50 text-emerald-800'
                  }`}
                >
                  {inspectRes.diff_report.summary}
                </div>
              )}

              <div className="space-y-2.5 max-h-80 overflow-y-auto pr-1">
                {inspectRes.diff_report.items
                  .filter((it) => it.category !== 'noise' || showNoise)
                  .map((it) => (
                    <div
                      key={it.block_id}
                      className={`rounded-lg border border-l-4 p-3 text-xs ${
                        it.category === 'substantive'
                          ? 'border-rose-200 border-l-rose-600 bg-rose-50/30'
                          : it.category === 'fillin'
                          ? 'border-amber-200 border-l-amber-500 bg-amber-50/30'
                          : 'border-slate-200 border-l-slate-400 bg-slate-50'
                      }`}
                    >
                      <div className="mb-1 flex items-center justify-between font-bold">
                        <span>
                          {it.category === 'substantive' ? '🔴 ' : it.category === 'fillin' ? '🟡 ' : '⚪ '}
                          {it.title}
                        </span>
                        <span className="text-[11px] font-normal text-slate-500">{it.reason}</span>
                      </div>
                      <div className="whitespace-pre-wrap leading-relaxed text-slate-700">
                        {it.segments.map((seg, i) =>
                          seg.op === 'del' ? (
                            <span key={i} className="rounded bg-rose-100 px-0.5 text-rose-800 line-through">
                              {seg.text}
                            </span>
                          ) : seg.op === 'ins' ? (
                            <span key={i} className="rounded bg-emerald-100 px-0.5 font-semibold text-emerald-800">
                              {seg.text}
                            </span>
                          ) : (
                            <span key={i}>{seg.text}</span>
                          ),
                        )}
                      </div>
                    </div>
                  ))}
              </div>
            </div>
          ) : (
            <div className="space-y-3">
              {unapprovedCandidates.length > 0 ? (
                <div className="rounded-xl border border-amber-300 bg-amber-50 p-4 space-y-2.5 text-xs text-amber-950">
                  <div className="flex items-start gap-2 font-bold text-amber-900">
                    <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-600" />
                    <div>
                      检测到盖章前审批队列中有高度相似合同，但尚未点击「确认通过审批」，因此系统未自动锁定为已核准终稿：
                    </div>
                  </div>
                  <div className="space-y-2">
                    {unapprovedCandidates.map((cand) => (
                      <div
                        key={cand.contract_id}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-white px-3.5 py-2.5"
                      >
                        <div>
                          <span className="font-bold text-slate-900">
                            #{cand.contract_id} 《{cand.title}》
                          </span>
                          <span className="ml-2 rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800">
                            {cand.status === 'pending_revision' ? '待修改' : '审阅中 · 未点确认通过'}
                          </span>
                          <span className="ml-2 font-mono text-[11px] text-slate-500">
                            文本相似度 {Math.round(cand.score * 100)}%
                          </span>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          <button
                            type="button"
                            disabled={inspecting}
                            onClick={() => handleRematch(String(cand.contract_id))}
                            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
                          >
                            <GitCompare className="h-3.5 w-3.5" /> 立即与该待审稿执行防篡改比对
                          </button>
                          {onOpenReviewContract && (
                            <button
                              type="button"
                              onClick={() => onOpenReviewContract(cand.contract_id)}
                              className="inline-flex items-center gap-1 rounded-lg border border-amber-300 bg-amber-50 px-3 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100"
                            >
                              前往审批页确认通过 <ArrowRight className="h-3.5 w-3.5" />
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-900">
                  📂 未在「已通过盖章前审批」列表中找到自动匹配的终稿。你可以直接在右上角下拉框手动指定要对比的合同，或直接点击下方按钮按 <b>「无前置审批直归档」</b> 抽取要素入账。
                </div>
              )}
            </div>
          )}

          {/* Collapsible OCR Text Preview */}
          {inspectRes.ocr_text_preview && (
            <div className="rounded-lg border border-slate-200 bg-slate-50/80">
              <button
                type="button"
                onClick={() => setShowOcrPreview(!showOcrPreview)}
                className="flex w-full items-center justify-between px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-100"
              >
                <span className="inline-flex items-center gap-1.5">
                  <FileText className="h-3.5 w-3.5 text-indigo-600" />
                  OCR 识别正文预览（共 {inspectRes.page_count} 页 ·{' '}
                  {(inspectRes.ocr_char_count ?? inspectRes.ocr_text_preview.length).toLocaleString()} 字）
                </span>
                <span className="inline-flex items-center gap-1 text-[11px] text-slate-500">
                  {showOcrPreview ? '收起预览' : '展开核对识别文本'}
                  {showOcrPreview ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
                </span>
              </button>
              {showOcrPreview && (
                <pre className="max-h-56 overflow-y-auto whitespace-pre-wrap border-t border-slate-200 bg-white p-3.5 font-sans text-xs leading-relaxed text-slate-700">
                  {inspectRes.ocr_text_preview}
                  {(inspectRes.ocr_char_count ?? 0) > inspectRes.ocr_text_preview.length ? '\n……（仅展示前 2000 字预览）' : ''}
                </pre>
              )}
            </div>
          )}

          {/* Action Bar for Step 2 -> Step 3 */}
          {!form && (
            <div className="border-t border-slate-100 pt-3 space-y-3">
              {/* 静默预抽取状态条 */}
              <div className="flex flex-wrap items-center justify-between gap-2 text-[11.5px]">
                {inspectRes.prefetch_status === 'ready' ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-50 px-3 py-1 font-semibold text-emerald-700">
                    <Zap className="h-3.5 w-3.5" /> 后台已静默预抽完结构化要素 · 点击确认即可 0 秒秒开表单
                  </span>
                ) : inspectRes.prefetch_status === 'running' ? (
                  <span className="inline-flex items-center gap-1.5 rounded-full bg-indigo-50 px-3 py-1 font-medium text-indigo-700">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" /> 后台正静默预抽表单要素（你看完差异即可秒开；也可点右侧「免等 AI」立即进表单）
                  </span>
                ) : (
                  <span className="text-slate-400">
                    可选择 AI 抽取或「免等 AI · 本地规则秒开」快速核对入账
                  </span>
                )}
              </div>

              {inspectRes.diff_report?.has_substantive_diff ? (
                <div className="space-y-3">
                  {showForceBox && (
                    <div className="rounded-lg border border-rose-200 bg-rose-50 p-3 space-y-2">
                      <label className="block text-xs font-bold text-rose-800">
                        强制保存说明（必填，将永久记入合同台账与审计日志）*
                      </label>
                      <input
                        value={overrideReason}
                        onChange={(e) => setOverrideReason(e.target.value)}
                        placeholder="如：已向张总确认，因急单同意对方修改后的付款比例..."
                        className="w-full rounded-lg border border-rose-300 bg-white px-3 py-2 text-xs"
                      />
                    </div>
                  )}
                  <div className="flex flex-wrap justify-end gap-2">
                    <button
                      onClick={handleCancelStaging}
                      className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                    >
                      🚫 撤销归档（退回核查）
                    </button>
                    {!showForceBox ? (
                      <button
                        onClick={() => setShowForceBox(true)}
                        className="rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700"
                      >
                        ⚠️ 忽略警告，填因强制保存
                      </button>
                    ) : (
                      <>
                        <button
                          type="button"
                          disabled={extracting}
                          onClick={() => handleProceedExtract(true, true)}
                          className="inline-flex items-center gap-1.5 rounded-lg border border-rose-300 bg-white px-3.5 py-2 text-xs font-semibold text-rose-700 hover:bg-rose-50 disabled:opacity-50"
                        >
                          <Zap className="h-3.5 w-3.5" /> 免等 AI · 本地规则秒开表单
                        </button>
                        <button
                          type="button"
                          disabled={extracting}
                          onClick={() => handleProceedExtract(true, false)}
                          className="inline-flex items-center gap-1.5 rounded-lg bg-rose-600 px-4 py-2 text-xs font-semibold text-white hover:bg-rose-700 disabled:opacity-50"
                        >
                          {extracting ? (
                            <Loader2 className="h-3.5 w-3.5 animate-spin" />
                          ) : inspectRes.prefetch_status === 'ready' ? (
                            <Zap className="h-3.5 w-3.5" />
                          ) : null}
                          {inspectRes.prefetch_status === 'ready'
                            ? '确认强存 · 秒开 AI 核对表单 →'
                            : '确认强存并抽取关键要素'}
                        </button>
                      </>
                    )}
                  </div>
                </div>
              ) : (
                <div className="flex flex-wrap justify-end gap-2">
                  <button
                    onClick={handleCancelStaging}
                    className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-semibold text-slate-700"
                  >
                    取消
                  </button>
                  <button
                    type="button"
                    disabled={extracting}
                    onClick={() => handleProceedExtract(false, true)}
                    className="inline-flex items-center gap-1.5 rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs font-semibold text-indigo-700 hover:bg-indigo-100 disabled:opacity-50"
                  >
                    <Zap className="h-3.5 w-3.5" /> 免等 AI · 本地规则秒开表单
                  </button>
                  <button
                    type="button"
                    disabled={extracting}
                    onClick={() => handleProceedExtract(false, false)}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                  >
                    {extracting ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : inspectRes.prefetch_status === 'ready' ? (
                      <Zap className="h-3.5 w-3.5" />
                    ) : null}
                    {extracting
                      ? '正在加载表单...'
                      : inspectRes.prefetch_status === 'ready'
                      ? '下一步：秒开 AI 核对表单 →'
                      : '下一步：AI 抽取要素并核对入账 →'}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {/* Step 3: AI Pre-filled Structured Confirmation Form */}
      {form && (
        <form onSubmit={handleCommit} className="rounded-xl border border-indigo-200 bg-white p-5 shadow-sm space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
            <div className="flex items-center gap-2">
              <CheckCircle2 className="h-5 w-5 text-indigo-600" />
              <h3 className="text-sm font-bold text-slate-900">Step 3 · AI 结构化要素预填（请财务 10 秒核对确认后正式入账）</h3>
            </div>
            <div className="flex gap-1.5">
              {form.has_pre_seal_approval ? (
                <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">审批闭环完整</span>
              ) : (
                <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">无前置审批直归档</span>
              )}
              {form.archived_with_diff_override && (
                <span className="rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700">盖章差异强存</span>
              )}
            </div>
          </div>

          {step3DraftRestored && (
            <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-800">
              <span>📝 已自动恢复上次切页前编辑的归档核对草稿，可继续修改并正式入账</span>
              <button
                type="button"
                onClick={() => {
                  setStep3DraftRestored(false)
                  setForm(null)
                  try {
                    window.sessionStorage.removeItem(ARCHIVE_STEP3_DRAFT_KEY)
                  } catch {
                    // ignore
                  }
                }}
                className="font-semibold text-indigo-700 hover:underline"
              >
                清除草稿并返回 Step 2
              </button>
            </div>
          )}

          {!form.llm_used && form.llm_notice && (
            <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-800">
              ⚠️ {form.llm_notice}
            </div>
          )}

          <div className="grid grid-cols-1 gap-3.5 md:grid-cols-3">
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">合同性质 *</label>
              <select
                value={form.contract_category}
                onChange={(e) => {
                  const nextCat = e.target.value as 'main' | 'supplement'
                  setForm({ ...form, contract_category: nextCat })
                  if (nextCat === 'supplement') {
                    const cur = yuanStrToCents(amountYuanInput)
                    if (cur < 0) {
                      setSupplementDirection('decrease')
                      setAmountYuanInput(centsToYuanStr(Math.abs(cur)))
                    } else if (!supplementDirection) {
                      setSupplementDirection('increase')
                    }
                  }
                }}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              >
                <option value="main">主合同（独立合同）</option>
                <option value="supplement">补充协议 / 变更单（自动增减主合同生效总额）</option>
              </select>
            </div>

            {form.contract_category === 'supplement' && (
              <div>
                <label className="mb-1 block text-xs font-semibold text-rose-700">挂载主合同 *</label>
                <select
                  required
                  value={form.parent_contract_id ? String(form.parent_contract_id) : ''}
                  onChange={(e) => setForm({ ...form, parent_contract_id: e.target.value ? Number(e.target.value) : null })}
                  className="w-full rounded-lg border border-rose-300 px-3 py-2 text-xs"
                >
                  <option value="">请选择对应的已归档主合同...</option>
                  {form.main_contract_options.map((m) => (
                    <option key={m.id} value={String(m.id)}>
                      {m.contract_no || `#${m.id}`} · {m.title}（现额 {formatCents(m.effective_amount_cents)}）
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">我方签约主体 *</label>
              <select
                value={form.our_entity_id ? String(form.our_entity_id) : ''}
                onChange={(e) => setForm({ ...form, our_entity_id: e.target.value ? Number(e.target.value) : null })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              >
                {entities.map((e) => (
                  <option key={e.id} value={String(e.id)}>
                    {e.name}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">合同编号</label>
              <input
                value={form.contract_no}
                onChange={(e) => setForm({ ...form, contract_no: e.target.value })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
              />
            </div>

            <div className="md:col-span-2">
              <label className="mb-1 block text-xs font-semibold text-slate-600">合同名称 *</label>
              <input
                required
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              />
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">收付方向 *</label>
              <select
                value={form.direction}
                onChange={(e) => setForm({ ...form, direction: e.target.value as ArchiveExtractFormResponse['direction'] })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              >
                <option value="payable">付款合同（支出 / 采购）</option>
                <option value="receivable">收款合同（收入 / 销售）</option>
                <option value="bilateral">双向合同</option>
                <option value="non_financial">无金额协议（NDA / 合作框架）</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">计价模式 *</label>
              <select
                value={form.pricing_mode}
                onChange={(e) => setForm({ ...form, pricing_mode: e.target.value as 'fixed_amount' | 'framework_open' })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              >
                <option value="fixed_amount">固定总额合同（启用超额校验）</option>
                <option value="framework_open">框架 / 单价合同（无固定总额，不误报超额）</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">
                {form.contract_category === 'supplement' ? '补充协议变更方向与绝对金额（元）' : '合同含税总金额（元）'}
              </label>
              {form.contract_category === 'supplement' && form.pricing_mode !== 'framework_open' ? (
                <div className="space-y-1.5">
                  <div className="flex gap-1.5">
                    <select
                      value={supplementDirection}
                      onChange={(e) => setSupplementDirection(e.target.value as 'increase' | 'decrease' | '')}
                      className={`w-28 shrink-0 rounded-lg border px-2 py-2 text-xs font-semibold ${
                        !supplementDirection
                          ? 'border-rose-400 bg-rose-50 text-rose-700'
                          : supplementDirection === 'decrease'
                          ? 'border-amber-400 bg-amber-50 text-amber-800'
                          : 'border-emerald-400 bg-emerald-50 text-emerald-800'
                      }`}
                    >
                      <option value="">请选择方向*</option>
                      <option value="increase">调增 (+)</option>
                      <option value="decrease">调减 (-)</option>
                    </select>
                    <input
                      value={amountYuanInput}
                      onChange={(e) => {
                        const raw = e.target.value
                        if (raw.trim().startsWith('-')) {
                          setSupplementDirection('decrease')
                          setAmountYuanInput(raw.trim().slice(1))
                        } else if (raw.trim().startsWith('+')) {
                          setSupplementDirection('increase')
                          setAmountYuanInput(raw.trim().slice(1))
                        } else {
                          setAmountYuanInput(raw)
                        }
                      }}
                      placeholder="输入正数金额，如 20000.00"
                      className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs"
                    />
                  </div>
                  {form.amount_direction_conflict && !supplementDirection && (
                    <div className="rounded border border-rose-200 bg-rose-50 px-2.5 py-1.5 text-[11px] font-medium text-rose-700">
                      ⚠️ {form.amount_direction_conflict_reason || '检测到增减方向语义矛盾，请手动选择「调增 (+)」或「调减 (-)」'}
                    </div>
                  )}
                  {(() => {
                    const parentOpt = form.main_contract_options.find((m) => m.id === form.parent_contract_id)
                    if (!parentOpt) return null
                    const deltaCents = supplementDirection ? computeSignedOriginalAmountCents() : null
                    const afterCents = deltaCents !== null ? parentOpt.effective_amount_cents + deltaCents : null
                    return (
                      <div className="rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-[11px] text-slate-600 space-y-0.5">
                        <div className="flex justify-between">
                          <span>变更前主合同总额：</span>
                          <span className="font-mono font-semibold text-slate-800">
                            {formatCents(parentOpt.effective_amount_cents)}
                          </span>
                        </div>
                        <div className="flex justify-between">
                          <span>本次变更额：</span>
                          <span
                            className={`font-mono font-bold ${
                              deltaCents === null
                                ? 'text-rose-600'
                                : deltaCents < 0
                                ? 'text-amber-700'
                                : 'text-emerald-700'
                            }`}
                          >
                            {deltaCents === null
                              ? '待选择方向'
                              : `${deltaCents > 0 ? '+' : deltaCents < 0 ? '-' : ''}${formatCents(Math.abs(deltaCents))}`}
                          </span>
                        </div>
                        {afterCents !== null && (
                          <div className="flex justify-between border-t border-slate-200 pt-0.5">
                            <span>变更后预计生效总额：</span>
                            <span
                              className={`font-mono font-bold ${
                                afterCents < 0 ? 'text-rose-600' : 'text-indigo-700'
                              }`}
                            >
                              {afterCents < 0 ? `-${formatCents(Math.abs(afterCents))}` : formatCents(afterCents)}
                            </span>
                          </div>
                        )}
                      </div>
                    )
                  })()}
                </div>
              ) : (
                <input
                  disabled={form.pricing_mode === 'framework_open'}
                  value={form.pricing_mode === 'framework_open' ? '0.00' : amountYuanInput}
                  onChange={(e) => setAmountYuanInput(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-xs disabled:bg-slate-100"
                />
              )}
            </div>

            <div className="md:col-span-2">
              <label className="mb-1 block text-xs font-semibold text-slate-600">合同标的物摘要</label>
              <input
                value={form.subject_matter}
                onChange={(e) => setForm({ ...form, subject_matter: e.target.value })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              />
            </div>

            <div className="grid grid-cols-2 gap-2">
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">生效日期</label>
                <input
                  type="date"
                  value={form.effective_date || ''}
                  onChange={(e) => setForm({ ...form, effective_date: e.target.value || null })}
                  className="w-full rounded-lg border border-slate-300 px-2 py-2 text-xs"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">到期日期</label>
                <input
                  type="date"
                  value={form.expiry_date || ''}
                  onChange={(e) => setForm({ ...form, expiry_date: e.target.value || null })}
                  className="w-full rounded-lg border border-slate-300 px-2 py-2 text-xs"
                />
              </div>
            </div>
          </div>

          {/* Multi-party table */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-800">
                👥 签约主体清单（{form.parties.length >= 3 ? '多方合同' : '两方合同'} · 可维护约定收款银行账号作为付款防诈基准）
              </span>
              <button
                type="button"
                onClick={() =>
                  setForm({
                    ...form,
                    parties: [
                      ...form.parties,
                      {
                        party_role: form.parties.length === 2 ? '丙方' : '签约方',
                        party_name_raw: '',
                        is_our_entity: false,
                        our_entity_id: null,
                        bank_name: '',
                        bank_account: '',
                        is_designated_payee: false,
                      },
                    ],
                  })
                }
                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Plus className="h-3.5 w-3.5" /> 新增签约方
              </button>
            </div>
            <div className="overflow-x-auto rounded-lg border border-slate-200">
              <table className="w-full text-xs">
                <thead className="bg-slate-50 text-slate-500">
                  <tr>
                    <th className="px-2.5 py-2 text-left">角色</th>
                    <th className="px-2.5 py-2 text-left">单位全称 *</th>
                    <th className="px-2.5 py-2 text-left">我方</th>
                    <th className="px-2.5 py-2 text-left">指定结算方</th>
                    <th className="px-2.5 py-2 text-left">约定开户行</th>
                    <th className="px-2.5 py-2 text-left">约定银行账号</th>
                    <th className="px-2.5 py-2"></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {form.parties.map((p, idx) => (
                    <tr key={idx}>
                      <td className="p-2 w-24">
                        <input
                          value={p.party_role}
                          onChange={(e) => updateParty(idx, { party_role: e.target.value })}
                          className="w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </td>
                      <td className="p-2">
                        <input
                          required
                          value={p.party_name_raw}
                          onChange={(e) => updateParty(idx, { party_name_raw: e.target.value })}
                          className="w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </td>
                      <td className="p-2 text-center w-14">
                        <input
                          type="checkbox"
                          checked={p.is_our_entity}
                          onChange={(e) =>
                            updateParty(idx, {
                              is_our_entity: e.target.checked,
                              is_designated_payee: e.target.checked ? false : p.is_designated_payee,
                            })
                          }
                          className="accent-indigo-600"
                        />
                      </td>
                      <td className="p-2 text-center w-20">
                        <input
                          type="checkbox"
                          disabled={p.is_our_entity}
                          checked={p.is_designated_payee}
                          onChange={(e) => updateParty(idx, { is_designated_payee: e.target.checked })}
                          title="多方合同时勾选实际收款/付款结算主体（仅担保方请勿勾选）"
                          className="accent-emerald-600 disabled:opacity-30"
                        />
                      </td>
                      <td className="p-2">
                        <input
                          value={p.bank_name}
                          onChange={(e) => updateParty(idx, { bank_name: e.target.value })}
                          placeholder="选填"
                          className="w-full rounded border border-slate-300 px-2 py-1"
                        />
                      </td>
                      <td className="p-2">
                        <input
                          value={p.bank_account}
                          onChange={(e) => updateParty(idx, { bank_account: e.target.value })}
                          placeholder="用于付款防诈校验"
                          className="w-full rounded border border-slate-300 px-2 py-1 font-mono"
                        />
                      </td>
                      <td className="p-2 w-10 text-center">
                        {form.parties.length > 1 && (
                          <button
                            type="button"
                            onClick={() => setForm({ ...form, parties: form.parties.filter((_, i) => i !== idx) })}
                            className="text-rose-500 hover:text-rose-700"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          {/* Payment Schedules table */}
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <span className="text-xs font-bold text-slate-800">📅 收付款时间节点计划表（共 {form.schedules.length} 期）</span>
              <button
                type="button"
                onClick={() =>
                  setForm({
                    ...form,
                    schedules: [
                      ...form.schedules,
                      {
                        seq_no: form.schedules.length + 1,
                        milestone_name: `第${form.schedules.length + 1}期款项`,
                        ratio_percent: null,
                        planned_amount_cents: 0,
                        due_date: null,
                        trigger_condition: '',
                      },
                    ],
                  })
                }
                className="inline-flex items-center gap-1 rounded border border-slate-300 px-2 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                <Plus className="h-3.5 w-3.5" /> 新增节点
              </button>
            </div>
            {form.schedules.length > 0 && (
              <div className="overflow-x-auto rounded-lg border border-slate-200">
                <table className="w-full text-xs">
                  <thead className="bg-slate-50 text-slate-500">
                    <tr>
                      <th className="px-2.5 py-2 text-left">节点名称</th>
                      <th className="px-2.5 py-2 text-left">计划金额（元）</th>
                      <th className="px-2.5 py-2 text-left">预计日期</th>
                      <th className="px-2.5 py-2 text-left">触发条件</th>
                      <th className="px-2.5 py-2"></th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {form.schedules.map((s, idx) => (
                      <tr key={idx}>
                        <td className="p-2">
                          <input
                            value={s.milestone_name}
                            onChange={(e) => updateSchedule(idx, { milestone_name: e.target.value })}
                            className="w-full rounded border border-slate-300 px-2 py-1"
                          />
                        </td>
                        <td className="p-2 w-32">
                          <input
                            defaultValue={centsToYuanStr(s.planned_amount_cents)}
                            onBlur={(e) => updateSchedule(idx, { planned_amount_cents: yuanStrToCents(e.target.value) })}
                            className="w-full rounded border border-slate-300 px-2 py-1 font-mono"
                          />
                        </td>
                        <td className="p-2 w-36">
                          <input
                            type="date"
                            value={s.due_date || ''}
                            onChange={(e) => updateSchedule(idx, { due_date: e.target.value || null })}
                            className="w-full rounded border border-slate-300 px-2 py-1"
                          />
                        </td>
                        <td className="p-2">
                          <input
                            value={s.trigger_condition}
                            onChange={(e) => updateSchedule(idx, { trigger_condition: e.target.value })}
                            placeholder="如：验收合格并收到专票后15日内"
                            className="w-full rounded border border-slate-300 px-2 py-1"
                          />
                        </td>
                        <td className="p-2 w-10 text-center">
                          <button
                            type="button"
                            onClick={() => setForm({ ...form, schedules: form.schedules.filter((_, i) => i !== idx) })}
                            className="text-rose-500 hover:text-rose-700"
                          >
                            <Trash2 className="h-3.5 w-3.5" />
                          </button>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>

          <div className="flex justify-end gap-2 border-t border-slate-100 pt-3">
            <button
              type="button"
              onClick={handleCancelStaging}
              className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700"
            >
              放弃本次归档
            </button>
            <button
              type="submit"
              disabled={committing}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-5 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
            >
              {committing && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              ✅ 确认无误，正式归档写入台账
            </button>
          </div>
        </form>
      )}

      {/* Archived Contracts List */}
      <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="border-b border-slate-200 px-5 py-3.5 flex items-center justify-between">
          <span className="text-sm font-bold text-slate-900">已归档合同库（共 {archivedList.length} 份）</span>
        </div>
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
              <tr>
                <th className="px-4 py-2.5">合同编号 / 名称</th>
                <th className="px-4 py-2.5">方向与类型</th>
                <th className="px-4 py-2.5">相对方</th>
                <th className="px-4 py-2.5">生效总额</th>
                <th className="px-4 py-2.5">合规标记</th>
                <th className="px-4 py-2.5 text-right">原件</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {archivedList.length === 0 ? (
                <tr>
                  <td colSpan={6} className="px-4 py-8 text-center text-slate-400">
                    尚未归档任何盖章合同，请在上方上传盖章扫描件开始归档。
                  </td>
                </tr>
              ) : (
                archivedList.map((c) => (
                  <tr key={c.id} className="hover:bg-slate-50/70">
                    <td className="px-4 py-3">
                      <div className="font-bold text-slate-900">{c.title}</div>
                      <div className="font-mono text-[11px] text-slate-400">
                        {c.contract_no || `#${c.id}`} · {c.our_entity_name}
                      </div>
                    </td>
                    <td className="px-4 py-3 space-x-1">
                      <span
                        className={`rounded-full px-2 py-0.5 font-semibold ${
                          c.direction === 'payable'
                            ? 'bg-rose-50 text-rose-700'
                            : c.direction === 'receivable'
                            ? 'bg-emerald-50 text-emerald-700'
                            : 'bg-slate-100 text-slate-600'
                        }`}
                      >
                        {c.direction === 'payable' ? '付款' : c.direction === 'receivable' ? '收款' : c.direction}
                      </span>
                      {c.contract_category === 'supplement' && (
                        <span className="rounded-full bg-amber-50 px-2 py-0.5 font-semibold text-amber-700">补充协议</span>
                      )}
                      {c.supplement_count > 0 && (
                        <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-semibold text-indigo-700">
                          含 {c.supplement_count} 份补充
                        </span>
                      )}
                      {c.is_multiparty && (
                        <span className="rounded-full bg-sky-50 px-2 py-0.5 font-semibold text-sky-700">多方</span>
                      )}
                      {c.pricing_mode === 'framework_open' && (
                        <span className="rounded-full bg-purple-50 px-2 py-0.5 font-semibold text-purple-700">框架</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-slate-700">{c.counterparty_names || '—'}</td>
                    <td className="px-4 py-3 font-mono font-bold text-slate-900">
                      {c.pricing_mode === 'framework_open' ? '框架无固定总额' : formatCents(c.effective_amount_cents)}
                    </td>
                    <td className="px-4 py-3">
                      {c.archived_with_diff_override ? (
                        <span
                          title={c.diff_override_reason}
                          className="rounded-full bg-rose-100 px-2 py-0.5 font-semibold text-rose-700"
                        >
                          盖章差异强存
                        </span>
                      ) : c.has_pre_seal_approval ? (
                        <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700">审批闭环</span>
                      ) : (
                        <span className="rounded-full bg-slate-100 px-2 py-0.5 font-semibold text-slate-600">无前置直归档</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      {c.archived_version_id && (
                        <a
                          href={`/api/v1/contracts/${c.id}/versions/${c.archived_version_id}/file`}
                          className="inline-flex items-center gap-1 text-indigo-600 hover:underline font-semibold"
                        >
                          <Download className="h-3.5 w-3.5" /> 下载原件
                        </a>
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
  )
}
