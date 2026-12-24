import { useEffect, useMemo, useState } from 'react'
import {
  AlertTriangle,
  Calculator,
  CheckCircle2,
  FileText,
  Loader2,
  RotateCcw,
  Save,
  ShieldAlert,
  Sparkles,
  Upload,
  Users,
  X,
} from 'lucide-react'

const GRADE_KEYS = ['A', 'B', 'C', 'D', 'E', 'F']
const GRADE_HINT = {
  A: 'SS + Full + Jel (1.0)',
  B: 'SS + NoFull + Jel (0.75)',
  C: 'NoSS + Jel (0.5)',
  D: 'SS + Full + NoJel (0.5)',
  E: 'SS + NoFull + NoJel (0.25)',
  F: 'Kosong (0)',
}

async function reqJson(url, options = {}) {
  const res = await fetch(url, options)
  const data = await res.json().catch(() => ({}))
  if (!res.ok) {
    throw new Error(data.detail || `Request gagal (${res.status})`)
  }
  return data
}

export default function SapPanel({ courseId, courseName, onClose, onSaved }) {
  const [tab, setTab] = useState('calc') // 'calc' | 'roster'
  const [templates, setTemplates] = useState([])
  const [selectedKey, setSelectedKey] = useState('')
  const [items, setItems] = useState([])
  const [rowCounts, setRowCounts] = useState({})
  const [rowNotes, setRowNotes] = useState({})
  const [feedbackScore, setFeedbackScore] = useState(0)
  const [penaltyPoints, setPenaltyPoints] = useState(0)
  const [calcResult, setCalcResult] = useState(null)

  const [pdfFile, setPdfFile] = useState(null)
  const [pdfNimOverride, setPdfNimOverride] = useState('')
  const [assumeExplanationOk, setAssumeExplanationOk] = useState(false)
  const [analyzingPdf, setAnalyzingPdf] = useState(false)
  const [saving, setSaving] = useState(false)
  const [aiResult, setAiResult] = useState(null)

  const [roster, setRoster] = useState([])
  const [checkNim, setCheckNim] = useState('')
  const [checkSapId, setCheckSapId] = useState('')
  const [checkResult, setCheckResult] = useState(null)

  const [loading, setLoading] = useState(false)
  const [message, setMessage] = useState(null)

  const notify = (text, type = 'ok') => {
    setMessage({ text, type })
    setTimeout(() => setMessage(null), 4000)
  }

  useEffect(() => {
    reqJson('/api/sap/templates')
      .then((list) => {
        setTemplates(list)
        if (list.length > 0) setSelectedKey(list[0].key)
      })
      .catch((e) => notify(e.message, 'error'))
  }, [])

  useEffect(() => {
    if (!selectedKey) return
    setLoading(true)
    reqJson(`/api/sap/templates/${encodeURIComponent(selectedKey)}`)
      .then((res) => {
        setItems(res.items || [])
        setRowCounts({})
        setRowNotes({})
        setFeedbackScore(0)
        setPenaltyPoints(0)
        setCalcResult(null)
        setAiResult(null)
        setPdfFile(null)
      })
      .catch((e) => notify(e.message, 'error'))
      .finally(() => setLoading(false))
  }, [selectedKey])

  const loadRoster = () => {
    if (!courseId) return
    reqJson(`/api/courses/${courseId}/roster`)
      .then(setRoster)
      .catch((e) => notify(e.message, 'error'))
  }

  useEffect(() => {
    if (tab === 'roster') loadRoster()
  }, [tab, courseId])

  const hasFeedback = useMemo(() => items.some((i) => i.is_feedback), [items])

  const buildRowsPayload = (counts = rowCounts) =>
    items
      .map((item, index) => ({ item, index }))
      .filter(({ item }) => !item.is_feedback)
      .map(({ index }) => ({
        index,
        A: Number(counts[index]?.A || 0),
        B: Number(counts[index]?.B || 0),
        C: Number(counts[index]?.C || 0),
        D: Number(counts[index]?.D || 0),
        E: Number(counts[index]?.E || 0),
        F: Number(counts[index]?.F || 0),
      }))

  const runCalculate = async (nextCounts = rowCounts, nextFb = feedbackScore, nextPen = penaltyPoints) => {
    if (!selectedKey || items.length === 0) return
    try {
      const result = await reqJson('/api/sap/calculate', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          template_key: selectedKey,
          rows: buildRowsPayload(nextCounts),
          feedback_score: Number(nextFb || 0),
          penalty_points: Number(nextPen || 0),
        }),
      })
      setCalcResult(result)
    } catch (e) {
      notify(e.message, 'error')
    }
  }

  const updateCell = (idx, grade, rawValue) => {
    const val = Math.max(0, parseInt(rawValue || '0', 10) || 0)
    const next = {
      ...rowCounts,
      [idx]: { ...(rowCounts[idx] || {}), [grade]: val },
    }
    setRowCounts(next)
    runCalculate(next, feedbackScore, penaltyPoints)
  }

  const fillAllA = () => {
    const next = {}
    items.forEach((item, idx) => {
      if (!item.is_feedback) {
        next[idx] = { A: item.jumlah_ss, B: 0, C: 0, D: 0, E: 0, F: 0 }
      }
    })
    const nextFb = hasFeedback ? 5 : 0
    setRowCounts(next)
    setRowNotes({})
    setFeedbackScore(nextFb)
    runCalculate(next, nextFb, penaltyPoints)
  }

  const resetAll = () => {
    setRowCounts({})
    setRowNotes({})
    setFeedbackScore(0)
    setPenaltyPoints(0)
    setAiResult(null)
    setPdfFile(null)
    runCalculate({}, 0, 0)
  }

  const handleAnalyzePdf = async (e) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || !selectedKey) return

    setPdfFile(file)
    const form = new FormData()
    form.append('file', file)
    form.append('template_key', selectedKey)
    if (courseId) form.append('course_id', String(courseId))
    if (pdfNimOverride.trim()) form.append('nim_override', pdfNimOverride.trim())
    form.append('assume_explanation_ok', String(assumeExplanationOk))

    setAnalyzingPdf(true)
    setAiResult(null)
    try {
      const res = await reqJson('/api/sap/analyze-pdf', {
        method: 'POST',
        body: form,
      })

      const nextCounts = {}
      const nextNotes = {}
      for (const row of res.rows || []) {
        nextCounts[row.index] = {
          A: Number(row.A || 0),
          B: Number(row.B || 0),
          C: Number(row.C || 0),
          D: Number(row.D || 0),
          E: Number(row.E || 0),
          F: Number(row.F || 0),
        }
        if (row.note) nextNotes[row.index] = row.note
      }

      const nextFb = Number(res.suggested_feedback_score || 0)
      const nextPen = Number(res.suggested_penalty || 0)

      setRowCounts(nextCounts)
      setRowNotes(nextNotes)
      setFeedbackScore(nextFb)
      setPenaltyPoints(nextPen)
      setCalcResult(res.calculation || null)
      setAiResult(res)

      notify(`Analisis AI selesai (${res.analyzed_pages}/${res.total_pages} halaman) — Nilai: ${(res.calculation?.final_score ?? 0).toFixed(2)}`)
    } catch (err) {
      notify(err.message, 'error')
    } finally {
      setAnalyzingPdf(false)
    }
  }

  const handleSaveToModule = async () => {
    if (!courseId || !selectedKey || !pdfFile) {
      notify('Upload file PDF praktikan terlebih dahulu.', 'error')
      return
    }
    const notesParts = []
    if (aiResult && !aiResult.filename_check?.filename_ok) {
      notesParts.push('Format nama file tidak sesuai aturan (-7)')
    }
    if (aiResult?.non_fullscreen_pages?.length > 0) {
      notesParts.push(`SS tidak full screen: Hal ${aiResult.non_fullscreen_pages.join(', ')} (-1)`)
    }

    const form = new FormData()
    form.append('file', pdfFile)
    form.append('course_id', String(courseId))
    form.append('template_key', selectedKey)
    form.append('rows_json', JSON.stringify(buildRowsPayload()))
    form.append('row_notes_json', JSON.stringify(rowNotes))
    form.append('feedback_score', String(feedbackScore || 0))
    form.append('penalty_points', String(penaltyPoints || 0))
    form.append('penalty_note', notesParts.join(' · '))
    form.append('nim', pdfNimOverride.trim() || aiResult?.detected_nim || '')
    form.append('student_name', aiResult?.roster_check?.name || '')
    form.append('class_name', aiResult?.roster_check?.class_name || '')
    form.append('primary_sap_user_id', aiResult?.primary_sap_user_id || '')
    form.append('non_fullscreen_pages_json', JSON.stringify(aiResult?.non_fullscreen_pages || []))
    form.append('summary', aiResult?.summary || '')

    setSaving(true)
    try {
      const res = await reqJson('/api/sap/save-submission', {
        method: 'POST',
        body: form,
      })
      notify(`Tersimpan ke modul "${res.assignment_title}" — Nilai ${res.final_score}`)
      if (onSaved) {
        onSaved(res.assignment_id, res.submission_id)
      }
    } catch (err) {
      notify(err.message, 'error')
    } finally {
      setSaving(false)
    }
  }

  const handleUploadCsv = async (e) => {
    const file = e.target.files?.[0]
    e.target.value = ''
    if (!file || !courseId) return
    const form = new FormData()
    form.append('file', file)
    setLoading(true)
    try {
      const res = await reqJson(`/api/courses/${courseId}/roster/upload`, {
        method: 'POST',
        body: form,
      })
      notify(`CSV masuk: ${res.inserted} baru, ${res.updated} diperbarui (${res.delimiter_used})`)
      loadRoster()
    } catch (err) {
      notify(err.message, 'error')
    } finally {
      setLoading(false)
    }
  }

  const handleCheckSap = async (e) => {
    e.preventDefault()
    if (!courseId || !checkNim.trim()) return
    try {
      const qs = new URLSearchParams({
        nim: checkNim.trim(),
        sap_user_id: checkSapId.trim(),
      })
      const res = await reqJson(`/api/courses/${courseId}/roster/check?${qs}`)
      setCheckResult(res)
    } catch (err) {
      notify(err.message, 'error')
    }
  }

  const scoreByIndex = useMemo(() => {
    const map = {}
    for (const b of calcResult?.breakdown || []) map[b.index] = b
    return map
  }, [calcResult])

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4 backdrop-blur-[1px]">
      <div className="flex max-h-[92vh] w-full max-w-5xl flex-col overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-xl">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-slate-200 px-5 py-3.5">
          <div>
            <h2 className="text-sm font-semibold text-slate-900">SAP Generator & Roster Check</h2>
            <p className="text-xs text-slate-500">
              {courseName || 'Pilih mata kuliah'} · Kalkulator deterministik A–F & verifikasi akun SAP
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div className="flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setTab('calc')}
                className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition ${
                  tab === 'calc' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-500 hover:text-slate-800'
                }`}
              >
                <Calculator className="h-3.5 w-3.5" />
                Kalkulator A–F
              </button>
              <button
                type="button"
                onClick={() => setTab('roster')}
                className={`flex items-center gap-1.5 rounded-md px-3 py-1 font-medium transition ${
                  tab === 'roster' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-500 hover:text-slate-800'
                }`}
              >
                <Users className="h-3.5 w-3.5" />
                Roster & Cek SAP
              </button>
            </div>
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-700"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        </div>

        {message && (
          <div
            className={`mx-5 mt-3 rounded-lg border px-3 py-2 text-xs ${
              message.type === 'error'
                ? 'border-rose-200 bg-rose-50 text-rose-700'
                : 'border-emerald-200 bg-emerald-50 text-emerald-700'
            }`}
          >
            {message.text}
          </div>
        )}

        {/* Body */}
        {tab === 'calc' ? (
          <>
            <div className="border-b border-slate-100 bg-slate-50/60 px-5 py-3 space-y-2.5">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <select
                  value={selectedKey}
                  onChange={(e) => setSelectedKey(e.target.value)}
                  className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 outline-none focus:border-slate-400"
                >
                  {templates.map((t) => (
                    <option key={t.key} value={t.key}>
                      {t.key} ({t.item_count} item · {t.total_ss} SS · Maks {t.total_max})
                    </option>
                  ))}
                </select>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={fillAllA}
                    className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <Sparkles className="h-3.5 w-3.5" />
                    Isi Semua A
                  </button>
                  <button
                    type="button"
                    onClick={resetAll}
                    className="flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
                  >
                    <RotateCcw className="h-3.5 w-3.5" />
                    Reset
                  </button>
                </div>
              </div>

              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-200 bg-white px-3 py-2">
                <div className="flex flex-wrap items-center gap-3 text-xs">
                  <span className="inline-flex items-center gap-1.5 font-medium text-slate-800">
                    <FileText className="h-3.5 w-3.5 text-slate-500" />
                    Auto-Fill AI dari PDF
                  </span>
                  <input
                    value={pdfNimOverride}
                    onChange={(e) => setPdfNimOverride(e.target.value)}
                    placeholder="NIM opsional (otomatis dari nama file)"
                    className="w-52 rounded-md border border-slate-200 px-2 py-1 text-[11px] outline-none focus:border-slate-400"
                  />
                  <label className="flex cursor-pointer items-center gap-1.5 text-[11px] text-slate-600">
                    <input
                      type="checkbox"
                      checked={assumeExplanationOk}
                      onChange={(e) => setAssumeExplanationOk(e.target.checked)}
                      className="rounded border-slate-300"
                    />
                    Penjelasan tidak wajib (SS full = A)
                  </label>
                </div>

                <label
                  className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800 ${
                    analyzingPdf ? 'pointer-events-none opacity-60' : ''
                  }`}
                >
                  {analyzingPdf ? (
                    <>
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                      Menganalisis PDF...
                    </>
                  ) : (
                    <>
                      <Upload className="h-3.5 w-3.5" />
                      Upload PDF Praktikan
                    </>
                  )}
                  <input
                    type="file"
                    accept=".pdf"
                    onChange={handleAnalyzePdf}
                    disabled={analyzingPdf}
                    className="hidden"
                  />
                </label>
              </div>
            </div>

            <div className="flex-1 overflow-auto px-5 py-3">
              {aiResult && (
                <div className="mb-3 rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs space-y-2">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-slate-900">Hasil Deteksi AI:</span>
                    <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 font-mono text-[11px] text-slate-700">
                      User ID: {aiResult.primary_sap_user_id || 'tidak terdeteksi'}
                    </span>
                    <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 font-mono text-[11px] text-slate-700">
                      NIM: {aiResult.detected_nim || '-'}
                    </span>
                    {!aiResult.filename_check?.filename_ok && (
                      <span className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                        <AlertTriangle className="h-3 w-3" /> Nama file tidak sesuai (-7)
                      </span>
                    )}
                    {aiResult.non_fullscreen_pages?.length > 0 && (
                      <span className="inline-flex items-center gap-1 rounded-md border border-amber-200 bg-amber-50 px-2 py-0.5 text-[11px] font-medium text-amber-800">
                        <AlertTriangle className="h-3 w-3" /> Tidak full screen: Hal{' '}
                        {aiResult.non_fullscreen_pages.join(', ')} (-1)
                      </span>
                    )}
                  </div>

                  {aiResult.roster_check && (
                    <div
                      className={`flex items-start gap-2 rounded-lg border px-2.5 py-1.5 text-[11px] ${
                        aiResult.roster_check.is_mismatch
                          ? 'border-rose-200 bg-rose-50 text-rose-800'
                          : aiResult.roster_check.status === 'match'
                          ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                          : 'border-slate-200 bg-white text-slate-700'
                      }`}
                    >
                      {aiResult.roster_check.is_mismatch ? (
                        <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      ) : aiResult.roster_check.status === 'match' ? (
                        <CheckCircle2 className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                      ) : (
                        <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0 text-amber-500" />
                      )}
                      <div>
                        <span className="font-medium">{aiResult.roster_check.message}</span>
                        {aiResult.roster_check.name && (
                          <span className="ml-1.5 opacity-80">
                            · {aiResult.roster_check.name} ({aiResult.roster_check.class_name || '-'})
                          </span>
                        )}
                      </div>
                    </div>
                  )}

                  {aiResult.summary && <p className="text-[11px] leading-relaxed text-slate-600">{aiResult.summary}</p>}
                </div>
              )}

              {loading ? (
                <div className="flex items-center justify-center py-16 text-xs text-slate-500">
                  <Loader2 className="mr-2 h-4 w-4 animate-spin" /> Memuat template...
                </div>
              ) : (
                <table className="w-full border-collapse text-left text-xs">
                  <thead className="sticky top-0 bg-white">
                    <tr className="border-b border-slate-200 text-slate-500">
                      <th className="py-2 pr-3 font-medium">Task / Poin</th>
                      <th className="px-2 py-2 text-center font-medium">SS</th>
                      <th className="px-2 py-2 text-center font-medium">Maks</th>
                      {GRADE_KEYS.map((g) => (
                        <th key={g} className="px-1.5 py-2 text-center font-medium" title={GRADE_HINT[g]}>
                          {g}
                        </th>
                      ))}
                      <th className="py-2 pl-3 text-right font-medium">Skor</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {items.map((item, idx) => {
                      const b = scoreByIndex[idx]
                      const over = b && !item.is_feedback && b.filled_ss > item.jumlah_ss
                      return (
                        <tr key={idx} className={over ? 'bg-amber-50/70' : 'hover:bg-slate-50/60'}>
                          <td className="py-2 pr-3">
                            <div className="font-medium text-slate-800">{item.label}</div>
                            {rowNotes[idx] && (
                              <div className="mt-0.5 text-[10px] text-slate-400">{rowNotes[idx]}</div>
                            )}
                          </td>
                          <td className="tabular-nums px-2 py-2 text-center text-slate-600">
                            {item.is_feedback ? '—' : item.jumlah_ss}
                          </td>
                          <td className="tabular-nums px-2 py-2 text-center text-slate-600">{item.nilai_maks}</td>
                          {item.is_feedback ? (
                            <td colSpan={6} className="px-2 py-1.5 text-center">
                              <input
                                type="number"
                                min="0"
                                max={item.nilai_maks}
                                step="0.5"
                                value={feedbackScore}
                                onChange={(e) => {
                                  const v = Number(e.target.value || 0)
                                  setFeedbackScore(v)
                                  runCalculate(rowCounts, v, penaltyPoints)
                                }}
                                className="tabular-nums w-24 rounded-md border border-slate-200 px-2 py-1 text-center text-xs outline-none focus:border-slate-400"
                              />
                              <span className="ml-2 text-[11px] text-slate-400">0–{item.nilai_maks}</span>
                            </td>
                          ) : (
                            GRADE_KEYS.map((g) => (
                              <td key={g} className="px-1 py-1.5 text-center">
                                <input
                                  type="number"
                                  min="0"
                                  value={rowCounts[idx]?.[g] ?? ''}
                                  placeholder="0"
                                  onChange={(e) => updateCell(idx, g, e.target.value)}
                                  className="tabular-nums w-11 rounded-md border border-slate-200 px-1 py-1 text-center text-xs outline-none focus:border-slate-400"
                                />
                              </td>
                            ))
                          )}
                          <td className="tabular-nums py-2 pl-3 text-right font-semibold text-slate-900">
                            {b ? b.score.toFixed(2) : '0.00'}
                          </td>
                        </tr>
                      )
                    })}
                  </tbody>
                </table>
              )}

              {calcResult?.warnings?.length > 0 && (
                <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                  <div className="mb-1 flex items-center gap-1.5 font-semibold">
                    <AlertTriangle className="h-3.5 w-3.5" /> Peringatan jumlah SS
                  </div>
                  <ul className="list-disc pl-5">
                    {calcResult.warnings.map((w, i) => (
                      <li key={i}>{w}</li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {/* Footer totals + Simpan ke Modul */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-slate-200 bg-slate-50 px-5 py-3">
              <div className="flex items-center gap-2 text-xs">
                <label className="text-slate-600">Penalti (poin):</label>
                <input
                  type="number"
                  min="0"
                  step="1"
                  value={penaltyPoints}
                  onChange={(e) => {
                    const v = Math.max(0, Number(e.target.value || 0))
                    setPenaltyPoints(v)
                    runCalculate(rowCounts, feedbackScore, v)
                  }}
                  className="tabular-nums w-20 rounded-md border border-slate-200 bg-white px-2 py-1 text-center outline-none focus:border-slate-400"
                />
                <span className="text-[11px] text-slate-400">7 salah nama · 1 no full · 5 telat</span>
              </div>

              <div className="flex items-center gap-5 text-xs">
                <div>
                  <span className="text-slate-500">Skor Awal</span>
                  <p className="tabular-nums text-sm font-semibold text-slate-800">
                    {(calcResult?.raw_total ?? 0).toFixed(2)}
                  </p>
                </div>
                <div>
                  <span className="text-slate-500">Nilai Akhir</span>
                  <p className="tabular-nums text-lg font-bold text-slate-900">
                    {(calcResult?.final_score ?? 0).toFixed(2)}
                  </p>
                </div>
                <button
                  type="button"
                  onClick={handleSaveToModule}
                  disabled={saving || !pdfFile || !courseId}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3.5 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
                >
                  {saving ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Save className="h-3.5 w-3.5" />}
                  Simpan ke Modul
                </button>
              </div>
            </div>
          </>
        ) : (
          <div className="flex-1 overflow-auto p-5">
            <div className="grid gap-4 md:grid-cols-2">
              <div className="rounded-xl border border-slate-200 bg-slate-50/50 p-4">
                <h3 className="text-xs font-semibold text-slate-900">1. Import CSV Roster Mahasiswa</h3>
                <p className="mt-1 text-[11px] text-slate-500">
                  Header yang dikenali: <code>NIM, Nama, Kelas, User ID SAP</code> (pemisah koma atau titik koma).
                </p>
                <label className="mt-3 inline-flex cursor-pointer items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800">
                  <Upload className="h-3.5 w-3.5" />
                  Pilih File CSV
                  <input type="file" accept=".csv" onChange={handleUploadCsv} className="hidden" />
                </label>
              </div>

              <form onSubmit={handleCheckSap} className="rounded-xl border border-slate-200 bg-slate-50/50 p-4">
                <h3 className="text-xs font-semibold text-slate-900">2. Cek Kecocokan User ID SAP</h3>
                <div className="mt-2.5 flex flex-wrap gap-2">
                  <input
                    value={checkNim}
                    onChange={(e) => setCheckNim(e.target.value)}
                    placeholder="NIM (misal 102042500122)"
                    className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-slate-400"
                  />
                  <input
                    value={checkSapId}
                    onChange={(e) => setCheckSapId(e.target.value)}
                    placeholder="User ID SAP (misal 05SCM5K-15)"
                    className="flex-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs outline-none focus:border-slate-400"
                  />
                  <button
                    type="submit"
                    className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-800 hover:bg-slate-100"
                  >
                    Cek
                  </button>
                </div>

                {checkResult && (
                  <div
                    className={`mt-3 flex items-start gap-2 rounded-lg border px-3 py-2 text-xs ${
                      checkResult.is_mismatch
                        ? 'border-rose-200 bg-rose-50 text-rose-800'
                        : checkResult.status === 'match'
                        ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                        : 'border-slate-200 bg-white text-slate-700'
                    }`}
                  >
                    {checkResult.is_mismatch ? (
                      <ShieldAlert className="mt-0.5 h-4 w-4 shrink-0" />
                    ) : checkResult.status === 'match' ? (
                      <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0" />
                    ) : (
                      <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-amber-500" />
                    )}
                    <div>
                      <p className="font-medium">{checkResult.message}</p>
                      {checkResult.name && (
                        <p className="text-[11px] opacity-80">
                          {checkResult.name} ({checkResult.class_name || '-'})
                        </p>
                      )}
                    </div>
                  </div>
                )}
              </form>
            </div>

            <div className="mt-5">
              <div className="mb-2 flex items-center justify-between">
                <h3 className="text-xs font-semibold text-slate-900">
                  Daftar Roster Tersimpan ({roster.length})
                </h3>
              </div>
              {roster.length === 0 ? (
                <div className="rounded-xl border border-dashed border-slate-200 py-8 text-center text-xs text-slate-400">
                  Belum ada data roster pada mata kuliah ini. Upload file CSV di atas untuk mulai.
                </div>
              ) : (
                <div className="overflow-auto rounded-xl border border-slate-200">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-200 bg-slate-50 text-slate-500">
                      <tr>
                        <th className="px-3 py-2 font-medium">NIM</th>
                        <th className="px-3 py-2 font-medium">Nama</th>
                        <th className="px-3 py-2 font-medium">Kelas</th>
                        <th className="px-3 py-2 font-medium">User ID SAP</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-100">
                      {roster.map((r) => (
                        <tr key={r.id} className="hover:bg-slate-50/60">
                          <td className="tabular-nums px-3 py-2 text-slate-700">{r.nim}</td>
                          <td className="px-3 py-2 font-medium text-slate-800">{r.name}</td>
                          <td className="px-3 py-2 text-slate-600">{r.class_name || '-'}</td>
                          <td className="px-3 py-2 font-mono text-slate-700">{r.sap_user_id || '-'}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  )
}