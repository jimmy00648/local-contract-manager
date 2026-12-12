import React, { useRef, useState } from 'react'
import { ArrowDown, ArrowUp, FileText, Image as ImageIcon, Plus, Trash2, Upload } from 'lucide-react'

interface MultiFilePickerProps {
  files: File[]
  onChange: (files: File[]) => void
  accept?: string
  hint?: string
  compact?: boolean
}

const naturalCollator = new Intl.Collator('zh-CN', { numeric: true, sensitivity: 'base' })

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

function isImage(name: string): boolean {
  return /\.(png|jpe?g|webp|bmp)$/i.test(name)
}

export const MultiFilePicker: React.FC<MultiFilePickerProps> = ({
  files,
  onChange,
  accept = '.docx,.pdf,.png,.jpg,.jpeg,.webp,.bmp',
  hint = '支持一次选择或拖拽多张扫描图片、多份 PDF 或 Word，系统将按下方顺序自动合并并逐页识别',
  compact = false,
}) => {
  const inputRef = useRef<HTMLInputElement | null>(null)
  const [dragging, setDragging] = useState(false)

  const addFiles = (incoming: FileList | File[]) => {
    const arr = Array.from(incoming).sort((a, b) => naturalCollator.compare(a.name, b.name))
    if (arr.length === 0) return
    onChange([...files, ...arr])
  }

  const move = (idx: number, delta: number) => {
    const target = idx + delta
    if (target < 0 || target >= files.length) return
    const next = [...files]
    const tmp = next[idx]
    next[idx] = next[target]
    next[target] = tmp
    onChange(next)
  }

  const remove = (idx: number) => {
    onChange(files.filter((_, i) => i !== idx))
  }

  const totalSize = files.reduce((s, f) => s + f.size, 0)

  return (
    <div className="space-y-2.5">
      <div
        onDragOver={(e) => {
          e.preventDefault()
          setDragging(true)
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault()
          setDragging(false)
          if (e.dataTransfer.files?.length) addFiles(e.dataTransfer.files)
        }}
        onClick={() => inputRef.current?.click()}
        className={`cursor-pointer rounded-xl border-2 border-dashed text-center transition ${
          compact ? 'px-4 py-4' : 'px-5 py-6'
        } ${
          dragging
            ? 'border-indigo-500 bg-indigo-50/70'
            : 'border-slate-300 bg-slate-50/70 hover:border-indigo-400 hover:bg-indigo-50/30'
        }`}
      >
        <Upload className={`mx-auto text-indigo-500 ${compact ? 'h-5 w-5 mb-1.5' : 'h-7 w-7 mb-2'}`} />
        <div className="text-xs font-bold text-slate-800">
          点击此处选择多个文件，或直接拖拽到此处（支持多选图片 / PDF / Word）
        </div>
        <div className="mt-1 text-[11px] text-indigo-700 font-medium">
          💡 多选技巧：在文件选择框中按住 <b>Ctrl</b> 或 <b>Shift</b> 可一次勾选多张图片，也可选完后点击下方「+ 继续添加」逐张补充
        </div>
        <div className="mt-0.5 text-[11px] text-slate-500">{hint}</div>
        <input
          ref={inputRef}
          type="file"
          multiple
          accept={accept}
          onChange={(e) => {
            if (e.target.files?.length) addFiles(e.target.files)
            e.target.value = ''
          }}
          className="hidden"
        />
      </div>

      {files.length > 0 && (
        <div className="rounded-lg border border-slate-200 bg-white overflow-hidden">
          <div className="flex items-center justify-between border-b border-slate-100 bg-slate-50 px-3 py-1.5 text-[11.5px]">
            <span className="font-semibold text-slate-700">
              已选 <b className="text-indigo-600">{files.length}</b> 个文件（共 {formatSize(totalSize)}，可调整页序）
            </span>
            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={() => inputRef.current?.click()}
                className="inline-flex items-center gap-0.5 font-semibold text-indigo-600 hover:underline"
              >
                <Plus className="h-3 w-3" /> 继续添加
              </button>
              <button
                type="button"
                onClick={() => onChange([])}
                className="text-slate-400 hover:text-rose-600"
              >
                清空
              </button>
            </div>
          </div>

          <ul className="max-h-44 divide-y divide-slate-100 overflow-y-auto">
            {files.map((f, idx) => (
              <li key={`${f.name}-${f.size}-${idx}`} className="flex items-center justify-between gap-2 px-3 py-1.5 text-xs">
                <div className="flex items-center gap-2 min-w-0">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded bg-slate-100 font-mono text-[10px] font-bold text-slate-600">
                    {idx + 1}
                  </span>
                  {isImage(f.name) ? (
                    <ImageIcon className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                  ) : (
                    <FileText className="h-3.5 w-3.5 shrink-0 text-indigo-600" />
                  )}
                  <span className="truncate font-medium text-slate-800">{f.name}</span>
                  <span className="shrink-0 font-mono text-[10.5px] text-slate-400">{formatSize(f.size)}</span>
                </div>
                <div className="flex items-center gap-1 shrink-0">
                  <button
                    type="button"
                    disabled={idx === 0}
                    onClick={() => move(idx, -1)}
                    title="上移"
                    className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
                  >
                    <ArrowUp className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    disabled={idx === files.length - 1}
                    onClick={() => move(idx, 1)}
                    title="下移"
                    className="rounded p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-700 disabled:opacity-30"
                  >
                    <ArrowDown className="h-3.5 w-3.5" />
                  </button>
                  <button
                    type="button"
                    onClick={() => remove(idx)}
                    title="移除"
                    className="rounded p-1 text-slate-400 hover:bg-rose-50 hover:text-rose-600"
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  )
}
