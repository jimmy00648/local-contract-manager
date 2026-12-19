import React, { useEffect, useState } from 'react'
import { ArrowRight, Bell, CreditCard, FileCheck2, Landmark, ShieldCheck } from 'lucide-react'
import { api, type DashboardSummary } from '../api/client'

interface DashboardPageProps {
  selectedEntityId: string
  onNavigate: (nav: 'review' | 'archive' | 'finance' | 'reports') => void
  onOpenReviewContract?: (contractId: number) => void
  onOpenArchiveContract?: (contractId: number) => void
  onOpenFinanceTarget?: (target: { tab: 'payment' | 'receipt'; contractId: number; scheduleId?: number | null }) => void
  onOpenReportContract?: (keyword: string) => void
  onNotify: (msg: string) => void
}

function fmtCents(c: number): string {
  return '¥' + (c / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export const DashboardPage: React.FC<DashboardPageProps> = ({
  selectedEntityId,
  onNavigate,
  onOpenReviewContract,
  onOpenArchiveContract,
  onOpenFinanceTarget,
  onOpenReportContract,
  onNotify,
}) => {
  const [data, setData] = useState<DashboardSummary | null>(null)

  useEffect(() => {
    api
      .getDashboardSummary(selectedEntityId)
      .then(setData)
      .catch((err) => onNotify(`加载工作台失败：${err.message}`))
  }, [selectedEntityId])

  if (!data) {
    return <div className="py-16 text-center text-sm text-slate-400">正在加载工作台数据...</div>
  }

  return (
    <div className="space-y-5">
      {/* 4 KPI Cards */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>履约中合同生效总额</span>
            <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-semibold text-indigo-700">
              {data.active_contract_count} 份主合同
            </span>
          </div>
          <div className="tabular-num font-mono text-2xl font-extrabold text-slate-900">
            {fmtCents(data.active_effective_total_cents)}
          </div>
          <div className="mt-1.5 text-[11.5px] text-slate-400">已自动合并所有归档补充协议变更额</div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>采购合同应付余额</span>
            <span className="rounded-full bg-rose-50 px-2 py-0.5 font-semibold text-rose-700">支出防线</span>
          </div>
          <div className="tabular-num font-mono text-2xl font-extrabold text-rose-600">
            {fmtCents(data.payable_remaining_cents)}
          </div>
          <div className="mt-1.5 text-[11.5px] text-slate-400">
            在途待打款申请：{fmtCents(data.inflight_payable_cents)}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>销售合同应收余额</span>
            <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700">回款追踪</span>
          </div>
          <div className="tabular-num font-mono text-2xl font-extrabold text-emerald-600">
            {fmtCents(data.receivable_remaining_cents)}
          </div>
          <div className="mt-1.5 text-[11.5px] text-slate-400">
            已累计核销收款：{fmtCents(data.received_total_cents)}
            {(data.unallocated_receipt_total_cents || 0) > 0 && (
              <span className="ml-1.5 text-amber-600 font-medium">
                （含未分配回款 {fmtCents(data.unallocated_receipt_total_cents || 0)}）
              </span>
            )}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-1.5 flex items-center justify-between text-xs text-slate-500">
            <span>盖章前审批队列</span>
            <span className="rounded-full bg-amber-50 px-2 py-0.5 font-semibold text-amber-700">用印前置</span>
          </div>
          <div className="tabular-num font-mono text-2xl font-extrabold text-slate-900">
            {data.pending_review_count} <span className="text-sm font-normal text-slate-500">份待处理</span>
          </div>
          <div className="mt-1.5 text-[11.5px] text-slate-400">已通过待盖章：{data.approved_pre_seal_count} 份</div>
        </div>
      </div>

      {/* Quick actions + Risk Defense Summary */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <h3 className="mb-3 text-sm font-bold text-slate-900">⚡ 快捷工作流入口</h3>
          <div className="flex flex-wrap gap-2.5">
            <button
              onClick={() => onNavigate('review')}
              className="inline-flex items-center gap-1.5 rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-indigo-700"
            >
              <FileCheck2 className="h-4 w-4" /> 上传待审合同
            </button>
            <button
              onClick={() => onNavigate('archive')}
              className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-700"
            >
              <Landmark className="h-4 w-4" /> 盖章件比对归档
            </button>
            <button
              onClick={() => onNavigate('finance')}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              <CreditCard className="h-4 w-4" /> 扫描录入付款单
            </button>
            <button
              onClick={() => onNavigate('reports')}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3.5 py-2 text-xs font-semibold text-slate-700 hover:bg-slate-50"
            >
              查看台账与导出 Excel <ArrowRight className="h-3.5 w-3.5" />
            </button>
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="mb-3 flex items-center justify-between">
            <h3 className="flex items-center gap-2 text-sm font-bold text-slate-900">
              <ShieldCheck className="h-4 w-4 text-emerald-600" /> AI 财务与法务风控防线统计
            </h3>
            <span className="rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">实时生效</span>
          </div>
          <div className="grid grid-cols-3 gap-3 text-center">
            <div className="rounded-lg bg-slate-50 p-2.5">
              <div className="text-[11px] text-slate-500">识别高危条款</div>
              <div className="tabular-num font-mono text-lg font-extrabold text-slate-900">
                {data.high_risk_identified_count}
              </div>
            </div>
            <div className="rounded-lg bg-rose-50/70 p-2.5">
              <div className="text-[11px] text-rose-700">盖章差异拦截/强存</div>
              <div className="tabular-num font-mono text-lg font-extrabold text-rose-600">{data.tamper_blocked_count}</div>
            </div>
            <div className="rounded-lg bg-amber-50/70 p-2.5">
              <div className="text-[11px] text-amber-800">付款风控触发</div>
              <div className="tabular-num font-mono text-lg font-extrabold text-amber-700">{data.payment_alert_count}</div>
            </div>
          </div>
        </div>
      </div>

      {/* Upcoming 30-day Alerts + Pending Reviews */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-12">
        <div className="rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-7 overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
            <span className="flex items-center gap-2 text-sm font-bold text-slate-900">
              <Bell className="h-4 w-4 text-amber-500" /> 未来 30 天到期与收付款节点预警
            </span>
            <span className="rounded-full bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-700">
              {data.upcoming_alerts.length} 项
            </span>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="px-4 py-2.5">预警类型</th>
                  <th className="px-4 py-2.5">关联合同 / 客商</th>
                  <th className="px-4 py-2.5">节点日期</th>
                  <th className="px-4 py-2.5">剩余金额 / 说明</th>
                  <th className="px-4 py-2.5 text-right">快捷办理</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {data.upcoming_alerts.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-10 text-center text-slate-400">
                      未来 30 天内暂无临近到期合同或待收付款节点。
                    </td>
                  </tr>
                ) : (
                  data.upcoming_alerts.map((a, i) => {
                    const isExpiry = a.alert_type === 'contract_expiry'
                    const isRec = a.direction === 'receivable' || a.alert_type === 'receivable_due'
                    return (
                      <tr key={i} className="hover:bg-slate-50">
                        <td className="px-4 py-2.5">
                          <span
                            className={`rounded-full px-2 py-0.5 font-semibold ${
                              a.severity === 'rose'
                                ? 'bg-rose-100 text-rose-700'
                                : a.severity === 'emerald'
                                ? 'bg-emerald-100 text-emerald-700'
                                : 'bg-amber-100 text-amber-800'
                            }`}
                          >
                            {a.badge_label}
                          </span>
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="font-bold text-slate-900">{a.contract_title}</div>
                          <div className="text-[11px] text-slate-400">{a.counterparty_name}</div>
                        </td>
                        <td className="px-4 py-2.5 font-mono">{a.due_date}</td>
                        <td className="px-4 py-2.5">
                          {a.amount_cents !== null && (
                            <div className="font-mono font-bold text-slate-900">{fmtCents(a.amount_cents)}</div>
                          )}
                          <div className="text-[11px] text-slate-500">{a.description}</div>
                        </td>
                        <td className="px-4 py-2.5 text-right">
                          {isExpiry ? (
                            <button
                              onClick={() =>
                                onOpenReportContract ? onOpenReportContract(a.contract_title) : onNavigate('reports')
                              }
                              className="rounded-md border border-slate-300 px-2.5 py-1 text-[11px] font-semibold text-slate-700 hover:bg-slate-50"
                            >
                              查台账
                            </button>
                          ) : (
                            <button
                              onClick={() =>
                                onOpenFinanceTarget
                                  ? onOpenFinanceTarget({
                                      tab: isRec ? 'receipt' : 'payment',
                                      contractId: a.contract_id,
                                      scheduleId: a.schedule_id ?? null,
                                    })
                                  : onNavigate('finance')
                              }
                              className={`rounded-md px-2.5 py-1 text-[11px] font-semibold text-white ${
                                isRec ? 'bg-emerald-600 hover:bg-emerald-700' : 'bg-indigo-600 hover:bg-indigo-700'
                              }`}
                            >
                              {isRec ? '去收款' : '去付款'}
                            </button>
                          )}
                        </td>
                      </tr>
                    )
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white shadow-sm lg:col-span-5 overflow-hidden">
          <div className="border-b border-slate-200 px-5 py-3.5 text-sm font-bold text-slate-900">
            📌 盖章前审批最新进度
          </div>
          <div className="divide-y divide-slate-100 px-5">
            {data.pending_reviews.length === 0 ? (
              <div className="py-10 text-center text-xs text-slate-400">当前无待审合同，点击「上传待审合同」开始。</div>
            ) : (
              data.pending_reviews.map((r) => (
                <div key={r.id} className="flex items-center justify-between py-3 text-xs">
                  <div>
                    <div className="font-bold text-slate-900">{r.title}</div>
                    <div className="text-[11px] text-slate-400">#{r.id} · 更新于 {r.updated_at.slice(0, 10)}</div>
                  </div>
                  <button
                    onClick={() => {
                      if (r.status === 'approved_pre_seal') {
                        if (onOpenArchiveContract) onOpenArchiveContract(r.id)
                        else onNavigate('archive')
                      } else {
                        if (onOpenReviewContract) onOpenReviewContract(r.id)
                        else onNavigate('review')
                      }
                    }}
                    className="rounded-md border border-slate-300 px-2.5 py-1 font-semibold text-slate-700 hover:bg-slate-50"
                  >
                    {r.status === 'approved_pre_seal' ? '去归档' : '去审批'}
                  </button>
                </div>
              ))
            )}
          </div>
        </div>
      </div>
    </div>
  )
}
