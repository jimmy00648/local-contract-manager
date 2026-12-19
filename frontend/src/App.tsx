import React, { useCallback, useEffect, useRef, useState } from 'react'
import {
  BarChart3,
  CreditCard,
  FileCheck2,
  FileSearch,
  Landmark,
  LayoutDashboard,
  ListChecks,
  Loader2,
  Lock,
  LogOut,
  Settings,
} from 'lucide-react'
import { api, type BackgroundTask, type HealthResponse, type OurEntity } from './api/client'
import { TaskCompletionPopups, TaskDrawer, TaskListPage } from './components/TaskCenter'
import { ArchivePage } from './pages/ArchivePage'
import { DashboardPage } from './pages/DashboardPage'
import { FinancePage } from './pages/FinancePage'
import { ParserLabPage } from './pages/ParserLabPage'
import { ReportsPage } from './pages/ReportsPage'
import { ReviewPage } from './pages/ReviewPage'
import { SettingsPage } from './pages/SettingsPage'

type NavKey = 'dashboard' | 'review' | 'archive' | 'finance' | 'reports' | 'tasks' | 'parser_lab' | 'settings'

const NAV_ITEMS: Array<{ key: NavKey; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: 'dashboard', label: '工作台与预警', icon: LayoutDashboard },
  { key: 'review', label: '盖章前审批', icon: FileCheck2 },
  { key: 'archive', label: '合同归档与比对', icon: Landmark },
  { key: 'finance', label: '付款申请 / 收款', icon: CreditCard },
  { key: 'reports', label: '统计报表与台账', icon: BarChart3 },
  { key: 'tasks', label: '后台处理任务', icon: ListChecks },
  { key: 'parser_lab', label: '文档解析与 OCR 实测', icon: FileSearch },
  { key: 'settings', label: '系统与模型设置', icon: Settings },
]

