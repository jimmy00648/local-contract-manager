import React, { useEffect, useState } from 'react'
import {
  Building2,
  Cpu,
  Download,
  Lock,
  Plus,
  RefreshCw,
  Scale,
  ShieldCheck,
  Trash2,
  Upload,
  Zap,
} from 'lucide-react'
import {
  api,
  type AiModelPreset,
  type AiSettings,
  type AiTestResult,
  type OurEntity,
  type ReviewRulesSettings,
  type SecuritySettings,
} from '../api/client'

interface SettingsPageProps {
  onConfigChanged: () => void
  onNotify: (msg: string) => void
}

type SettingsTab = 'ai' | 'entities' | 'rules' | 'security'

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`
}

export const SettingsPage: React.FC<SettingsPageProps> = ({ onConfigChanged, onNotify }) => {
  const [tab, setTab] = useState<SettingsTab>('ai')

  // AI & OCR state
  const [ai, setAi] = useState<AiSettings | null>(null)
  const [presets, setPresets] = useState<AiModelPreset[]>([])
  const [refreshingPresets, setRefreshingPresets] = useState(false)
  const [newApiKey, setNewApiKey] = useState('')
  const [newVlmKey, setNewVlmKey] = useState('')
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<AiTestResult | null>(null)

  // Entities state
  const [entities, setEntities] = useState<OurEntity[]>([])
  const [entityForm, setEntityForm] = useState({ name: '', short_name: '', tax_id: '', is_default: false })

  // Redlines state
  const [rules, setRules] = useState<ReviewRulesSettings | null>(null)

  // Security & Backup state
  const [sec, setSec] = useState<SecuritySettings | null>(null)
  const [pwdForm, setPwdForm] = useState({ password_enabled: false, current_password: '', new_password: '' })

  const loadPresets = async () => {
    setRefreshingPresets(true)
    try {
      const presetRes = await api.listAiPresets()
      setPresets(presetRes.presets)
    } catch {
      // ignore probe error; manual inputs still work
    } finally {
      setRefreshingPresets(false)
    }
  }

  const loadAll = async () => {
    const [aiRes, presetRes, entRes, rulesRes, secRes] = await Promise.all([
      api.getAiSettings(),
      api.listAiPresets().catch(() => ({ presets: [], active_preset_id: null })),
      api.listOurEntities(),
      api.getReviewRules(),
      api.getSecuritySettings(),
    ])
    setAi(aiRes)
    setPresets(presetRes.presets)
    setEntities(entRes)
    setRules(rulesRes)
    setSec(secRes)
    setPwdForm((p) => ({ ...p, password_enabled: secRes.password_enabled }))
  }

  useEffect(() => {
    loadAll().catch((err) => onNotify(`加载配置失败：${err.message}`))
  }, [])

  const matchedPresetId =
    ai && presets.length > 0
      ? presets.find(
          (p) =>
            p.llm_base_url.replace(/\/+$/, '') === ai.llm_base_url.trim().replace(/\/+$/, '') &&
            p.llm_model === ai.llm_model.trim(),
        )?.id ?? 'custom'
      : 'custom'

  const handleApplyPreset = (presetId: string) => {
    if (!ai) return
    const found = presets.find((p) => p.id === presetId)
    if (!found) return
    setAi({
      ...ai,
      llm_mode: found.llm_mode,
      llm_base_url: found.llm_base_url,
      llm_model: found.llm_model,
      llm_timeout_sec: found.recommended_timeout_sec,
      llm_temperature: found.recommended_temperature,
    })
    setTestResult(null)
  }

  const handleModePreset = (mode: 'api' | 'local') => {
    if (!ai) return
    if (mode === 'local') {
      const localOnline =
        presets.find((p) => p.llm_mode === 'local' && p.online) ||
        presets.find((p) => p.llm_mode === 'local')
      setAi({
        ...ai,
        llm_mode: 'local',
        llm_base_url: localOnline?.llm_base_url ?? 'http://127.0.0.1:11434/v1',
        llm_model: localOnline?.llm_model ?? 'qwen2.5:14b',
        llm_timeout_sec: localOnline?.recommended_timeout_sec ?? 120,
      })
    } else {
      setAi({
        ...ai,
        llm_mode: 'api',
        llm_base_url: 'https://api.deepseek.com/v1',
        llm_model: 'deepseek-chat',
        llm_timeout_sec: 90,
      })
    }
  }

  const handleSaveAi = async () => {
    if (!ai) return
    try {
      const saved = await api.updateAiSettings({
        llm_mode: ai.llm_mode,
        llm_base_url: ai.llm_base_url,
        llm_model: ai.llm_model,
        llm_api_key: newApiKey ? newApiKey : null,
        llm_temperature: ai.llm_temperature,
        llm_timeout_sec: ai.llm_timeout_sec,
        mask_pii: ai.mask_pii,
        ocr_engine: ai.ocr_engine,
        remove_red_stamp: ai.remove_red_stamp,
        detect_seal: ai.detect_seal,
        vlm_base_url: ai.vlm_base_url,
        vlm_model: ai.vlm_model,
        vlm_api_key: newVlmKey ? newVlmKey : null,
      })
      setAi(saved)
      setNewApiKey('')
      setNewVlmKey('')
      onConfigChanged()
      onNotify('✅ 大模型与 OCR 配置已保存')
    } catch (err: unknown) {
      onNotify(`保存失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleTestAi = async () => {
    if (!ai) return
    setTesting(true)
    setTestResult(null)
    try {
      const res = await api.testAiSettings({
        llm_mode: ai.llm_mode,
        llm_base_url: ai.llm_base_url,
        llm_model: ai.llm_model,
        llm_api_key: newApiKey || undefined,
      })
      setTestResult(res)
    } catch (err: unknown) {
      setTestResult({
        ok: false,
        latency_ms: 0,
        model: ai.llm_model,
        message: err instanceof Error ? err.message : String(err),
        sample_reply: '',
      })
    } finally {
      setTesting(false)
    }
  }

  const handleAddEntity = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!entityForm.name.trim()) return
    try {
      await api.createOurEntity(entityForm)
      setEntityForm({ name: '', short_name: '', tax_id: '', is_default: false })
      await loadAll()
      onConfigChanged()
      onNotify('✅ 已新增我方签约主体')
    } catch (err: unknown) {
      onNotify(`新增失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleSetDefaultEntity = async (id: number) => {
    try {
      await api.updateOurEntity(id, { is_default: true })
      await loadAll()
      onConfigChanged()
      onNotify('✅ 已更新默认我方主体')
    } catch (err: unknown) {
      onNotify(`操作失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleDeleteEntity = async (id: number) => {
    try {
      await api.deleteOurEntity(id)
      await loadAll()
      onConfigChanged()
      onNotify('已删除该我方主体')
    } catch (err: unknown) {
      onNotify(`删除失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleSaveRules = async () => {
    if (!rules) return
    try {
      const enabledIds = rules.rules.filter((r) => r.enabled).map((r) => r.code)
      const saved = await api.updateReviewRules(enabledIds, rules.custom_preferences_text)
      setRules(saved)
      onNotify('✅ 企业审查红线与偏好已保存')
    } catch (err: unknown) {
      onNotify(`保存失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleSaveSecurity = async () => {
    try {
      const saved = await api.updateSecuritySettings({
        password_enabled: pwdForm.password_enabled,
        current_password: pwdForm.current_password || undefined,
        new_password: pwdForm.new_password || undefined,
      })
      setSec(saved)
      setPwdForm({ password_enabled: saved.password_enabled, current_password: '', new_password: '' })
      onConfigChanged()
      onNotify(saved.password_enabled ? '🔒 本地访问密码锁已更新并生效' : '🔓 已关闭本地访问密码锁')
    } catch (err: unknown) {
      onNotify(`安全设置失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleExportBackup = async () => {
    try {
      const filename = await api.exportBackup()
      onNotify(`📦 已导出一致性热备份包：${filename}`)
    } catch (err: unknown) {
      onNotify(`备份失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  const handleRestoreBackup = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file) return
    try {
      const res = await api.restoreBackup(file)
      await loadAll()
      onConfigChanged()
      onNotify(`♻️ ${res.message}`)
    } catch (err: unknown) {
      onNotify(`恢复失败：${err instanceof Error ? err.message : String(err)}`)
    }
  }

  return (
    <div className="space-y-4">
      {/* Sub Tabs */}
      <div className="flex flex-wrap gap-2 border-b border-slate-200 pb-2">
        {[
          { id: 'ai', label: '大模型与 OCR 配置', icon: Cpu },
          { id: 'entities', label: '我方签约主体管理', icon: Building2 },
          { id: 'rules', label: '企业审查红线库', icon: Scale },
          { id: 'security', label: '本地安全与一键备份', icon: Lock },
        ].map((item) => {
          const Icon = item.icon
          const active = tab === item.id
          return (
            <button
              key={item.id}
              onClick={() => setTab(item.id as SettingsTab)}
              className={`inline-flex items-center gap-2 rounded-lg px-3.5 py-2 text-sm font-semibold transition ${
                active
                  ? 'bg-indigo-600 text-white shadow-sm'
                  : 'bg-white text-slate-600 hover:bg-slate-50 border border-slate-200'
              }`}
            >
              <Icon className="h-4 w-4" />
              {item.label}
            </button>
          )
        })}
      </div>

      {/* TAB 1: AI & OCR */}
      {tab === 'ai' && ai && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
            <div className="flex items-center justify-between gap-2">
              <h3 className="text-base font-bold text-slate-900">文本推理大模型（审查 / 智能比对 / 要素抽取）</h3>
              <button
                type="button"
                onClick={() => loadPresets()}
                disabled={refreshingPresets}
                className="inline-flex items-center gap-1 rounded-md border border-slate-200 bg-slate-50 px-2.5 py-1 text-xs font-semibold text-slate-600 hover:bg-slate-100 disabled:opacity-50"
              >
                <RefreshCw className={`h-3.5 w-3.5 ${refreshingPresets ? 'animate-spin' : ''}`} />
                刷新本地模型
              </button>
            </div>

            {presets.length > 0 && (
              <div className="space-y-2.5 rounded-lg border border-indigo-100 bg-indigo-50/40 p-3.5">
                <div className="flex items-center justify-between">
                  <label className="text-xs font-bold text-indigo-900">快捷模型选择（选择后点击下方“保存配置”生效）</label>
                  <span className="text-[11px] text-indigo-700">支持 Ollama / LM Studio / 云端 API 一键切换</span>
                </div>
                <select
                  value={matchedPresetId}
                  onChange={(e) => {
                    if (e.target.value !== 'custom') handleApplyPreset(e.target.value)
                  }}
                  className="w-full rounded-lg border border-indigo-200 bg-white px-3 py-2 text-sm font-medium text-slate-800 focus:border-indigo-500 focus:outline-none"
                >
                  {presets.map((p) => {
                    const statusText = p.online === true ? '[在线] ' : p.online === false ? '[未启动] ' : '[云端] '
                    return (
                      <option key={p.id} value={p.id}>
                        {statusText}
                        {p.label}
                        {p.badge ? ` · ${p.badge}` : ''}
                      </option>
                    )
                  })}
                  <option value="custom">自定义接口与模型配置</option>
                </select>
                <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                  {presets.slice(0, 2).map((p) => {
                    const selected = matchedPresetId === p.id
                    return (
                      <button
                        key={p.id}
                        type="button"
                        onClick={() => handleApplyPreset(p.id)}
                        className={`rounded-lg border p-2.5 text-left transition ${
                          selected
                            ? 'border-indigo-500 bg-white ring-2 ring-indigo-200'
                            : 'border-slate-200 bg-white/80 hover:border-indigo-300 hover:bg-white'
                        }`}
                      >
                        <div className="flex items-center justify-between gap-1.5">
                          <span className="truncate text-xs font-bold text-slate-900">{p.label.split('（')[0]}</span>
                          <span
                            className={`inline-flex items-center gap-1 rounded-full px-1.5 py-0.5 text-[10px] font-semibold ${
                              p.online === true
                                ? 'bg-emerald-50 text-emerald-700'
                                : p.online === null
                                ? 'bg-indigo-50 text-indigo-700'
                                : 'bg-slate-100 text-slate-500'
                            }`}
                          >
                            <span
                              className={`h-1.5 w-1.5 rounded-full ${
                                p.online === true
                                  ? 'bg-emerald-500'
                                  : p.online === null
                                  ? 'bg-indigo-500'
                                  : 'bg-slate-400'
                              }`}
                            />
                            {p.online === true ? '在线' : p.online === null ? '云端' : '未启动'}
                          </span>
                        </div>
                        <div className="mt-1 line-clamp-1 text-[11px] text-slate-500">{p.description}</div>
                      </button>
                    )
                  })}
                </div>
              </div>
            )}

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">运行模式</label>
              <select
                value={ai.llm_mode}
                onChange={(e) => handleModePreset(e.target.value as 'api' | 'local')}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-indigo-500 focus:outline-none"
              >
                <option value="api">外部云端 API（OpenAI 兼容：DeepSeek / 通义千问 / 智谱等）</option>
                <option value="local">本地私有模型（Ollama / LM Studio / llama.cpp / vLLM）</option>
              </select>
            </div>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">接口地址（Base URL）</label>
              <input
                value={ai.llm_base_url}
                onChange={(e) => setAi({ ...ai, llm_base_url: e.target.value })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
              />
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">模型名称（Model ID）</label>
                <input
                  value={ai.llm_model}
                  onChange={(e) => setAi({ ...ai, llm_model: e.target.value })}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">
                  API Key {ai.llm_has_key ? `（已存：${ai.llm_api_key_masked}）` : '（未配置）'}
                </label>
                <input
                  type="password"
                  value={newApiKey}
                  placeholder={ai.llm_mode === 'local' ? '本地模式可留空' : '留空表示保持原密钥不变'}
                  onChange={(e) => setNewApiKey(e.target.value)}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            </div>

            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">请求超时时间（秒）</label>
                <input
                  type="number"
                  min={10}
                  max={600}
                  value={ai.llm_timeout_sec}
                  onChange={(e) => setAi({ ...ai, llm_timeout_sec: Number(e.target.value) || 90 })}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">采样温度（Temperature）</label>
                <input
                  type="number"
                  min={0}
                  max={1}
                  step={0.05}
                  value={ai.llm_temperature}
                  onChange={(e) => setAi({ ...ai, llm_temperature: Number(e.target.value) })}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
                />
              </div>
            </div>

            <label className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3">
              <div>
                <div className="text-sm font-semibold text-slate-800">外部 API 敏感字段脱敏（可选）</div>
                <div className="text-xs text-slate-500">发送云端前隐藏银行账号、身份证、手机号，返回后本地还原</div>
              </div>
              <input
                type="checkbox"
                checked={ai.mask_pii}
                onChange={(e) => setAi({ ...ai, mask_pii: e.target.checked })}
                className="h-4 w-4 accent-indigo-600"
              />
            </label>

            <div className="flex items-center gap-3 pt-1">
              <button
                onClick={handleSaveAi}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
              >
                保存配置
              </button>
              <button
                onClick={handleTestAi}
                disabled={testing}
                className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
              >
                {testing ? <RefreshCw className="h-4 w-4 animate-spin" /> : <Zap className="h-4 w-4 text-amber-500" />}
                测试模型连通性
              </button>
            </div>

            {testResult && (
              <div
                className={`rounded-lg border p-3 text-xs ${
                  testResult.ok
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                    : 'border-rose-200 bg-rose-50 text-rose-800'
                }`}
              >
                <div className="font-bold">
                  {testResult.ok ? '✅ 测试通过' : '❌ 测试失败'}（耗时 {testResult.latency_ms} ms）
                </div>
                <div className="mt-1">{testResult.message}</div>
                {testResult.sample_reply && <div className="mt-1">模型回复：{testResult.sample_reply}</div>}
              </div>
            )}
          </div>

          {/* OCR Card */}
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
            <h3 className="text-base font-bold text-slate-900">扫描件 OCR 与去红章版面解析</h3>

            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">OCR 引擎（分级可插拔）</label>
              <select
                value={ai.ocr_engine}
                onChange={(e) => setAi({ ...ai, ocr_engine: e.target.value as AiSettings['ocr_engine'] })}
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              >
                <option value="rapidocr">RapidOCR 本地 CPU 引擎（默认 · 零显卡开箱即用）</option>
                <option value="vlm">视觉大模型 VLM（如 Qwen-VL API / 本地 Ollama 视觉模型）</option>
                <option value="paddleocr">PaddleOCR 高精度离线引擎（未安装时自动回退 RapidOCR）</option>
              </select>
            </div>

            <label className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3">
              <div>
                <div className="text-sm font-semibold text-slate-800">红色印章通道抑制（去红章预处理）</div>
                <div className="text-xs text-slate-500">提取 R 通道消除红色公章干扰，恢复被公章压盖的金额与条款正文</div>
              </div>
              <input
                type="checkbox"
                checked={ai.remove_red_stamp}
                onChange={(e) => setAi({ ...ai, remove_red_stamp: e.target.checked })}
                className="h-4 w-4 accent-indigo-600"
              />
            </label>

            <label className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3">
              <div>
                <div className="text-sm font-semibold text-slate-800">归档扫描件红章完整性检测</div>
                <div className="text-xs text-slate-500">归档时检测扫描件是否包含红章，防止误传未盖章打印件</div>
              </div>
              <input
                type="checkbox"
                checked={ai.detect_seal}
                onChange={(e) => setAi({ ...ai, detect_seal: e.target.checked })}
                className="h-4 w-4 accent-indigo-600"
              />
            </label>

            {ai.ocr_engine === 'vlm' && (
              <div className="space-y-3 rounded-lg border border-indigo-100 bg-indigo-50/50 p-3.5">
                <div className="text-xs font-bold text-indigo-800">视觉大模型（VLM）连接配置</div>
                <input
                  value={ai.vlm_base_url}
                  onChange={(e) => setAi({ ...ai, vlm_base_url: e.target.value })}
                  placeholder="VLM Base URL，如 https://dashscope.aliyuncs.com/compatible-mode/v1"
                  className="w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs"
                />
                <div className="grid grid-cols-2 gap-2">
                  <input
                    value={ai.vlm_model}
                    onChange={(e) => setAi({ ...ai, vlm_model: e.target.value })}
                    placeholder="模型名，如 qwen-vl-max"
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 font-mono text-xs"
                  />
                  <input
                    type="password"
                    value={newVlmKey}
                    onChange={(e) => setNewVlmKey(e.target.value)}
                    placeholder={ai.vlm_has_key ? `已存 ${ai.vlm_api_key_masked}` : 'VLM API Key'}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
                  />
                </div>
              </div>
            )}

            <button
              onClick={handleSaveAi}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800"
            >
              保存 OCR 配置
            </button>
          </div>
        </div>
      )}

      {/* TAB 2: OUR ENTITIES */}
      {tab === 'entities' && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm lg:col-span-2">
            <h3 className="mb-3 text-base font-bold text-slate-900">已配置的我方签约主体（主公司 / 关联公司）</h3>
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 bg-slate-50 text-xs text-slate-500">
                <tr>
                  <th className="px-3 py-2.5">公司全称</th>
                  <th className="px-3 py-2.5">税号</th>
                  <th className="px-3 py-2.5">默认主体</th>
                  <th className="px-3 py-2.5 text-right">操作</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {entities.map((ent) => (
                  <tr key={ent.id}>
                    <td className="px-3 py-3 font-semibold text-slate-900">
                      {ent.name}
                      {ent.short_name && <span className="ml-2 text-xs font-normal text-slate-400">({ent.short_name})</span>}
                    </td>
                    <td className="px-3 py-3 font-mono text-xs text-slate-600">{ent.tax_id || '—'}</td>
                    <td className="px-3 py-3">
                      {ent.is_default ? (
                        <span className="rounded-full bg-indigo-50 px-2.5 py-0.5 text-xs font-semibold text-indigo-700">
                          默认主体
                        </span>
                      ) : (
                        <button
                          onClick={() => handleSetDefaultEntity(ent.id)}
                          className="rounded border border-slate-300 px-2 py-0.5 text-xs text-slate-600 hover:bg-slate-50"
                        >
                          设为默认
                        </button>
                      )}
                    </td>
                    <td className="px-3 py-3 text-right">
                      {!ent.is_default && (
                        <button
                          onClick={() => handleDeleteEntity(ent.id)}
                          className="inline-flex items-center gap-1 text-xs text-rose-600 hover:underline"
                        >
                          <Trash2 className="h-3.5 w-3.5" /> 删除
                        </button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <form onSubmit={handleAddEntity} className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-3">
            <h3 className="text-base font-bold text-slate-900">新增我方主体</h3>
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">公司全称 *</label>
              <input
                required
                value={entityForm.name}
                onChange={(e) => setEntityForm({ ...entityForm, name: e.target.value })}
                placeholder="如：星辰科技有限公司"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">简称（可选）</label>
              <input
                value={entityForm.short_name}
                onChange={(e) => setEntityForm({ ...entityForm, short_name: e.target.value })}
                placeholder="如：主公司 / 华东子公司"
                className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
              />
            </div>
            <div>
              <label className="mb-1 block text-xs font-semibold text-slate-600">统一社会信用代码</label>
              <input
                value={entityForm.tax_id}
                onChange={(e) => setEntityForm({ ...entityForm, tax_id: e.target.value })}
                placeholder="91310115..."
                className="w-full rounded-lg border border-slate-300 px-3 py-2 font-mono text-sm"
              />
            </div>
            <label className="flex items-center gap-2 text-sm text-slate-700">
              <input
                type="checkbox"
                checked={entityForm.is_default}
                onChange={(e) => setEntityForm({ ...entityForm, is_default: e.target.checked })}
                className="accent-indigo-600"
              />
              设为默认签约主体
            </label>
            <button
              type="submit"
              className="inline-flex w-full items-center justify-center gap-1.5 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              <Plus className="h-4 w-4" /> 添加主体
            </button>
          </form>
        </div>
      )}

      {/* TAB 3: REDLINE RULES */}
      {tab === 'rules' && rules && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-3">
            <h3 className="text-base font-bold text-slate-900">内置中国商事合同通用红线（YAML 规则引擎）</h3>
            {rules.rules.map((r) => (
              <label
                key={r.code}
                className="flex items-start justify-between gap-3 rounded-lg border border-slate-200 p-3 hover:bg-slate-50"
              >
                <div>
                  <div className="flex items-center gap-2">
                    <span className="font-mono text-xs font-bold text-slate-500">{r.code}</span>
                    <span className="font-semibold text-slate-900">{r.name}</span>
                    <span
                      className={`rounded-full px-2 py-0.5 text-[11px] font-semibold ${
                        r.severity === 'high'
                          ? 'bg-rose-50 text-rose-700'
                          : r.severity === 'medium'
                          ? 'bg-amber-50 text-amber-700'
                          : 'bg-sky-50 text-sky-700'
                      }`}
                    >
                      {r.severity === 'high' ? '高危' : r.severity === 'medium' ? '中危' : '低危'}
                    </span>
                  </div>
                  <div className="mt-1 text-xs text-slate-500">{r.description}</div>
                </div>
                <input
                  type="checkbox"
                  checked={r.enabled}
                  onChange={(e) => {
                    setRules({
                      ...rules,
                      rules: rules.rules.map((x) => (x.code === r.code ? { ...x, enabled: e.target.checked } : x)),
                    })
                  }}
                  className="mt-1 h-4 w-4 accent-indigo-600"
                />
              </label>
            ))}
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm flex flex-col">
            <h3 className="mb-2 text-base font-bold text-slate-900">本公司专属审查偏好（自动注入 AI 审阅上下文）</h3>
            <textarea
              rows={10}
              value={rules.custom_preferences_text}
              onChange={(e) => setRules({ ...rules, custom_preferences_text: e.target.value })}
              className="flex-1 rounded-lg border border-slate-300 p-3 text-sm leading-relaxed focus:border-indigo-500 focus:outline-none"
            />
            <div className="mt-4 flex justify-end">
              <button
                onClick={handleSaveRules}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
              >
                保存红线规则与企业偏好
              </button>
            </div>
          </div>
        </div>
      )}

      {/* TAB 4: SECURITY & BACKUP */}
      {tab === 'security' && sec && (
        <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
            <div className="flex items-center gap-2">
              <ShieldCheck className="h-5 w-5 text-indigo-600" />
              <h3 className="text-base font-bold text-slate-900">本地访问密码锁（可选）</h3>
            </div>
            <label className="flex items-center justify-between rounded-lg border border-slate-200 bg-slate-50 px-3.5 py-3">
              <div>
                <div className="text-sm font-semibold text-slate-800">启用本地密码解锁</div>
                <div className="text-xs text-slate-500">适合多人共用办公电脑的财务环境，开启后需输入密码访问台账</div>
              </div>
              <input
                type="checkbox"
                checked={pwdForm.password_enabled}
                onChange={(e) => setPwdForm({ ...pwdForm, password_enabled: e.target.checked })}
                className="h-4 w-4 accent-indigo-600"
              />
            </label>

            {sec.password_enabled && (
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">当前密码（关闭或修改密码时必填）</label>
                <input
                  type="password"
                  value={pwdForm.current_password}
                  onChange={(e) => setPwdForm({ ...pwdForm, current_password: e.target.value })}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            )}

            {pwdForm.password_enabled && (
              <div>
                <label className="mb-1 block text-xs font-semibold text-slate-600">
                  {sec.has_password ? '新密码（不修改可留空）' : '设置访问密码（至少 4 位）*'}
                </label>
                <input
                  type="password"
                  value={pwdForm.new_password}
                  onChange={(e) => setPwdForm({ ...pwdForm, new_password: e.target.value })}
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
                />
              </div>
            )}

            <button
              onClick={handleSaveSecurity}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-semibold text-white hover:bg-indigo-700"
            >
              应用安全设置
            </button>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm space-y-4">
            <h3 className="text-base font-bold text-slate-900">单机数据一键热备份与安全恢复</h3>
            <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs text-slate-600 space-y-1">
              <div>
                数据目录：<code className="font-mono text-slate-800">{sec.data_dir}</code>
              </div>
              <div>
                当前占用：<b className="tabular-num text-slate-900">{formatBytes(sec.total_data_bytes)}</b>（含原件附件{' '}
                <b className="tabular-num">{sec.file_count}</b> 份）
              </div>
            </div>
            <p className="text-xs leading-relaxed text-slate-500">
              系统通过 SQLite 原生 <code>VACUUM INTO</code> 生成一致性热快照，连同所有合同与付款单原件打包为{' '}
              <code>.zip</code>；恢复前会自动校验数据库完整性并留存恢复前现场。
            </p>
            <div className="flex flex-wrap gap-3">
              <button
                onClick={handleExportBackup}
                className="inline-flex items-center gap-2 rounded-lg bg-emerald-600 px-4 py-2 text-sm font-semibold text-white hover:bg-emerald-700"
              >
                <Download className="h-4 w-4" /> 一键打包备份 (.zip)
              </button>
              <label className="inline-flex cursor-pointer items-center gap-2 rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-semibold text-slate-700 hover:bg-slate-50">
                <Upload className="h-4 w-4" /> 从备份包恢复
                <input type="file" accept=".zip" onChange={handleRestoreBackup} className="hidden" />
              </label>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
