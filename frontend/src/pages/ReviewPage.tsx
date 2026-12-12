import React, { useEffect, useRef, useState } from 'react'
import {
  AlertTriangle,
  CheckCircle2,
  Copy,
  Download,
  Edit3,
  FilePlus2,
  GitCompare,
  Loader2,
  SkipForward,
  Upload,
} from 'lucide-react'
import {
  api,
  type BackgroundTask,
  type OurEntity,
  type ReviewDetail,
  type ReviewQueueItem,
} from '../api/client'
import { MultiFilePicker } from '../components/MultiFilePicker'

interface ReviewPageProps {
  entities: OurEntity[]
  selectedEntityId: string
  onNotify: (msg: string) => void
  onGoSettings: () => void
  onTaskSubmitted: (task: BackgroundTask) => void
  openedTask: BackgroundTask | null
  onConsumeOpenedTask: () => void
  focusContractId?: number | null
  onConsumeFocusContract?: () => void
}

const STATUS_BADGE: Record<string, { label: string; cls: string }> = {
  reviewing: { label: '审阅中', cls: 'bg-indigo-50 text-indigo-700' },
  pending_revision: { label: '待修改(已锁快照)', cls: 'bg-amber-50 text-amber-700' },
  approved_pre_seal: { label: '已通过 · 待盖章', cls: 'bg-emerald-50 text-emerald-700' },
}

const DIRECTION_LABEL: Record<string, string> = {
  payable: '付款/采购方立场',
  receivable: '收款/销售方立场',
  bilateral: '双向合作',
  non_financial: '无金额协议',
}

