import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import {
  api,
  type ArchivedContractDetail,
  type ArchivedContractSummary,
  type BackgroundTask,
  type DashboardSummary,
  type ReviewDetail,
} from '../api/client'
import { DashboardPage } from '../pages/DashboardPage'
import { FinancePage } from '../pages/FinancePage'
import { ReportsPage } from '../pages/ReportsPage'
import { ReviewPage } from '../pages/ReviewPage'

describe('契盾前端关键交互与优化回归测试', () => {
  beforeEach(() => {
    vi.restoreAllMocks()
    window.sessionStorage.clear()
  })

  it('工作台：点击待办精确跳转对应合同 ID，预警一键直达付款/收款节点', async () => {
    const summary: DashboardSummary = {
      active_contract_count: 2,
      active_effective_total_cents: 15_000_000,
      payable_remaining_cents: 7_000_000,
      inflight_payable_cents: 0,
      receivable_remaining_cents: 3_000_000,
      received_total_cents: 2_000_000,
      unallocated_receipt_total_cents: 1_000_000,
      pending_review_count: 2,
      approved_pre_seal_count: 1,
      high_risk_identified_count: 1,
      tamper_blocked_count: 0,
      payment_alert_count: 0,
      upcoming_alerts: [
        {
          alert_type: 'payment_due',
          badge_label: '5天后付款',
          severity: 'amber',
          contract_id: 10,
          schedule_id: 21,
          direction: 'payable',
          contract_title: '服务器采购合同',
          counterparty_name: '供应商甲',
          due_date: '2026-12-25',
          days_left: 5,
          amount_cents: 3_000_000,
          description: '首付款（距今 5 天）',
        },
        {
          alert_type: 'receipt_due',
          badge_label: '3天后收款',
          severity: 'indigo',
          contract_id: 11,
          schedule_id: 22,
          direction: 'receivable',
          contract_title: '软件销售合同',
          counterparty_name: '客户乙',
          due_date: '2026-12-23',
          days_left: 3,
          amount_cents: 3_000_000,
          description: '首期到货款（已到账 ¥20,000.00，剩余 ¥30,000.00）',
        },
      ],
      pending_reviews: [
        { id: 7, title: '第七号最新合同', status: 'reviewing', updated_at: '2026-12-19T02:00:00Z' },
        { id: 4, title: '第四号待审合同', status: 'reviewing', updated_at: '2026-12-18T02:00:00Z' },
        { id: 5, title: '第五号待盖章合同', status: 'approved_pre_seal', updated_at: '2026-12-18T01:00:00Z' },
      ],
    }

    vi.spyOn(api, 'getDashboardSummary').mockResolvedValue(summary)

    const onOpenReviewContract = vi.fn()
    const onOpenArchiveContract = vi.fn()
    const onOpenFinanceTarget = vi.fn()
    const onOpenReportContract = vi.fn()

    render(
      <DashboardPage
        selectedEntityId="ALL"
        onNavigate={vi.fn()}
        onOpenReviewContract={onOpenReviewContract}
        onOpenArchiveContract={onOpenArchiveContract}
        onOpenFinanceTarget={onOpenFinanceTarget}
        onOpenReportContract={onOpenReportContract}
        onNotify={vi.fn()}
      />,
    )

    await screen.findByText('第四号待审合同')

    // 点击第 4 号合同的「去审批」，必须传入 contract_id=4 而非最新的 7
    const reviewButtons = screen.getAllByRole('button', { name: '去审批' })
    fireEvent.click(reviewButtons[1])
    expect(onOpenReviewContract).toHaveBeenCalledWith(4)

    // 点击第 5 号合同的「去归档」，传入 contract_id=5
    fireEvent.click(screen.getByRole('button', { name: '去归档' }))
    expect(onOpenArchiveContract).toHaveBeenCalledWith(5)

    // 预警一键办理：付款与收款携带合同 ID 和节点 ID
    fireEvent.click(screen.getByRole('button', { name: '去付款' }))
    expect(onOpenFinanceTarget).toHaveBeenCalledWith({ tab: 'payment', contractId: 10, scheduleId: 21 })

    fireEvent.click(screen.getByRole('button', { name: '去收款' }))
    expect(onOpenFinanceTarget).toHaveBeenCalledWith({ tab: 'receipt', contractId: 11, scheduleId: 22 })
  })

  it('AI 审阅：大模型未执行或部分覆盖时明确展示三阶段状态与黄色警示，不误报直接通过', async () => {
    const offlineDetail: ReviewDetail = {
      contract_id: 4,
      title: '离线仅规则测试合同',
      our_entity_id: 1,
      our_entity_name: '本公司',
      counterparty_name: '测试供应商',
      direction: 'payable',
      status: 'reviewing',
      latest_version_id: 10,
      latest_version_no: 1,
      versions: [],
      clauses: [
        { clause_id: 'c1', ref: '第一条', text: '测试条款一' },
        { clause_id: 'c2', ref: '第二条', text: '测试条款二' },
      ],
      risks: [],
      latest_diff: null,
      can_approve: true,
      approve_block_reason: '',
      llm_used: false,
      llm_notice: '尚未配置大模型 API Key，仅执行本地红线规则',
      review_meta: {
        rule_engine_done: true,
        rule_hit_count: 0,
        llm_status: 'failed',
        total_clauses: 2,
        llm_covered_clauses: 0,
        llm_batch_count: 1,
        llm_failed_batches: [{ batch_index: 1, clause_range: 'c1–c2', error: 'API Key missing' }],
        llm_notice: '尚未配置大模型 API Key，仅执行本地红线规则',
      },
      possible_parent_reviews: [],
    }

    vi.spyOn(api, 'listReviews').mockResolvedValue([
      {
        contract_id: 4,
        title: '离线仅规则测试合同',
        our_entity_id: 1,
        our_entity_name: '本公司',
        counterparty_name: '测试供应商',
        direction: 'payable',
        status: 'reviewing',
        latest_version_no: 1,
        pending_risk_count: 0,
        modify_risk_count: 0,
        ignored_risk_count: 0,
        resolved_risk_count: 0,
        total_risk_count: 0,
        updated_at: '2026-12-19T00:00:00Z',
      },
    ])
    vi.spyOn(api, 'getReviewDetail').mockResolvedValue(offlineDetail)

    render(
      <ReviewPage
        entities={[]}
        selectedEntityId="ALL"
        onNotify={vi.fn()}
        onGoSettings={vi.fn()}
        onTaskSubmitted={vi.fn()}
        openedTask={null}
        onConsumeOpenedTask={vi.fn()}
        focusContractId={4}
        onConsumeFocusContract={vi.fn()}
      />,
    )

    await screen.findByText('1. 红线规则扫描')
    expect(screen.getByText('2. AI 语义审查')).toBeInTheDocument()
    expect(screen.getByText('3. 人工复核处置')).toBeInTheDocument()
    expect(screen.getByText('未执行（仅规则）')).toBeInTheDocument()
    expect(screen.getByText(/本次未执行 AI 深度语义审查/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /人工复核确认通过/ })).toBeInTheDocument()
    expect(screen.queryByText(/可直接点击右上角「确认通过审批」/)).not.toBeInTheDocument()
  })

  it('付款校验与智能匹配：逐项展示待补充状态、0分不盲选并支持手动绑定与草稿恢复', async () => {
    const payContract: ArchivedContractSummary = {
      id: 1,
      contract_no: 'HT-A',
      title: '甲采购合同',
      our_entity_id: 1,
      our_entity_name: '本公司',
      contract_category: 'main',
      parent_contract_id: null,
      status: 'archived',
      direction: 'payable',
      is_multiparty: false,
      pricing_mode: 'fixed_amount',
      original_amount_cents: 10_000_000,
      effective_amount_cents: 10_000_000,
      subject_matter: '设备',
      effective_date: null,
      expiry_date: null,
      has_pre_seal_approval: true,
      archived_with_diff_override: false,
      diff_override_reason: '',
      supplement_count: 0,
      counterparty_names: '供应商甲',
      archived_version_id: 1,
      created_at: '2026-12-19T00:00:00Z',
    }
    const recContract: ArchivedContractSummary = {
      ...payContract,
      id: 2,
      contract_no: 'HT-REC',
      title: '乙销售合同',
      direction: 'receivable',
      counterparty_names: '客户乙',
    }
    const payDetail: ArchivedContractDetail = {
      ...payContract,
      parties: [],
      schedules: [
        {
          id: 101,
          seq_no: 1,
          milestone_name: '首付款',
          ratio_percent: 30,
          planned_amount_cents: 3_000_000,
          executed_amount_cents: 0,
          remaining_amount_cents: 3_000_000,
          status: 'unpaid',
          due_date: '2026-12-30',
          trigger_condition: '',
        },
      ],
    }
    const recDetail: ArchivedContractDetail = {
      ...recContract,
      parties: [],
      unallocated_receipt_cents: 500_000,
      schedules: [
        {
          id: 201,
          seq_no: 1,
          milestone_name: '首期到货款',
          ratio_percent: 50,
          planned_amount_cents: 5_000_000,
          executed_amount_cents: 2_000_000,
          remaining_amount_cents: 3_000_000,
          status: 'partial',
          due_date: '2026-12-30',
          trigger_condition: '',
        },
      ],
    }

    vi.spyOn(api, 'listArchivedContracts').mockResolvedValue([payContract, recContract])
    vi.spyOn(api, 'listPayments').mockResolvedValue([])
    vi.spyOn(api, 'listReceipts').mockResolvedValue([])
    vi.spyOn(api, 'getContractDetail').mockImplementation(async (id) => (id === 1 ? payDetail : recDetail))
    vi.spyOn(api, 'checkPaymentGuardrails').mockResolvedValue({
      contract_id: 1,
      contract_title: '甲采购合同',
      pricing_mode: 'fixed_amount',
      effective_amount_cents: 10_000_000,
      paid_cents: 0,
      inflight_cents: 0,
      current_amount_cents: 2_000_000,
      projected_cents: 2_000_000,
      progress_percent: 20,
      expected_payee_name: '供应商甲',
      expected_bank_account: '6222021001123456789',
      has_risk_alert: false,
      is_over_contract_limit: false,
      is_over_schedule_limit: false,
      is_account_mismatch: false,
      is_suspected_duplicate: false,
      alerts: [],
      checks: [
        { key: 'contract_limit', label: '1. 合同总额防线', status: 'passed', summary: '未超总额' },
        { key: 'schedule_limit', label: '2. 付款节点余额', status: 'pending_input', summary: '未选择付款节点' },
        { key: 'payee_account', label: '3. 户名与账号防诈', status: 'pending_input', summary: '未填写银行账号' },
        { key: 'duplicate_check', label: '4. 重复请款防线', status: 'passed', summary: '近7天无重复' },
      ],
      passed_check_count: 2,
      pending_check_count: 2,
      total_check_count: 4,
    })

    // 1) 载入 0 分未匹配扫描结果：展示候选卡片，不自动选中合同，点击「确认绑定」后才绑定并触发逐项防线校验
    const zeroTask: BackgroundTask = {
      id: 't-zero',
      task_type: 'payment_scan',
      title: '零分付款单',
      status: 'completed',
      progress: 100,
      stage_message: '完成',
      result_nav: 'finance',
      result_ref_id: '1',
      result_data: {
        scan_file_path: '/tmp/a.docx',
        scan_file_sha256: 'abc',
        parser_engine: 'docx',
        llm_used: false,
        llm_notice: '',
        apply_date: '2026-12-19',
        applicant: '',
        payee_name_raw: '',
        bank_name_raw: '',
        bank_account_raw: '',
        amount_cents: 2_000_000,
        purpose: '测试付款',
        referenced_contract_no: '',
        referenced_contract_title: '',
        matched_contract_id: null,
        matched_schedule_id: null,
        match_confidence: 'none',
        match_status_message: '未检测到足够匹配依据，请人工确认绑定。',
        candidates: [
          {
            contract_id: 1,
            contract_no: 'HT-A',
            title: '甲采购合同',
            pricing_mode: 'fixed_amount',
            effective_amount_cents: 10_000_000,
            paid_cents: 0,
            inflight_cents: 0,
            payee_name: '供应商甲',
            bank_account: '6222021001123456789',
            score: 0,
            confidence: 'low',
            match_reasons: ['未命中合同编号、收款单位或标题'],
          },
        ],
        guardrail: null,
      },
      error_message: '',
      is_read: false,
      created_at: '2026-12-19T00:00:00Z',
      updated_at: '2026-12-19T00:00:00Z',
      finished_at: '2026-12-19T00:00:01Z',
    }

    const { unmount } = render(
      <FinancePage
        selectedEntityId="ALL"
        onNotify={vi.fn()}
        onTaskSubmitted={vi.fn()}
        openedTask={zeroTask}
        onConsumeOpenedTask={vi.fn()}
      />,
    )

    await screen.findByText(/智能匹配待人工确认/)
    expect(screen.getByText('未命中合同编号、收款单位或标题')).toBeInTheDocument()

    // 手动确认绑定候选合同
    fireEvent.click(screen.getByRole('button', { name: '确认绑定' }))

    // 等待防线校验返回：必须显示「已通过 2/4 项 · 2 项待补充」，不得误报「四重防线全通过」
    await screen.findByText('已通过 2/4 项 · 2 项待补充')
    expect(screen.queryByText(/四重防线全通过/)).not.toBeInTheDocument()
    expect(screen.getAllByText('待补充')).toHaveLength(2)

    // 验证草稿自动保存：切走页面卸载后再挂载，应恢复已填金额与摘要
    unmount()
    render(
      <FinancePage
        selectedEntityId="ALL"
        onNotify={vi.fn()}
        onTaskSubmitted={vi.fn()}
        openedTask={null}
        onConsumeOpenedTask={vi.fn()}
      />,
    )
    await screen.findByText(/已自动恢复上次未提交的付款草稿/)
    expect(screen.getByDisplayValue('20000.00')).toBeInTheDocument()

    // 清空草稿
    fireEvent.click(screen.getByRole('button', { name: /清空草稿/ }))
    await waitFor(() => {
      expect(screen.queryByText(/已自动恢复上次未提交的付款草稿/)).not.toBeInTheDocument()
    })
  })

  it('台账导出：导出按钮显示当前筛选数量，且透传 only_alerts 与 role 筛选参数', async () => {
    vi.spyOn(api, 'getContractLedger').mockResolvedValue([])
    vi.spyOn(api, 'getCashflowLedger').mockResolvedValue([
      {
        record_type: 'payment',
        record_id: 1,
        doc_no: 'PAY-001',
        biz_date: '2026-12-19',
        contract_id: 1,
        contract_no: 'HT-01',
        contract_title: '测试采购',
        our_entity_name: '本公司',
        counterparty_name: '供应商甲',
        amount_cents: 1_000_000,
        status: 'pending',
        has_risk_alert: true,
        override_reason: '特批',
        note: '',
      },
    ])
    vi.spyOn(api, 'getCounterpartyLedger').mockResolvedValue([
      {
        counterparty_id: 1,
        name: '供应商甲',
        roles: ['vendor'],
        contract_count: 1,
        payable_total_cents: 1_000_000,
        paid_cents: 0,
        payable_remaining_cents: 1_000_000,
        receivable_total_cents: 0,
        received_cents: 0,
        receivable_remaining_cents: 0,
        alert_count: 1,
        default_bank_account: '',
      },
    ])
    const exportSpy = vi.spyOn(api, 'exportLedgerExcel').mockResolvedValue(undefined)

    render(<ReportsPage selectedEntityId="ALL" onNotify={vi.fn()} />)

    // 切换到「收付款台账」并勾选「仅看风控异常单」
    fireEvent.click(screen.getByRole('button', { name: '收付款台账' }))
    const alertCheckbox = await screen.findByRole('checkbox')
    fireEvent.click(alertCheckbox)

    const exportBtn = await screen.findByRole('button', { name: /导出当前筛选（共 1 条）/ })
    fireEvent.click(exportBtn)
    await waitFor(() => {
      expect(exportSpy).toHaveBeenCalledWith(
        'cashflow',
        expect.objectContaining({ only_alerts: true }),
      )
    })

    // 切换到「客户 / 供应商台账」并筛选「仅供应商」
    fireEvent.click(screen.getByRole('button', { name: '客户 / 供应商台账' }))
    const roleSelect = await screen.findByDisplayValue('全部客商')
    fireEvent.change(roleSelect, { target: { value: 'vendor' } })

    const exportCpBtn = await screen.findByRole('button', { name: /导出当前筛选（共 1 条）/ })
    fireEvent.click(exportCpBtn)
    await waitFor(() => {
      expect(exportSpy).toHaveBeenCalledWith(
        'counterparties',
        expect.objectContaining({ role: 'vendor' }),
      )
    })
  })

  it('分期收款核销：支持从工作台直达收款节点并提交 schedule_id 核销', async () => {
    const recContract: ArchivedContractSummary = {
      id: 2,
      contract_no: 'HT-REC-01',
      title: '年度销售合同',
      our_entity_id: 1,
      our_entity_name: '本公司',
      contract_category: 'main',
      parent_contract_id: null,
      status: 'archived',
      direction: 'receivable',
      is_multiparty: false,
      pricing_mode: 'fixed_amount',
      original_amount_cents: 10_000_000,
      effective_amount_cents: 10_000_000,
      subject_matter: '软件',
      effective_date: null,
      expiry_date: null,
      has_pre_seal_approval: true,
      archived_with_diff_override: false,
      diff_override_reason: '',
      supplement_count: 0,
      counterparty_names: '大客户公司',
      archived_version_id: 2,
      created_at: '2026-12-19T00:00:00Z',
    }
    const recDetail: ArchivedContractDetail = {
      ...recContract,
      parties: [],
      unallocated_receipt_cents: 0,
      schedules: [
        {
          id: 201,
          seq_no: 1,
          milestone_name: '首期到货款',
          ratio_percent: 50,
          planned_amount_cents: 5_000_000,
          executed_amount_cents: 2_000_000,
          remaining_amount_cents: 3_000_000,
          status: 'partial',
          due_date: '2026-12-30',
          trigger_condition: '',
        },
      ],
    }

    vi.spyOn(api, 'listArchivedContracts').mockResolvedValue([recContract])
    vi.spyOn(api, 'listPayments').mockResolvedValue([])
    vi.spyOn(api, 'listReceipts').mockResolvedValue([])
    vi.spyOn(api, 'getContractDetail').mockResolvedValue(recDetail)
    const createRecSpy = vi.spyOn(api, 'createReceipt').mockResolvedValue({
      id: 99,
      receipt_no: 'REC-001',
      contract_id: 2,
      contract_no: 'HT-REC-01',
      contract_title: '年度销售合同',
      schedule_id: 201,
      schedule_name: '首期到货款',
      customer_name: '大客户公司',
      amount_cents: 3_000_000,
      received_at: '2026-12-19',
      voucher_no: '',
      note: '结清首期',
      created_at: '2026-12-19T00:00:00Z',
    })

    render(
      <FinancePage
        selectedEntityId="ALL"
        onNotify={vi.fn()}
        onTaskSubmitted={vi.fn()}
        openedTask={null}
        onConsumeOpenedTask={vi.fn()}
        focusTarget={{ tab: 'receipt', contractId: 2, scheduleId: 201 }}
        onConsumeFocusTarget={vi.fn()}
      />,
    )

    // 一键填入剩余应收按钮应出现（30,000.00）
    const fillBtn = await screen.findByRole('button', { name: /填入本节点剩余/ })
    fireEvent.click(fillBtn)
    expect(screen.getByDisplayValue('30000.00')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: /确认登记收款并回写客户台账/ }))
    await waitFor(() => {
      expect(createRecSpy).toHaveBeenCalledWith(
        expect.objectContaining({
          contract_id: 2,
          schedule_id: 201,
          amount_cents: 3_000_000,
        }),
      )
    })
  })
})