export default function App() {
  const [nav, setNav] = useState<NavKey>('dashboard')
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [entities, setEntities] = useState<OurEntity[]>([])
  const [selectedEntity, setSelectedEntity] = useState<string>('ALL')
  const [passwordInput, setPasswordInput] = useState('')
  const [loginErr, setLoginErr] = useState('')
  const [toast, setToast] = useState('')

  // Background Task Queue state
  const [tasks, setTasks] = useState<BackgroundTask[]>([])
  const [taskDrawerOpen, setTaskDrawerOpen] = useState(false)
  const [openedTask, setOpenedTask] = useState<BackgroundTask | null>(null)
  const [focusReviewContractId, setFocusReviewContractId] = useState<number | null>(null)
  const [focusArchiveMatchContractId, setFocusArchiveMatchContractId] = useState<number | null>(null)
  const [focusFinanceTarget, setFocusFinanceTarget] = useState<{
    tab: 'payment' | 'receipt'
    contractId: number
    scheduleId?: number | null
  } | null>(null)
  const [focusReportKeyword, setFocusReportKeyword] = useState<string | null>(null)
  const mainRef = useRef<HTMLElement | null>(null)

  useEffect(() => {
    mainRef.current?.scrollTo({ top: 0, behavior: 'auto' })
  }, [nav, openedTask])

  const notify = useCallback((msg: string) => {
    setToast(msg)
    window.setTimeout(() => setToast((cur) => (cur === msg ? '' : cur)), 3800)
  }, [])

  const refreshTasks = useCallback(async () => {
    try {
      const list = await api.listTasks(30)
      setTasks(list)
    } catch {
      // ignore transient polling failure
    }
  }, [])

  const refreshSystem = useCallback(async () => {
    try {
      const h = await api.getHealth()
      setHealth(h)
      if (h.authenticated) {
        const [ents, taskList] = await Promise.all([api.listOurEntities(), api.listTasks(30)])
        setEntities(ents)
        setTasks(taskList)
      }
    } catch (err: unknown) {
      notify(`无法连接本地后端：${err instanceof Error ? err.message : String(err)}`)
    }
  }, [notify])

  useEffect(() => {
    refreshSystem()
  }, [refreshSystem])

  // Adaptive polling: 1.5s when tasks are actively running, 8s when idle
  const activeTasks = tasks.filter((t) => t.status === 'queued' || t.status === 'running')
  const hasActiveTasks = activeTasks.length > 0
  useEffect(() => {
    if (!health?.authenticated) return
    const interval = window.setInterval(refreshTasks, hasActiveTasks ? 1500 : 8000)
    return () => window.clearInterval(interval)
  }, [health?.authenticated, hasActiveTasks, refreshTasks])

  const handleTaskSubmitted = useCallback(
    (task: BackgroundTask) => {
      setTasks((prev) => [task, ...prev.filter((x) => x.id !== task.id)])
      setTaskDrawerOpen(true)
      notify(`🚀 已提交后台处理：${task.title}（可先处理其他事务，完成后将弹窗提示）`)
      refreshTasks()
    },
    [notify, refreshTasks],
  )

  const handleOpenTaskResult = useCallback(
    async (task: BackgroundTask) => {
      try {
        const full = await api.ackTask(task.id)
        setTasks((prev) => prev.map((t) => (t.id === full.id ? { ...t, is_read: true } : t)))
        setOpenedTask(full)
        setTaskDrawerOpen(false)
        if (full.result_nav === 'review' || full.result_nav === 'archive' || full.result_nav === 'finance') {
          setNav(full.result_nav)
        }
      } catch (err: unknown) {
        notify(`加载任务结果失败：${err instanceof Error ? err.message : String(err)}`)
      }
    },
    [notify],
  )

  const handleDismissPopup = useCallback(async (taskId: string) => {
    try {
      await api.ackTask(taskId)
      setTasks((prev) => prev.map((t) => (t.id === taskId ? { ...t, is_read: true } : t)))
    } catch {
      // ignore
    }
  }, [])

  const handleDeleteTask = useCallback(
    async (taskId: string) => {
      try {
        await api.deleteTask(taskId)
        setTasks((prev) => prev.filter((t) => t.id !== taskId))
      } catch (err: unknown) {
        notify(`删除任务记录失败：${err instanceof Error ? err.message : String(err)}`)
      }
    },
    [notify],
  )

  const handleLogin = async (e: React.FormEvent) => {
    e.preventDefault()
    setLoginErr('')
    try {
      await api.login(passwordInput)
      setPasswordInput('')
      await refreshSystem()
    } catch (err: unknown) {
      setLoginErr(err instanceof Error ? err.message : '登录失败')
    }
  }

  const handleLogout = async () => {
    await api.logout()
    try {
      window.sessionStorage.removeItem('contract_mgr_active_staging_id')
      window.sessionStorage.removeItem('qidun_draft_archive_step3_v1')
      window.sessionStorage.removeItem('qidun_draft_finance_payment_v1')
      window.sessionStorage.removeItem('qidun_draft_finance_receipt_v1')
    } catch {
      // ignore storage errors
    }
    await refreshSystem()
  }

  if (health && health.password_enabled && !health.authenticated) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-900 p-4">
        <form onSubmit={handleLogin} className="w-full max-w-sm rounded-2xl bg-white p-7 shadow-xl space-y-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-600 text-white">
              <Lock className="h-5 w-5" />
            </div>
            <div>
              <h1 className="text-base font-bold text-slate-900">契盾 · 本地合同管家</h1>
              <p className="text-xs text-slate-500">已启用本地访问密码锁，请输入密码解锁</p>
            </div>
          </div>
          <input
            type="password"
            autoFocus
            required
            value={passwordInput}
            onChange={(e) => setPasswordInput(e.target.value)}
            placeholder="请输入本地访问密码"
            className="w-full rounded-lg border border-slate-300 px-3.5 py-2.5 text-sm focus:border-indigo-500 focus:outline-none"
          />
          {loginErr && <div className="text-xs font-semibold text-rose-600">{loginErr}</div>}
          <button
            type="submit"
            className="w-full rounded-lg bg-indigo-600 py-2.5 text-sm font-semibold text-white hover:bg-indigo-700"
          >
            解锁进入系统
          </button>
        </form>
      </div>
    )
  }

  const activeItem = NAV_ITEMS.find((i) => i.key === nav)!
  const unreadFinishedPopups = tasks.filter(
    (t) => !t.is_read && (t.status === 'completed' || t.status === 'failed'),
  )
  const topActiveTask = activeTasks[0]

  return (
    <div className="flex h-screen overflow-hidden bg-slate-100">
      {/* Sidebar */}
      <aside className="flex w-60 flex-shrink-0 flex-col bg-slate-900 text-slate-200">
        <div className="flex items-center gap-2.5 border-b border-slate-800 px-5 py-4">
          <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-gradient-to-br from-indigo-500 to-cyan-500 font-extrabold text-white">
            契
          </div>
          <div>
            <div className="text-sm font-bold text-white">契盾 · 本地合同管家</div>
            <div className="text-[11px] text-slate-400">v1.4.0 · 本地智能合同管家</div>
          </div>
        </div>

        <nav className="flex-1 space-y-1 overflow-y-auto px-3 py-4">
          {NAV_ITEMS.map((item) => {
            const Icon = item.icon
            const active = nav === item.key
            return (
              <button
                key={item.key}
                onClick={() => setNav(item.key)}
                className={`flex w-full items-center justify-between rounded-lg px-3 py-2.5 text-left text-sm font-medium transition ${
                  active ? 'bg-indigo-600 text-white shadow' : 'text-slate-300 hover:bg-slate-800 hover:text-white'
                }`}
              >
                <span className="flex items-center gap-2.5">
                  <Icon className="h-4 w-4" />
                  {item.label}
                </span>
                {item.key === 'tasks' && hasActiveTasks && (
                  <span className="inline-flex items-center gap-1 rounded-full bg-indigo-500/30 px-2 py-0.5 font-mono text-[11px] text-indigo-200">
                    <Loader2 className="h-3 w-3 animate-spin" /> {activeTasks.length}
                  </span>
                )}
                {item.key === 'tasks' && !hasActiveTasks && unreadFinishedPopups.length > 0 && (
                  <span className="rounded-full bg-emerald-500 px-1.5 py-0.5 font-mono text-[11px] font-bold text-white">
                    {unreadFinishedPopups.length}
                  </span>
                )}
              </button>
            )
          })}
        </nav>

        <div className="border-t border-slate-800 px-4 py-3 text-xs text-slate-400 space-y-1.5">
          <div className="flex items-center gap-2">
            <span className={`h-2 w-2 rounded-full ${health?.db_ok ? 'bg-emerald-400' : 'bg-rose-400'}`} />
            <span>{health?.db_ok ? 'SQLite WAL 本地库运行正常' : '正在连接本地后端...'}</span>
          </div>
          {health?.password_enabled && (
            <button onClick={handleLogout} className="inline-flex items-center gap-1 text-slate-300 hover:text-white">
              <LogOut className="h-3.5 w-3.5" /> 锁定退出
            </button>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <div className="flex flex-1 flex-col min-w-0 overflow-hidden">
        <header className="flex h-14 flex-shrink-0 items-center justify-between border-b border-slate-200 bg-white px-6 gap-3">
          <div className="flex items-center gap-3 min-w-0">
            <h1 className="text-base font-bold text-slate-900 truncate">{activeItem.label}</h1>
            {topActiveTask && (
              <button
                onClick={() => setTaskDrawerOpen(true)}
                className="hidden xl:inline-flex items-center gap-2 rounded-full border border-indigo-200 bg-indigo-50 px-3 py-1 text-xs font-semibold text-indigo-700 hover:bg-indigo-100"
              >
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
                <span className="max-w-[200px] truncate">{topActiveTask.stage_message}</span>
                <span className="font-mono font-bold">{topActiveTask.progress}%</span>
              </button>
            )}
          </div>

          <div className="flex items-center gap-2.5 shrink-0">
            {/* Global Background Task Center Button */}
            <button
              onClick={() => setTaskDrawerOpen(!taskDrawerOpen)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 text-xs font-semibold transition ${
                hasActiveTasks
                  ? 'border-indigo-300 bg-indigo-600 text-white shadow-sm hover:bg-indigo-700'
                  : unreadFinishedPopups.length > 0
                  ? 'border-emerald-300 bg-emerald-50 text-emerald-700 hover:bg-emerald-100'
                  : 'border-slate-200 bg-white text-slate-700 hover:bg-slate-50'
              }`}
            >
              {hasActiveTasks ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ListChecks className="h-3.5 w-3.5" />}
              <span>处理列表</span>
              {hasActiveTasks ? (
                <span className="rounded-full bg-white/20 px-1.5 py-0.2 font-mono text-[11px]">{activeTasks.length}</span>
              ) : unreadFinishedPopups.length > 0 ? (
                <span className="rounded-full bg-emerald-600 px-1.5 py-0.2 font-mono text-[11px] text-white">
                  {unreadFinishedPopups.length}
                </span>
              ) : null}
            </button>

            <select
              value={selectedEntity}
              onChange={(e) => setSelectedEntity(e.target.value)}
              className="rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs text-slate-700"
            >
              <option value="ALL">全部我方主体（{entities.length} 家）</option>
              {entities.map((e) => (
                <option key={e.id} value={String(e.id)}>
                  {e.name} {e.is_default ? '（主）' : ''}
                </option>
              ))}
            </select>

            <button
              onClick={() => setNav('settings')}
              className="inline-flex items-center gap-2 rounded-full border border-slate-200 bg-slate-50 px-3 py-1 text-xs font-medium text-slate-600 hover:border-indigo-400 hover:text-indigo-700"
            >
              <span className="h-2 w-2 rounded-full bg-emerald-500" />
              {health ? `${health.llm_model} (${health.llm_mode === 'local' ? '本地' : 'API'}) · ${health.ocr_engine}` : '加载中...'}
            </button>
          </div>
        </header>

        <main ref={mainRef} className="flex-1 overflow-y-auto p-6">
          {nav === 'dashboard' && (
            <DashboardPage
              selectedEntityId={selectedEntity}
              onNavigate={(k) => setNav(k)}
              onOpenReviewContract={(cid) => {
                setFocusReviewContractId(cid)
                setNav('review')
              }}
              onOpenArchiveContract={(cid) => {
                setFocusArchiveMatchContractId(cid)
                setNav('archive')
              }}
              onOpenFinanceTarget={(target) => {
                setFocusFinanceTarget(target)
                setNav('finance')
              }}
              onOpenReportContract={(kw) => {
                setFocusReportKeyword(kw)
                setNav('reports')
              }}
              onNotify={notify}
            />
          )}
          {nav === 'review' && (
            <ReviewPage
              entities={entities}
              selectedEntityId={selectedEntity}
              onNotify={notify}
              onGoSettings={() => setNav('settings')}
              onTaskSubmitted={handleTaskSubmitted}
              openedTask={openedTask?.result_nav === 'review' ? openedTask : null}
              onConsumeOpenedTask={() => setOpenedTask(null)}
              focusContractId={focusReviewContractId}
              onConsumeFocusContract={() => setFocusReviewContractId(null)}
            />
          )}
          {nav === 'archive' && (
            <ArchivePage
              entities={entities}
              selectedEntityId={selectedEntity}
              onNotify={notify}
              onTaskSubmitted={handleTaskSubmitted}
              openedTask={openedTask?.result_nav === 'archive' ? openedTask : null}
              onConsumeOpenedTask={() => setOpenedTask(null)}
              onOpenReviewContract={(cid) => {
                setFocusReviewContractId(cid)
                setNav('review')
              }}
              focusMatchContractId={focusArchiveMatchContractId}
              onConsumeFocusMatchContract={() => setFocusArchiveMatchContractId(null)}
            />
          )}
          {nav === 'finance' && (
            <FinancePage
              selectedEntityId={selectedEntity}
              onNotify={notify}
              onTaskSubmitted={handleTaskSubmitted}
              openedTask={openedTask?.result_nav === 'finance' ? openedTask : null}
              onConsumeOpenedTask={() => setOpenedTask(null)}
              focusTarget={focusFinanceTarget}
              onConsumeFocusTarget={() => setFocusFinanceTarget(null)}
            />
          )}
          {nav === 'reports' && (
            <ReportsPage
              selectedEntityId={selectedEntity}
              onNotify={notify}
              initialKeyword={focusReportKeyword}
              onConsumeInitialKeyword={() => setFocusReportKeyword(null)}
            />
          )}
          {nav === 'tasks' && (
            <TaskListPage
              tasks={tasks}
              onOpenResult={handleOpenTaskResult}
              onDeleteTask={handleDeleteTask}
            />
          )}
          {nav === 'parser_lab' && <ParserLabPage onNotify={notify} />}
          {nav === 'settings' && <SettingsPage onConfigChanged={refreshSystem} onNotify={notify} />}
        </main>
      </div>

      {/* Global Background Task Drawer */}
      <TaskDrawer
        open={taskDrawerOpen}
        tasks={tasks}
        onClose={() => setTaskDrawerOpen(false)}
        onOpenResult={handleOpenTaskResult}
        onDeleteTask={handleDeleteTask}
      />

      {/* Global Floating Completion Popups */}
      <TaskCompletionPopups
        popups={unreadFinishedPopups}
        onOpenResult={handleOpenTaskResult}
        onDismiss={handleDismissPopup}
      />

      {toast && (
        <div className="fixed bottom-5 left-64 z-50 rounded-lg bg-slate-900 px-4 py-3 text-sm font-medium text-white shadow-lg">
          {toast}
        </div>
      )}
    </div>
  )
}