export const ReviewPage: React.FC<ReviewPageProps> = ({
  entities,
  selectedEntityId,
  onNotify,
  onGoSettings,
  onTaskSubmitted,
  openedTask,
  onConsumeOpenedTask,
  focusContractId,
  onConsumeFocusContract,
}) => {
  const [queue, setQueue] = useState<ReviewQueueItem[]>([])
  const [statusFilter, setStatusFilter] = useState<string>('ALL')
  const [activeId, setActiveId] = useState<number | null>(null)
  const [detail, setDetail] = useState<ReviewDetail | null>(null)
  const [focusedClause, setFocusedClause] = useState<string>('')
  const [viewMode, setViewMode] = useState<'clauses' | 'diff'>('clauses')
  const loadSeqRef = useRef(0)

  // Upload new contract modal state (supports multiple files)
  const [showUpload, setShowUpload] = useState(false)
  const [uploadFiles, setUploadFiles] = useState<File[]>([])
  const [uploadEntity, setUploadEntity] = useState<string>('')
  const [uploadDir, setUploadDir] = useState<string>('payable')
  const [uploadTitle, setUploadTitle] = useState<string>('')
  const [uploading, setUploading] = useState(false)

  // Upload revision modal state (supports multiple files)
  const [showRevisionModal, setShowRevisionModal] = useState(false)
  const [revisionFiles, setRevisionFiles] = useState<File[]>([])
  const [revising, setRevising] = useState(false)

  // Ignore remark inline state
  const [ignoringRiskId, setIgnoringRiskId] = useState<number | null>(null)
  const [ignoreReasonInput, setIgnoreReasonInput] = useState('')

  const loadQueue = async (keepActiveId?: number | null) => {
    const seq = ++loadSeqRef.current
    try {
      const items = await api.listReviews({ status: statusFilter, our_entity_id: selectedEntityId })
      if (seq !== loadSeqRef.current) return
      setQueue(items)
      const targetId = keepActiveId !== undefined ? keepActiveId : activeId
      if (targetId && items.some((x) => x.contract_id === targetId)) {
        setActiveId(targetId)
        const d = await api.getReviewDetail(targetId)
        if (seq !== loadSeqRef.current) return
        setDetail(d)
      } else if (items.length > 0) {
        setActiveId(items[0].contract_id)
        const d = await api.getReviewDetail(items[0].contract_id)
        if (seq !== loadSeqRef.current) return
        setDetail(d)
        setViewMode(d.latest_diff ? 'diff' : 'clauses')
      } else {
        setActiveId(null)
        setDetail(null)
      }
    } catch (err: unknown) {
      onNotify(`加载审批列表失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  useEffect(() => {
    const preferred =
      focusContractId ||
      (openedTask ? Number(openedTask.result_data?.contract_id || openedTask.result_ref_id) || undefined : undefined)
    loadQueue(preferred)
  }, [statusFilter, selectedEntityId])

  useEffect(() => {
    if (!uploadEntity && entities.length > 0) {
      const def = entities.find((e) => e.is_default) || entities[0]
      setUploadEntity(String(def.id))
    }
  }, [entities])

  // 当从归档页跳转过来确认通过审批时自动定位到对应合同
  useEffect(() => {
    if (!focusContractId) return
    setStatusFilter('ALL')
    setActiveId(focusContractId)
    loadQueue(focusContractId)
    onConsumeFocusContract?.()
  }, [focusContractId])

  // 当用户从后台任务完成弹窗或任务列表点击「查看结果」时自动定位到该合同
  useEffect(() => {
    if (!openedTask) return
    const cid = Number(openedTask.result_data?.contract_id || openedTask.result_ref_id)
    if (cid) {
      setStatusFilter('ALL')
      setActiveId(cid)
      loadQueue(cid).then(() => {
        if (openedTask.task_type === 'review_revision') {
          setViewMode('diff')
        }
      })
      onNotify(`✅ 已打开后台审查结果（合同 #${cid}）`)
    }
    onConsumeOpenedTask()
  }, [openedTask])

  const selectContract = async (cid: number) => {
    setActiveId(cid)
    setIgnoringRiskId(null)
    try {
      const d = await api.getReviewDetail(cid)
      setDetail(d)
      setViewMode(d.latest_diff ? 'diff' : 'clauses')
    } catch (err: unknown) {
      onNotify(`读取合同详情失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleUploadNew = async (e: React.FormEvent) => {
    e.preventDefault()
    if (uploadFiles.length === 0) return
    setUploading(true)
    try {
      const task = await api.uploadReviewContractAsync(uploadFiles, uploadEntity, uploadDir, uploadTitle)
      setShowUpload(false)
      setUploadFiles([])
      setUploadTitle('')
      onTaskSubmitted(task)
    } catch (err: unknown) {
      onNotify(`提交后台审查失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setUploading(false)
    }
  }

  const handleRiskAction = async (riskId: number, action: 'pending' | 'modify' | 'ignore', reason = '') => {
    if (!detail) return
    try {
      const updated = await api.updateRiskAction(detail.contract_id, riskId, action, reason)
      setDetail(updated)
      setIgnoringRiskId(null)
      setIgnoreReasonInput('')
      await loadQueue(detail.contract_id)
      if (action === 'modify') {
        onNotify(`📌 已锁定 v${updated.latest_version_no} 快照并标记为“待修改”，线下改完后请上传新版比对`)
      } else if (action === 'ignore') {
        onNotify('⏭️ 已记录忽略该风险项')
      }
    } catch (err: unknown) {
      onNotify(`操作失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleUploadRevisionSubmit = async (e: React.FormEvent) => {
    e.preventDefault()
    if (revisionFiles.length === 0 || !detail) return
    setRevising(true)
    try {
      const task = await api.uploadReviewRevisionAsync(detail.contract_id, revisionFiles)
      setShowRevisionModal(false)
      setRevisionFiles([])
      onTaskSubmitted(task)
    } catch (err: unknown) {
      onNotify(`提交修订版比对失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setRevising(false)
    }
  }

  const handleApprove = async () => {
    if (!detail) return
    try {
      const updated = await api.approveReview(detail.contract_id, '人工复核全部风险后确认通过')
      setDetail(updated)
      await loadQueue(detail.contract_id)
      onNotify(`🎉 《${updated.title}》v${updated.latest_version_no} 已通过审批并锁定为待盖章终稿！`)
    } catch (err: unknown) {
      onNotify(`无法审批通过：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleExport = async (fmt: 'docx' | 'markdown') => {
    if (!detail) return
    try {
      await api.exportReviewComments(detail.contract_id, fmt)
      onNotify(fmt === 'docx' ? '📄 已导出 Word 审阅批注稿（.docx）' : '📝 已导出 Markdown 审查意见单')
    } catch (err: unknown) {
      onNotify(`导出失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const focusClause = (cid: string) => {
    setFocusedClause(cid)
    const el = document.getElementById(`rev-clause-${cid}`)
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-12 h-[calc(100vh-108px)]">
      {/* Left Queue */}
      <div className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-3 overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200 px-4 py-3">
          <span className="text-sm font-bold text-slate-900">待盖章审批队列</span>
          <button
            onClick={() => setShowUpload(true)}
            className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
          >
            <FilePlus2 className="h-3.5 w-3.5" /> 上传新合同
          </button>
        </div>

        <div className="flex gap-1 border-b border-slate-100 px-3 py-2 text-[11.5px]">
          {[
            { k: 'ALL', l: '全部' },
            { k: 'reviewing', l: '审阅中' },
            { k: 'pending_revision', l: '待修改' },
            { k: 'approved_pre_seal', l: '已通过' },
          ].map((f) => (
            <button
              key={f.k}
              onClick={() => setStatusFilter(f.k)}
              className={`rounded-md px-2 py-1 font-semibold ${
                statusFilter === f.k ? 'bg-indigo-50 text-indigo-700' : 'text-slate-500 hover:bg-slate-50'
              }`}
            >
              {f.l}
            </button>
          ))}
        </div>

        <div className="flex-1 overflow-y-auto p-2.5 space-y-2">
          {queue.length === 0 ? (
            <div className="py-10 text-center text-xs text-slate-400">
              暂无待审合同，点击右上角「上传新合同」开始审查。
            </div>
          ) : (
            queue.map((item) => {
              const st = STATUS_BADGE[item.status] || { label: item.status, cls: 'bg-slate-100 text-slate-600' }
              const active = item.contract_id === activeId
              return (
                <div
                  key={item.contract_id}
                  onClick={() => selectContract(item.contract_id)}
                  className={`cursor-pointer rounded-lg border p-3 transition ${
                    active ? 'border-indigo-500 bg-indigo-50/60' : 'border-slate-200 bg-white hover:border-indigo-200'
                  }`}
                >
                  <div className="mb-1 flex items-center justify-between">
                    <span className="font-mono text-[11px] text-slate-400">
                      #{item.contract_id} · v{item.latest_version_no}
                    </span>
                    <span className={`rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${st.cls}`}>{st.label}</span>
                  </div>
                  <div className="line-clamp-2 text-xs font-bold text-slate-900">{item.title}</div>
                  <div className="mt-1 flex items-center justify-between text-[11px] text-slate-500">
                    <span className="truncate max-w-[130px]">{item.counterparty_name}</span>
                    <span className="tabular-num">
                      风险 {item.total_risk_count}（待处 {item.pending_risk_count + item.modify_risk_count}）
                    </span>
                  </div>
                </div>
              )
            })
          )}
        </div>
      </div>

      {/* Right Split Workspace */}
      <div className="flex flex-col rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-9 overflow-hidden">
        {!detail ? (
          <div className="flex flex-1 flex-col items-center justify-center p-10 text-center space-y-3">
            <FilePlus2 className="h-12 w-12 text-slate-300" />
            <div className="text-base font-bold text-slate-700">请从左侧选择合同，或上传一份待盖章合同开始 AI 审阅</div>
            <p className="max-w-md text-xs text-slate-500">
              支持 Word (.docx)、PDF 及扫描件图片。系统将自动运行本地红线规则引擎 + 大模型条款审查，并支持多轮修订比对与一键导出 Word 批注。
            </p>
            <button
              onClick={() => setShowUpload(true)}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              + 上传第一份待审合同
            </button>
          </div>
        ) : (
          <>
            {/* Header Toolbar */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3.5">
              <div>
                <div className="flex items-center gap-2">
                  <h2 className="text-sm font-bold text-slate-900">{detail.title}</h2>
                  <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs font-semibold text-slate-700">
                    v{detail.latest_version_no}
                  </span>
                  <span className={`rounded-full px-2.5 py-0.5 text-xs font-semibold ${(STATUS_BADGE[detail.status] || STATUS_BADGE.reviewing).cls}`}>
                    {(STATUS_BADGE[detail.status] || { label: detail.status }).label}
                  </span>
                </div>
                <div className="mt-0.5 text-xs text-slate-500">
                  我方：<b>{detail.our_entity_name}</b>（{DIRECTION_LABEL[detail.direction]}） · 相对方：{detail.counterparty_name}
                </div>
              </div>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  onClick={() => handleExport('docx')}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50"
                >
                  <Download className="h-3.5 w-3.5" /> 导出 Word 批注
                </button>

                {detail.status !== 'approved_pre_seal' && (
                  <button
                    onClick={() => {
                      setRevisionFiles([])
                      setShowRevisionModal(true)
                    }}
                    className="inline-flex items-center gap-1 rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-600"
                  >
                    <Upload className="h-3.5 w-3.5" /> 上传修订版 v{detail.latest_version_no + 1} 并比对
                  </button>
                )}

                {detail.status === 'approved_pre_seal' ? (
                  <span className="inline-flex items-center gap-1 rounded-lg bg-emerald-50 px-3 py-1.5 text-xs font-bold text-emerald-700 border border-emerald-200">
                    <CheckCircle2 className="h-4 w-4" /> 已锁定待盖章终稿
                  </span>
                ) : (
                  <button
                    disabled={!detail.can_approve}
                    title={detail.can_approve ? '锁定当前版本为待盖章终稿' : detail.approve_block_reason}
                    onClick={handleApprove}
                    className="inline-flex items-center gap-1 rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-45 disabled:cursor-not-allowed"
                  >
                    <CheckCircle2 className="h-3.5 w-3.5" /> 确认通过审批
                  </button>
                )}
              </div>
            </div>

            {/* Contextual Banners */}
            <div className="space-y-2 px-5 pt-3">
              {!detail.llm_used && detail.llm_notice && (
                <div className="flex items-center justify-between rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-800">
                  <span>⚠️ {detail.llm_notice}</span>
                  <button onClick={onGoSettings} className="font-bold underline ml-3 shrink-0">
                    去配置大模型
                  </button>
                </div>
              )}

              {detail.possible_parent_reviews.length > 0 && (
                <div className="flex items-center justify-between rounded-lg border border-indigo-200 bg-indigo-50 px-3.5 py-2 text-xs text-indigo-800">
                  <span>
                    💡 检测到本文件与待修改合同 <b>《{detail.possible_parent_reviews[0].title}》</b> 相似度达{' '}
                    {Math.round(detail.possible_parent_reviews[0].similarity * 100)}%，如需作为其修订版比对，可切换至原合同点击「上传修订版」。
                  </span>
                  <button
                    onClick={() => selectContract(detail.possible_parent_reviews[0].contract_id)}
                    className="font-bold underline ml-3 shrink-0"
                  >
                    跳转原合同
                  </button>
                </div>
              )}

              {detail.status === 'pending_revision' && (
                <div className="rounded-lg border border-amber-200 bg-amber-50 px-3.5 py-2 text-xs text-amber-900">
                  📌 <b>当前 v{detail.latest_version_no} 文本快照已锁定：</b>你已标记风险项为「去修改」。请在线下 Word/WPS 修改完毕后点击右上角{' '}
                  <b>「上传修订版 v{detail.latest_version_no + 1} 并比对」</b>，系统将自动对比前后变化并复核旧风险。
                </div>
              )}
            </div>

            {/* Split Pane: Clauses / Diff + Risks */}
            <div className="grid flex-1 grid-cols-1 gap-4 overflow-hidden p-5 lg:grid-cols-12">
              {/* Left Document / Diff Pane */}
              <div className="flex flex-col overflow-hidden lg:col-span-6">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-bold text-slate-600">
                    {viewMode === 'diff' && detail.latest_diff
                      ? `v${detail.latest_diff.source_version_no} → v${detail.latest_diff.target_version_no} 修订比对（变更 ${detail.latest_diff.changed_clause_count} 条）`
                      : `合同条款全文（共 ${detail.clauses.length} 段，点击右侧风险定位）`}
                  </span>
                  {detail.latest_diff && (
                    <div className="flex rounded-md border border-slate-200 text-[11px] overflow-hidden">
                      <button
                        onClick={() => setViewMode('diff')}
                        className={`px-2 py-0.5 font-semibold inline-flex items-center gap-1 ${
                          viewMode === 'diff' ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600'
                        }`}
                      >
                        <GitCompare className="h-3 w-3" /> 修订比对
                      </button>
                      <button
                        onClick={() => setViewMode('clauses')}
                        className={`px-2 py-0.5 font-semibold ${
                          viewMode === 'clauses' ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600'
                        }`}
                      >
                        纯正文
                      </button>
                    </div>
                  )}
                </div>

                <div className="flex-1 overflow-y-auto rounded-lg border border-slate-200 bg-slate-50/50 p-4 space-y-2.5 text-xs leading-relaxed">
                  {viewMode === 'diff' && detail.latest_diff
                    ? detail.latest_diff.items.map((item) => (
                        <div
                          key={item.clause_id}
                          id={`rev-clause-${item.clause_id}`}
                          className={`rounded-lg border p-3 ${
                            item.status === 'modified'
                              ? 'border-amber-200 bg-white border-l-4 border-l-amber-500'
                              : item.status === 'added'
                              ? 'border-emerald-200 bg-emerald-50/40 border-l-4 border-l-emerald-500'
                              : item.status === 'removed'
                              ? 'border-rose-200 bg-rose-50/40 border-l-4 border-l-rose-500'
                              : 'border-slate-200 bg-white/80'
                          } ${focusedClause === item.clause_id ? 'ring-2 ring-indigo-500' : ''}`}
                        >
                          <div className="mb-1 flex items-center justify-between font-bold text-slate-800">
                            <span>{item.ref}</span>
                            {item.status !== 'equal' && (
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10px] text-slate-600">
                                {item.status === 'modified' ? '已修改' : item.status === 'added' ? '新增' : '已删除'}
                              </span>
                            )}
                          </div>
                          <div className="whitespace-pre-wrap">
                            {item.segments.map((seg, i) =>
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
                      ))
                    : detail.clauses.map((cl) => {
                        const relRisks = detail.risks.filter((r) => r.clause_id === cl.clause_id)
                        const hasHigh = relRisks.some((r) => r.severity === 'high' && r.user_action !== 'ignore' && r.user_action !== 'resolved')
                        const hasMed = relRisks.some((r) => r.severity === 'medium' && r.user_action !== 'ignore' && r.user_action !== 'resolved')
                        const allResolved = relRisks.length > 0 && relRisks.every((r) => r.user_action === 'resolved')
                        return (
                          <div
                            key={cl.clause_id}
                            id={`rev-clause-${cl.clause_id}`}
                            className={`rounded-lg border p-3 transition ${
                              allResolved
                                ? 'border-emerald-200 bg-emerald-50/50 border-l-4 border-l-emerald-500'
                                : hasHigh
                                ? 'border-rose-200 bg-rose-50/50 border-l-4 border-l-rose-500'
                                : hasMed
                                ? 'border-amber-200 bg-amber-50/50 border-l-4 border-l-amber-500'
                                : 'border-slate-200 bg-white'
                            } ${focusedClause === cl.clause_id ? 'ring-2 ring-indigo-500' : ''}`}
                          >
                            <div className="mb-1 font-bold text-slate-800">{cl.ref}</div>
                            <div className="whitespace-pre-wrap text-slate-700">{cl.text}</div>
                          </div>
                        )
                      })}
                </div>
              </div>

              {/* Right Risks List */}
              <div className="flex flex-col overflow-hidden lg:col-span-6">
                <div className="mb-2 flex items-center justify-between">
                  <span className="text-xs font-bold text-slate-600">
                    风险清单与逐条处置（共 {detail.risks.length} 条）
                  </span>
                  {!detail.can_approve && detail.status !== 'approved_pre_seal' && (
                    <span className="text-[11px] font-medium text-amber-700">{detail.approve_block_reason}</span>
                  )}
                </div>

                <div className="flex-1 overflow-y-auto space-y-2.5 pr-1">
                  {detail.risks.length === 0 ? (
                    <div className="rounded-lg border border-emerald-200 bg-emerald-50 p-6 text-center text-xs text-emerald-800">
                      ✅ 未检出高危或中危条款风险，可直接点击右上角「确认通过审批」。
                    </div>
                  ) : (
                    detail.risks.map((r) => {
                      const sevCls =
                        r.severity === 'high'
                          ? 'border-l-rose-500'
                          : r.severity === 'medium'
                          ? 'border-l-amber-500'
                          : 'border-l-sky-500'
                      const cardBg =
                        r.user_action === 'resolved'
                          ? 'bg-emerald-50/40 border-l-emerald-500'
                          : r.user_action === 'ignore'
                          ? 'bg-slate-50 opacity-80 border-l-slate-400'
                          : `bg-white ${sevCls}`
                      return (
                        <div
                          key={r.id}
                          onClick={() => r.clause_id && focusClause(r.clause_id)}
                          className={`cursor-pointer rounded-lg border border-slate-200 border-l-4 p-3.5 shadow-sm transition hover:shadow ${cardBg}`}
                        >
                          <div className="mb-1.5 flex items-center justify-between gap-2">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span
                                className={`rounded-full px-2 py-0.5 text-[10.5px] font-bold ${
                                  r.severity === 'high'
                                    ? 'bg-rose-100 text-rose-700'
                                    : r.severity === 'medium'
                                    ? 'bg-amber-100 text-amber-700'
                                    : 'bg-sky-100 text-sky-700'
                                }`}
                              >
                                {r.severity === 'high' ? '高危' : r.severity === 'medium' ? '中危' : '低危'}
                              </span>
                              <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10.5px] font-semibold text-slate-600">
                                {r.source === 'rule_engine' ? `规则 ${r.rule_code}` : 'LLM 审查'}
                              </span>
                              <span className="text-xs font-bold text-slate-800">{r.clause_ref || '全文'}</span>
                            </div>

                            <span
                              className={`rounded-full px-2 py-0.5 text-[10.5px] font-semibold ${
                                r.user_action === 'resolved'
                                  ? 'bg-emerald-100 text-emerald-700'
                                  : r.user_action === 'modify'
                                  ? 'bg-amber-100 text-amber-800'
                                  : r.user_action === 'ignore'
                                  ? 'bg-slate-200 text-slate-600'
                                  : 'bg-indigo-100 text-indigo-700'
                              }`}
                            >
                              {r.user_action === 'resolved'
                                ? '✅ v' + detail.latest_version_no + ' 已解决'
                                : r.user_action === 'modify'
                                ? '需修改'
                                : r.user_action === 'ignore'
                                ? '已忽略'
                                : '待处置'}
                            </span>
                          </div>

                          {r.original_excerpt && (
                            <div className="mb-1.5 rounded bg-slate-100/80 px-2.5 py-1 text-[11.5px] text-slate-600">
                              原文：{r.original_excerpt}
                            </div>
                          )}

                          <div className="mb-1.5 text-xs text-slate-800">
                            <b>风险：</b>
                            {r.risk_desc}
                          </div>

                          <div className="mb-2 flex items-start justify-between gap-2 rounded bg-blue-50/80 px-2.5 py-1.5 text-xs text-blue-900">
                            <span>
                              <b>建议：</b>
                              {r.suggestion}
                            </span>
                            <button
                              onClick={(e) => {
                                e.stopPropagation()
                                navigator.clipboard?.writeText(r.suggestion)
                                onNotify('已复制修改建议到剪贴板')
                              }}
                              title="复制建议"
                              className="shrink-0 text-blue-600 hover:text-blue-800"
                            >
                              <Copy className="h-3.5 w-3.5" />
                            </button>
                          </div>

                          {r.user_action === 'ignore' && r.ignore_reason && (
                            <div className="mb-2 text-[11.5px] text-slate-500">忽略备注：{r.ignore_reason}</div>
                          )}

                          {detail.status !== 'approved_pre_seal' && r.user_action !== 'resolved' && (
                            <div className="space-y-2" onClick={(e) => e.stopPropagation()}>
                              <div className="flex items-center gap-2">
                                <button
                                  onClick={() => handleRiskAction(r.id, r.user_action === 'modify' ? 'pending' : 'modify')}
                                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-semibold border ${
                                    r.user_action === 'modify'
                                      ? 'bg-amber-500 text-white border-amber-500'
                                      : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
                                  }`}
                                >
                                  <Edit3 className="h-3 w-3" /> {r.user_action === 'modify' ? '已标去修改' : '去修改（锁快照）'}
                                </button>
                                <button
                                  onClick={() => {
                                    setIgnoringRiskId(r.id)
                                    setIgnoreReasonInput(r.ignore_reason || '')
                                  }}
                                  className={`inline-flex items-center gap-1 rounded-md px-2.5 py-1 text-xs font-semibold border ${
                                    r.user_action === 'ignore'
                                      ? 'bg-slate-700 text-white border-slate-700'
                                      : 'bg-white text-slate-700 border-slate-300 hover:bg-slate-50'
                                  }`}
                                >
                                  <SkipForward className="h-3 w-3" /> 忽略风险
                                </button>
                              </div>

                              {ignoringRiskId === r.id && (
                                <div className="flex gap-1.5 pt-1">
                                  <input
                                    value={ignoreReasonInput}
                                    onChange={(e) => setIgnoreReasonInput(e.target.value)}
                                    placeholder="可选填写忽略备注（如：老板已特批接受）"
                                    className="flex-1 rounded border border-slate-300 px-2 py-1 text-xs"
                                  />
                                  <button
                                    onClick={() => handleRiskAction(r.id, 'ignore', ignoreReasonInput)}
                                    className="rounded bg-slate-800 px-2.5 py-1 text-xs font-semibold text-white"
                                  >
                                    确认忽略
                                  </button>
                                </div>
                              )}
                            </div>
                          )}
                        </div>
                      )
                    })
                  )}
                </div>
              </div>
            </div>
          </>
        )}
      </div>

      {/* Upload New Pre-Seal Contract Modal (Multi-file + Background) */}
      {showUpload && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleUploadNew} className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="flex items-center gap-2 font-bold text-slate-900">
                <AlertTriangle className="h-4 w-4 text-indigo-600" /> 上传待盖章合同（支持多图/多文件 · 后台 AI 审查）
              </div>
              <button type="button" onClick={() => setShowUpload(false)} className="text-slate-400 hover:text-slate-600">
                ✕
              </button>
            </div>

            <div>
              <label className="mb-1.5 block text-xs font-semibold text-slate-600">合同文件（可一次上传多张扫描图片或 Word/PDF）*</label>
              <MultiFilePicker files={uploadFiles} onChange={setUploadFiles} compact />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">我方签约主体</label>
                <select
                  value={uploadEntity}
                  onChange={(e) => setUploadEntity(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs"
                >
                  {entities.map((ent) => (
                    <option key={ent.id} value={String(ent.id)}>
                      {ent.name}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">我方立场（收付方向）</label>
                <select
                  value={uploadDir}
                  onChange={(e) => setUploadDir(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-2.5 py-2 text-xs"
                >
                  <option value="payable">付款方 / 采购合同</option>
                  <option value="receivable">收款方 / 销售合同</option>
                  <option value="bilateral">双向合作</option>
                  <option value="non_financial">无金额协议（NDA等）</option>
                </select>
              </div>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">合同标题备注（留空自动识别）</label>
              <input
                value={uploadTitle}
                onChange={(e) => setUploadTitle(e.target.value)}
                placeholder="可选，留空由系统自动提取"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-xs"
              />
            </div>

            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowUpload(false)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={uploading || uploadFiles.length === 0}
                className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-50"
              >
                {uploading && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                {uploading ? '提交中...' : `提交后台 AI 审查（${uploadFiles.length} 个文件）`}
              </button>
            </div>
          </form>
        </div>
      )}

      {/* Upload Revision Modal (Multi-file + Background) */}
      {showRevisionModal && detail && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4">
          <form onSubmit={handleUploadRevisionSubmit} className="w-full max-w-lg rounded-2xl bg-white p-6 shadow-xl space-y-4">
            <div className="flex items-center justify-between border-b border-slate-100 pb-3">
              <div className="font-bold text-slate-900 text-sm">
                上传修订版 v{detail.latest_version_no + 1}：《{detail.title}》
              </div>
              <button type="button" onClick={() => setShowRevisionModal(false)} className="text-slate-400 hover:text-slate-600">
                ✕
              </button>
            </div>
            <MultiFilePicker
              files={revisionFiles}
              onChange={setRevisionFiles}
              compact
              hint="可上传修改后的新版 Word/PDF，或多张连续扫描页图片，后台将自动比对并复核旧风险"
            />
            <div className="flex justify-end gap-2 pt-2">
              <button
                type="button"
                onClick={() => setShowRevisionModal(false)}
                className="rounded-lg border border-slate-300 px-4 py-2 text-xs font-semibold text-slate-700"
              >
                取消
              </button>
              <button
                type="submit"
                disabled={revising || revisionFiles.length === 0}
                className="inline-flex items-center gap-1.5 rounded-lg bg-amber-500 px-4 py-2 text-xs font-semibold text-white hover:bg-amber-600 disabled:opacity-50"
              >
                {revising && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                提交后台比对与复核（{revisionFiles.length} 个文件）
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  )
}
