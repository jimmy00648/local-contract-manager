import React, { useEffect, useState } from 'react'
import { Building2, Download, FileSpreadsheet, FileText, Repeat } from 'lucide-react'
import {
  api,
  type CashflowLedgerRow,
  type ContractLedgerRow,
  type CounterpartyLedgerRow,
} from '../api/client'

interface ReportsPageProps {
  selectedEntityId: string
  onNotify: (msg: string) => void
  initialKeyword?: string | null
  onConsumeInitialKeyword?: () => void
}

function fmtCents(c: number): string {
  return '¥' + (c / 100).toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })
}

export const ReportsPage: React.FC<ReportsPageProps> = ({
  selectedEntityId,
  onNotify,
  initialKeyword,
  onConsumeInitialKeyword,
}) => {
  const [ledger, setLedger] = useState<'contracts' | 'cashflow' | 'counterparties'>('contracts')
  const [keyword, setKeyword] = useState('')
  const [direction, setDirection] = useState('ALL')
  const [cpRole, setCpRole] = useState('all')
  const [onlyAlerts, setOnlyAlerts] = useState(false)

  useEffect(() => {
    if (!initialKeyword) return
    setLedger('contracts')
    setKeyword(initialKeyword)
    onConsumeInitialKeyword?.()
  }, [initialKeyword])

  const [contractRows, setContractRows] = useState<ContractLedgerRow[]>([])
  const [cashflowRows, setCashflowRows] = useState<CashflowLedgerRow[]>([])
  const [cpRows, setCpRows] = useState<CounterpartyLedgerRow[]>([])

  const loadData = async () => {
    try {
      if (ledger === 'contracts') {
        setContractRows(await api.getContractLedger({ our_entity_id: selectedEntityId, direction, keyword }))
      } else if (ledger === 'cashflow') {
        setCashflowRows(await api.getCashflowLedger({ our_entity_id: selectedEntityId, only_alerts: onlyAlerts, keyword }))
      } else {
        setCpRows(await api.getCounterpartyLedger({ role: cpRole, our_entity_id: selectedEntityId, keyword }))
      }
    } catch (err: unknown) {
      onNotify(`加载台账失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  useEffect(() => {
    loadData()
  }, [ledger, selectedEntityId, direction, cpRole, onlyAlerts, keyword])

  const currentRowCount =
    ledger === 'contracts'
      ? contractRows.length
      : ledger === 'cashflow'
      ? cashflowRows.length
      : cpRows.length

  const handleExport = async () => {
    try {
      await api.exportLedgerExcel(ledger, {
        our_entity_id: selectedEntityId,
        direction: ledger === 'contracts' ? direction : undefined,
        role: ledger === 'counterparties' ? cpRole : undefined,
        only_alerts: ledger === 'cashflow' ? onlyAlerts : undefined,
        keyword,
      })
      onNotify(`📥 已按当前筛选导出 ${currentRowCount} 条台账记录（.xlsx）`)
    } catch (err: unknown) {
      onNotify(`导出失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex gap-2">
          {[
            { id: 'contracts', label: '合同台账', icon: FileText },
            { id: 'cashflow', label: '收付款台账', icon: Repeat },
            { id: 'counterparties', label: '客户 / 供应商台账', icon: Building2 },
          ].map((t) => {
            const Icon = t.icon
            const active = ledger === t.id
            return (
              <button
                key={t.id}
                onClick={() => setLedger(t.id as typeof ledger)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3.5 py-2 text-sm font-semibold ${
                  active ? 'bg-indigo-600 text-white' : 'bg-white text-slate-600 border border-slate-200 hover:bg-slate-50'
                }`}
              >
                <Icon className="h-4 w-4" /> {t.label}
              </button>
            )
          })}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            placeholder="搜索合同号 / 名称 / 客商..."
            className="w-52 rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
          />
          {ledger === 'contracts' && (
            <select
              value={direction}
              onChange={(e) => setDirection(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="ALL">全部方向</option>
              <option value="payable">仅付款合同</option>
              <option value="receivable">仅收款合同</option>
            </select>
          )}
          {ledger === 'cashflow' && (
            <label className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700">
              <input type="checkbox" checked={onlyAlerts} onChange={(e) => setOnlyAlerts(e.target.checked)} />
              仅看风控异常单
            </label>
          )}
          {ledger === 'counterparties' && (
            <select
              value={cpRole}
              onChange={(e) => setCpRole(e.target.value)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs"
            >
              <option value="all">全部客商</option>
              <option value="vendor">仅供应商</option>
              <option value="customer">仅客户</option>
              <option value="both">既是客户又是供应商</option>
            </select>
          )}
          <button
            onClick={handleExport}
            className="inline-flex items-center gap-1.5 rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700"
          >
            <FileSpreadsheet className="h-4 w-4" /> 导出当前筛选（共 {currentRowCount} 条）.xlsx
          </button>
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="overflow-x-auto">
          {ledger === 'contracts' && (
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="px-4 py-2.5">合同编号 / 名称</th>
                  <th className="px-4 py-2.5">方向 / 特性</th>
                  <th className="px-4 py-2.5">相对方</th>
                  <th className="px-4 py-2.5">生效总额</th>
                  <th className="px-4 py-2.5">已付 / 已收</th>
                  <th className="px-4 py-2.5">未结余额与进度</th>
                  <th className="px-4 py-2.5">合规留痕</th>
                  <th className="px-4 py-2.5 text-right">原件</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {contractRows.length === 0 ? (
                  <tr>
                    <td colSpan={8} className="px-4 py-10 text-center text-slate-400">
                      暂无已归档合同台账数据。
                    </td>
                  </tr>
                ) : (
                  contractRows.map((r) => (
                    <tr key={r.id} className="hover:bg-slate-50">
                      <td className="px-4 py-3">
                        <div className="font-bold text-slate-900">{r.title}</div>
                        <div className="font-mono text-[11px] text-slate-400">
                          {r.contract_no || `#${r.id}`} · {r.effective_date || '—'} ~ {r.expiry_date || '—'}
                        </div>
                      </td>
                      <td className="px-4 py-3 space-x-1">
                        <span
                          className={`rounded-full px-2 py-0.5 font-semibold ${
                            r.direction === 'payable'
                              ? 'bg-rose-50 text-rose-700'
                              : r.direction === 'receivable'
                              ? 'bg-emerald-50 text-emerald-700'
                              : 'bg-slate-100 text-slate-600'
                          }`}
                        >
                          {r.direction === 'payable' ? '付款' : r.direction === 'receivable' ? '收款' : r.direction}
                        </span>
                        {r.supplement_count > 0 && (
                          <span className="rounded-full bg-amber-50 px-2 py-0.5 font-semibold text-amber-700">
                            +{r.supplement_count}补充
                          </span>
                        )}
                        {r.is_multiparty && (
                          <span className="rounded-full bg-indigo-50 px-2 py-0.5 font-semibold text-indigo-700">多方</span>
                        )}
                        {r.pricing_mode === 'framework_open' && (
                          <span className="rounded-full bg-sky-50 px-2 py-0.5 font-semibold text-sky-700">框架</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-slate-700 max-w-[180px]">{r.counterparty_names || '—'}</td>
                      <td className="px-4 py-3 font-mono font-bold text-slate-900">
                        {r.pricing_mode === 'framework_open' ? '无固定总额' : fmtCents(r.effective_amount_cents)}
                      </td>
                      <td className="px-4 py-3 font-mono">
                        <div>{fmtCents(r.executed_cents)}</div>
                        {(r.unallocated_receipt_cents || 0) > 0 && (
                          <div className="text-[10.5px] text-amber-700">
                            含未分配回款 {fmtCents(r.unallocated_receipt_cents || 0)}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {r.remaining_cents === null ? (
                          <span className="text-slate-400">按次统计</span>
                        ) : (
                          <div>
                            <div className="font-mono font-semibold">{fmtCents(r.remaining_cents)}</div>
                            <div className="mt-1 flex items-center gap-1.5">
                              <div className="h-1.5 w-20 overflow-hidden rounded-full bg-slate-200">
                                <div
                                  className={`h-full rounded-full ${r.progress_percent >= 100 ? 'bg-emerald-600' : 'bg-indigo-600'}`}
                                  style={{ width: `${r.progress_percent}%` }}
                                />
                              </div>
                              <span className="font-mono text-[11px] text-slate-500">{r.progress_percent}%</span>
                            </div>
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        {r.archived_with_diff_override ? (
                          <span title={r.diff_override_reason} className="rounded-full bg-rose-100 px-2 py-0.5 font-semibold text-rose-700">
                            盖章差异强存
                          </span>
                        ) : r.has_pre_seal_approval ? (
                          <span className="rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700">审批闭环</span>
                        ) : (
                          <span className="rounded-full bg-slate-100 px-2 py-0.5 font-semibold text-slate-600">无前置直归档</span>
                        )}
                      </td>
                      <td className="px-4 py-3 text-right">
                        {r.archived_version_id && (
                          <a
                            href={`/api/v1/contracts/${r.id}/versions/${r.archived_version_id}/file`}
                            className="inline-flex items-center gap-1 text-indigo-600 hover:underline font-semibold"
                          >
                            <Download className="h-3.5 w-3.5" />
                          </a>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          )}

          {ledger === 'cashflow' && (
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="px-4 py-2.5">类型</th>
                  <th className="px-4 py-2.5">单据号 / 日期</th>
                  <th className="px-4 py-2.5">关联合同</th>
                  <th className="px-4 py-2.5">往来客商</th>
                  <th className="px-4 py-2.5">金额</th>
                  <th className="px-4 py-2.5">状态</th>
                  <th className="px-4 py-2.5">风控 / 备注</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {cashflowRows.length === 0 ? (
                  <tr>
                    <td colSpan={7} className="px-4 py-10 text-center text-slate-400">
                      暂无收付款台账流水。
                    </td>
                  </tr>
                ) : (
                  cashflowRows.map((r) => (
                    <tr key={`${r.record_type}-${r.record_id}`} className="hover:bg-slate-50">
                      <td className="px-4 py-3">
                        <span
                          className={`rounded-full px-2 py-0.5 font-semibold ${
                            r.record_type === 'payment' ? 'bg-rose-50 text-rose-700' : 'bg-emerald-50 text-emerald-700'
                          }`}
                        >
                          {r.record_type === 'payment' ? '付款' : '收款'}
                        </span>
                      </td>
                      <td className="px-4 py-3 font-mono">
                        <div className="font-bold">{r.doc_no}</div>
                        <div className="text-[11px] text-slate-400">{r.biz_date}</div>
                      </td>
                      <td className="px-4 py-3">{r.contract_title}</td>
                      <td className="px-4 py-3">{r.counterparty_name}</td>
                      <td
                        className={`px-4 py-3 font-mono font-bold ${
                          r.record_type === 'payment' ? 'text-rose-600' : 'text-emerald-600'
                        }`}
                      >
                        {r.record_type === 'payment' ? '-' : '+'}
                        {fmtCents(r.amount_cents)}
                      </td>
                      <td className="px-4 py-3">{r.status}</td>
                      <td className="px-4 py-3">
                        {r.has_risk_alert ? (
                          <span className="text-rose-600 font-semibold">⚠️ {r.override_reason}</span>
                        ) : (
                          <span className="text-slate-500">{r.note || '正常'}</span>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          )}

          {ledger === 'counterparties' && (
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-50 text-slate-500 border-b border-slate-200">
                <tr>
                  <th className="px-4 py-2.5">客商企业名称</th>
                  <th className="px-4 py-2.5">身份标签</th>
                  <th className="px-4 py-2.5">签约数</th>
                  <th className="px-4 py-2.5">采购应付（总额 / 已付 / 余额）</th>
                  <th className="px-4 py-2.5">销售应收（总额 / 已收 / 余额）</th>
                  <th className="px-4 py-2.5">约定账号 / 异常数</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {cpRows.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="px-4 py-10 text-center text-slate-400">
                      暂无客商台账数据（归档合同后自动归一化生成）。
                    </td>
                  </tr>
                ) : (
                  cpRows.map((m) => (
                    <tr key={m.counterparty_id} className="hover:bg-slate-50">
                      <td className="px-4 py-3 font-bold text-slate-900">
                        <div>{m.name}</div>
                        {m.needs_allocation_review && (
                          <span
                            title={m.allocation_note}
                            className="mt-1 inline-block rounded-full bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-800"
                          >
                            ⚠️ 待核对（多方分配规则缺失）
                          </span>
                        )}
                      </td>
                      <td className="px-4 py-3 space-x-1">
                        {m.roles.map((r) => (
                          <span
                            key={r}
                            className={`rounded-full px-2 py-0.5 font-semibold ${
                              r === 'customer'
                                ? 'bg-emerald-50 text-emerald-700'
                                : r === 'vendor'
                                ? 'bg-amber-50 text-amber-800'
                                : 'bg-slate-100 text-slate-600'
                            }`}
                          >
                            {r === 'customer' ? '客户' : r === 'vendor' ? '供应商' : '非结算参与方'}
                          </span>
                        ))}
                      </td>
                      <td className="px-4 py-3 font-mono">{m.contract_count} 份</td>
                      <td className="px-4 py-3 font-mono">
                        {m.payable_total_cents > 0 || m.paid_cents > 0 ? (
                          <span>
                            {fmtCents(m.payable_total_cents)} / 已付 {fmtCents(m.paid_cents)} /{' '}
                            <b className="text-rose-600">余 {fmtCents(m.payable_remaining_cents)}</b>
                          </span>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3 font-mono">
                        {m.receivable_total_cents > 0 || m.received_cents > 0 ? (
                          <span>
                            {fmtCents(m.receivable_total_cents)} / 已收 {fmtCents(m.received_cents)} /{' '}
                            <b className="text-emerald-600">余 {fmtCents(m.receivable_remaining_cents)}</b>
                          </span>
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <div className="font-mono text-[11px] text-slate-500">{m.default_bank_account || '—'}</div>
                        {m.alert_count > 0 && (
                          <span className="rounded-full bg-rose-50 px-2 py-0.5 text-[11px] font-semibold text-rose-700">
                            异常 {m.alert_count} 次
                          </span>
                        )}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          )}
        </div>
      </div>
    </div>
  )
}
