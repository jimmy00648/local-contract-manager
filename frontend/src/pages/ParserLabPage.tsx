import React, { useState } from 'react'
import { FileSearch, Loader2, ShieldAlert, ShieldCheck, Upload } from 'lucide-react'
import { api, type ParsedDocumentPreview } from '../api/client'
import { MultiFilePicker } from '../components/MultiFilePicker'

interface ParserLabPageProps {
  onNotify: (msg: string) => void
}

export const ParserLabPage: React.FC<ParserLabPageProps> = ({ onNotify }) => {
  const [files, setFiles] = useState<File[]>([])
  const [loading, setLoading] = useState(false)
  const [result, setResult] = useState<ParsedDocumentPreview | null>(null)

  const handleParse = async () => {
    if (files.length === 0) return
    setLoading(true)
    try {
      const res = await api.previewParseDocument(files)
      setResult(res)
      onNotify(`✅ 多文件解析成功：${res.parser_engine}，共 ${res.page_count} 页，提取 ${res.clauses.length} 个条款切片`)
    } catch (err: unknown) {
      onNotify(`解析失败：${err instanceof Error ? err.message : String(err)}`)
    } finally {
      setLoading(false)
    }
  }

  return (
    <div className="space-y-4">
      <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-4">
        <div>
          <h3 className="text-base font-bold text-slate-900">文档解析与去红章 OCR 实测工坊（支持多图合并）</h3>
          <p className="mt-1 text-xs text-slate-500">
            支持一次上传多张连续扫描图片、PDF 或 Word，实时验证多文件合并、去红章识别、红章检测与中文条款切片效果。
          </p>
        </div>
        <MultiFilePicker files={files} onChange={setFiles} compact />
        <div className="flex justify-end">
          <button
            disabled={loading || files.length === 0}
            onClick={handleParse}
            className="inline-flex items-center gap-2 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-700 disabled:opacity-45"
          >
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Upload className="h-4 w-4" />}
            {loading ? '正在解析中...' : `开始解析测试（${files.length} 个文件）`}
          </button>
        </div>
      </div>

      {result && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-3">
            <div className="flex items-center gap-2 text-sm font-bold text-slate-900">
              <FileSearch className="h-4 w-4 text-indigo-600" /> 解析元信息
            </div>
            <dl className="space-y-2 text-xs">
              <div className="flex justify-between">
                <dt className="text-slate-500">归档合并文件名</dt>
                <dd className="font-semibold text-slate-800">{result.filename}</dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-500">解析引擎</dt>
                <dd className="rounded bg-indigo-50 px-2 py-0.5 font-mono font-semibold text-indigo-700">
                  {result.parser_engine}
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-500">总页数 / 字符数</dt>
                <dd className="tabular-num font-semibold">
                  {result.page_count} 页 / {result.char_count} 字
                </dd>
              </div>
              <div className="flex justify-between">
                <dt className="text-slate-500">条款切片数</dt>
                <dd className="tabular-num font-semibold">{result.clauses.length} 段</dd>
              </div>
              <div className="flex justify-between items-center">
                <dt className="text-slate-500">红章检测</dt>
                <dd>
                  {result.seal_detected === null ? (
                    <span className="text-slate-400">电子文档（免检）</span>
                  ) : result.seal_detected ? (
                    <span className="inline-flex items-center gap-1 rounded-full bg-emerald-50 px-2 py-0.5 font-semibold text-emerald-700">
                      <ShieldCheck className="h-3.5 w-3.5" /> 已检测到红章
                    </span>
                  ) : (
                    <span className="inline-flex items-center gap-1 rounded-full bg-amber-50 px-2 py-0.5 font-semibold text-amber-700">
                      <ShieldAlert className="h-3.5 w-3.5" /> 未检测到红章
                    </span>
                  )}
                </dd>
              </div>
              <div className="pt-2 border-t border-slate-100">
                <dt className="text-slate-500 mb-1">SHA-256 指纹</dt>
                <dd className="break-all font-mono text-[11px] text-slate-500">{result.file_sha256}</dd>
              </div>
              <div>
                <dt className="text-slate-500 mb-1">SimHash (64-bit)</dt>
                <dd className="font-mono text-[11px] text-slate-500">{result.text_simhash}</dd>
              </div>
            </dl>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-2 space-y-3">
            <h4 className="text-sm font-bold text-slate-900">结构化条款切片预览（共 {result.clauses.length} 条）</h4>
            <div className="max-h-[460px] space-y-2.5 overflow-y-auto pr-1">
              {result.clauses.map((c) => (
                <div key={c.clause_id} className="rounded-lg border border-slate-200 bg-slate-50/70 p-3">
                  <div className="mb-1 flex items-center gap-2 text-xs font-bold text-indigo-700">
                    <span className="rounded bg-indigo-100 px-1.5 py-0.5 font-mono">{c.clause_id}</span>
                    <span>{c.ref}</span>
                  </div>
                  <div className="whitespace-pre-wrap text-xs leading-relaxed text-slate-700">{c.text}</div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
