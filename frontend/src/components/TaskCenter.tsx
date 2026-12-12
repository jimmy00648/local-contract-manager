import React from 'react'
import {
  AlertCircle,
  ArrowRight,
  CheckCircle2,
  Clock,
  Loader2,
  Trash2,
  X,
} from 'lucide-react'
import type { BackgroundTask } from '../api/client'

const TYPE_LABEL: Record<string, string> = {
  review_upload: '盖章前审阅',
  review_revision: '修订版复核',
  archive_inspect: '盖章件比对',
  archive_extract: '要素抽取',
  payment_scan: '付款单识别',
}

interface TaskDrawerProps {
  open: boolean
  tasks: BackgroundTask[]
  onClose: () => void
  onOpenResult: (task: BackgroundTask) => void
  onDeleteTask: (taskId: string) => void
}

export const TaskDrawer: React.FC<TaskDrawerProps> = ({
  open,
  tasks,
  onClose,
  onOpenResult,
  onDeleteTask,
}) => {
  if (!open) return null

  const activeCount = tasks.filter((t) => t.status === 'queued' || t.status === 'running').length

  return (
    <div className="fixed inset-y-0 right-0 z-40 flex w-full max-w-md flex-col border-l border-slate-200 bg-white shadow-2xl">
      <div className="flex items-center justify-between border-b border-slate-200 px-5 py-4">
        <div>
          <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
            后台处理任务列表
            {activeCount > 0 && (
              <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2 py-0.5 text-xs font-semibold text-indigo-700">
                <Loader2 className="h-3 w-3 animate-spin" /> {activeCount} 个进行中
              </span>
            )}
          </div>
          <div className="mt-0.5 text-[11.5px] text-slate-500">
            文档 OCR 与大模型推理在后台执行，期间可自由切换页面处理其他业务
          </div>
        </div>
        <button onClick={onClose} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700">
          <X className="h-4 w-4" />
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {tasks.length === 0 ? (
          <div className="py-16 text-center text-xs text-slate-400">
            暂无后台处理记录。上传待审合同、盖章扫描件或付款单后将在此实时显示进度。
          </div>
        ) : (
          tasks.map((t) => {
            const isRunning = t.status === 'queued' || t.status === 'running'
            const isDone = t.status === 'completed'
            const isFailed = t.status === 'failed'
            return (
              <div
                key={t.id}
                className={`rounded-xl border p-3.5 shadow-sm transition ${
                  isRunning
                    ? 'border-indigo-200 bg-indigo-50/30'
                    : isDone
                    ? 'border-emerald-200 bg-white'
                    : 'border-rose-200 bg-rose-50/30'
                }`}
              >
                <div className="mb-1.5 flex items-start justify-between gap-2">
                  <div className="flex flex-wrap items-center gap-1.5">
                    <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[10.5px] font-semibold text-slate-600">
                      {TYPE_LABEL[t.task_type] || t.task_type}
                    </span>
                    {isRunning && (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-indigo-600">
                        <Loader2 className="h-3 w-3 animate-spin" /> 处理中
                      </span>
                    )}
                    {isDone && (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-emerald-600">
                        <CheckCircle2 className="h-3 w-3" /> 已完成
                      </span>
                    )}
                    {isFailed && (
                      <span className="inline-flex items-center gap-1 text-[11px] font-semibold text-rose-600">
                        <AlertCircle className="h-3 w-3" /> 失败
                      </span>
                    )}
                  </div>

                  {!isRunning && (
                    <button
                      onClick={() => onDeleteTask(t.id)}
                      title="清除记录"
                      className="text-slate-400 hover:text-rose-600"
                    >
                      <Trash2 className="h-3.5 w-3.5" />
                    </button>
                  )}
                </div>

                <div className="text-xs font-bold text-slate-900">{t.title}</div>

                {/* Progress Bar */}
                <div className="mt-2.5">
                  <div className="mb-1 flex items-center justify-between text-[11px]">
                    <span className={isFailed ? 'text-rose-700' : 'text-slate-600'}>
                      {isFailed ? t.error_message || '处理失败' : t.stage_message}
                    </span>
                    <span className="font-mono font-bold text-slate-700">{t.progress}%</span>
                  </div>
                  <div className="h-2 w-full overflow-hidden rounded-full bg-slate-200">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${
                        isFailed ? 'bg-rose-500' : isDone ? 'bg-emerald-500' : 'bg-indigo-600'
                      }`}
                      style={{ width: `${Math.max(4, t.progress)}%` }}
                    />
                  </div>
                </div>

                <div className="mt-2.5 flex items-center justify-between text-[11px] text-slate-400">
                  <span className="inline-flex items-center gap-1 font-mono">
                    <Clock className="h-3 w-3" /> {t.created_at.replace('T', ' ').slice(0, 19)}
                  </span>
                  {isDone && (
                    <button
                      onClick={() => onOpenResult(t)}
                      className="inline-flex items-center gap-1 rounded-md bg-emerald-600 px-2.5 py-1 text-xs font-semibold text-white hover:bg-emerald-700"
                    >
                      查看结果 <ArrowRight className="h-3 w-3" />
                    </button>
                  )}
                </div>
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}

interface TaskListPageProps {
  tasks: BackgroundTask[]
  onOpenResult: (task: BackgroundTask) => void
  onDeleteTask: (taskId: string) => void
}

export const TaskListPage: React.FC<TaskListPageProps> = ({ tasks, onOpenResult, onDeleteTask }) => {
  const activeCount = tasks.filter((t) => t.status === 'queued' || t.status === 'running').length
  const doneCount = tasks.filter((t) => t.status === 'completed').length

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
        <div>
          <h2 className="text-sm font-bold text-slate-900">后台处理任务中心（实时进度条 · 自动刷新）</h2>
          <p className="mt-0.5 text-xs text-slate-500">
            所有合同 OCR 扫描识别与大模型深度审查均在后台异步执行，处理期间你可以随时切换到台账、归档或付款页面继续工作。
          </p>
        </div>
        <div className="flex items-center gap-2 text-xs">
          <span className="rounded-full bg-indigo-50 px-3 py-1 font-semibold text-indigo-700">
            进行中：{activeCount}
          </span>
          <span className="rounded-full bg-emerald-50 px-3 py-1 font-semibold text-emerald-700">
            已完成：{doneCount}
          </span>
        </div>
      </div>

      <div className="space-y-3">
        {tasks.length === 0 ? (
          <div className="rounded-xl border border-slate-200 bg-white p-14 text-center text-xs text-slate-400 shadow-sm">
            暂无后台处理任务。在「盖章前审批」「合同归档与比对」或「付款申请」上传文件后，任务与实时进度条会立即显示在这里。
          </div>
        ) : (
          tasks.map((t) => {
            const isRunning = t.status === 'queued' || t.status === 'running'
            const isDone = t.status === 'completed'
            const isFailed = t.status === 'failed'
            return (
              <div
                key={t.id}
                className={`rounded-xl border bg-white p-4 shadow-sm transition ${
                  isRunning
                    ? 'border-indigo-300 ring-1 ring-indigo-100'
                    : isDone
                    ? 'border-emerald-200'
                    : 'border-rose-200'
                }`}
              >
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2">
                    <span className="rounded bg-slate-100 px-2 py-0.5 text-xs font-semibold text-slate-700">
                      {TYPE_LABEL[t.task_type] || t.task_type}
                    </span>
                    <span className="text-sm font-bold text-slate-900">{t.title}</span>
                    {isRunning && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
                        <Loader2 className="h-3.5 w-3.5 animate-spin" /> 后台处理中
                      </span>
                    )}
                    {isDone && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-semibold text-emerald-700">
                        <CheckCircle2 className="h-3.5 w-3.5" /> 已完成
                      </span>
                    )}
                    {isFailed && (
                      <span className="inline-flex items-center gap-1 rounded-full bg-rose-50 px-2.5 py-0.5 text-xs font-semibold text-rose-700">
                        <AlertCircle className="h-3.5 w-3.5" /> 处理失败
                      </span>
                    )}
                  </div>

                  <div className="flex items-center gap-2">
                    {isDone && (
                      <button
                        onClick={() => onOpenResult(t)}
                        className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                      >
                        立即查看结果 <ArrowRight className="h-3.5 w-3.5" />
                      </button>
                    )}
                    {!isRunning && (
                      <button
                        onClick={() => onDeleteTask(t.id)}
                        className="rounded-lg border border-slate-200 p-1.5 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                        title="清除记录"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    )}
                  </div>
                </div>

                <div className="mt-3">
                  <div className="mb-1 flex items-center justify-between text-xs">
                    <span className={isFailed ? 'text-rose-700' : 'text-slate-600'}>
                      {isFailed ? t.error_message || '处理失败' : t.stage_message}
                    </span>
                    <span className="font-mono font-bold text-slate-800">{t.progress}%</span>
                  </div>
                  <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-200">
                    <div
                      className={`h-full rounded-full transition-all duration-300 ${
                        isFailed ? 'bg-rose-500' : isDone ? 'bg-emerald-500' : 'bg-indigo-600'
                      }`}
                      style={{ width: `${Math.max(4, t.progress)}%` }}
                    />
                  </div>
                </div>

                <div className="mt-2 flex items-center gap-4 font-mono text-[11px] text-slate-400">
                  <span>创建时间：{t.created_at.replace('T', ' ').slice(0, 19)}</span>
                  {t.finished_at && <span>完成时间：{t.finished_at.replace('T', ' ').slice(0, 19)}</span>}
                </div>
              </div>
            )
          })
        )}
      </div>
    </div>
  )
}

interface TaskCompletionPopupsProps {
  popups: BackgroundTask[]
  onOpenResult: (task: BackgroundTask) => void
  onDismiss: (taskId: string) => void
}

export const TaskCompletionPopups: React.FC<TaskCompletionPopupsProps> = ({
  popups,
  onOpenResult,
  onDismiss,
}) => {
  if (popups.length === 0) return null

  return (
    <div className="fixed bottom-5 right-5 z-50 flex w-96 max-w-[92vw] flex-col gap-2.5">
      {popups.slice(0, 3).map((t) => {
        const isDone = t.status === 'completed'
        return (
          <div
            key={t.id}
            className={`rounded-xl border bg-white p-4 shadow-2xl ring-1 ${
              isDone ? 'border-emerald-300 ring-emerald-200/60' : 'border-rose-300 ring-rose-200/60'
            }`}
          >
            <div className="flex items-start justify-between gap-2">
              <div className="flex items-start gap-2.5">
                {isDone ? (
                  <CheckCircle2 className="mt-0.5 h-5 w-5 shrink-0 text-emerald-600" />
                ) : (
                  <AlertCircle className="mt-0.5 h-5 w-5 shrink-0 text-rose-600" />
                )}
                <div>
                  <div className="text-xs font-bold text-slate-900">
                    {isDone ? '🎉 后台处理已完成' : '❌ 后台处理失败'} · {TYPE_LABEL[t.task_type] || t.task_type}
                  </div>
                  <div className="mt-0.5 text-xs font-semibold text-slate-700">{t.title}</div>
                  <div className="mt-1 text-[11.5px] text-slate-500">
                    {isDone ? t.stage_message : t.error_message}
                  </div>
                </div>
              </div>
              <button
                onClick={() => onDismiss(t.id)}
                className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-3 flex justify-end gap-2">
              <button
                onClick={() => onDismiss(t.id)}
                className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
              >
                稍后查看
              </button>
              {isDone && (
                <button
                  onClick={() => onOpenResult(t)}
                  className="inline-flex items-center gap-1 rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-700"
                >
                  立即查看结果 <ArrowRight className="h-3.5 w-3.5" />
                </button>
              )}
            </div>
          </div>
        )
      })}
    </div>
  )
}
