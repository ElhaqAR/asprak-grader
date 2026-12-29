import { useEffect, useMemo, useRef, useState } from 'react'
import {
  AlertCircle,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Download,
  FileText,
  Loader2,
  Plus,
  RefreshCw,
  Save,
  Sparkles,
  Upload,
  X,
  ZoomIn,
  ZoomOut,
  Pencil,
  Trash2,
} from 'lucide-react'
import { api } from './api'
import SapPanel from './SapPanel'

const STATUS_STYLE = {
  pending: 'bg-slate-100 text-slate-600 border-slate-200',
  graded: 'bg-amber-50 text-amber-700 border-amber-200',
  reviewed: 'bg-emerald-50 text-emerald-700 border-emerald-200',
}

const SAP_GRADES = [
  { key: 'A', label: 'A (1)', weight: 1.0 },
  { key: 'B', label: 'B (0,75)', weight: 0.75 },
  { key: 'C', label: 'C (0,5)', weight: 0.5 },
  { key: 'D', label: 'D (0,5)', weight: 0.5 },
  { key: 'E', label: 'E (0,25)', weight: 0.25 },
  { key: 'F', label: 'F (0)', weight: 0.0 },
]

function emptySapCounts() {
  return { A: 0, B: 0, C: 0, D: 0, E: 0, F: 0 }
}

function parseSapReason(reason) {
  const counts = emptySapCounts()
  if (!reason) return { counts, note: '' }
  const text = String(reason).trim()
  const parts = text.split(' · ')
  const head = parts[0] || ''
  const isPrefix = /^(?:[A-F]\s*:\s*\d+(?:\s*,\s*[A-F]\s*:\s*\d+)*|Kosong)$/i.test(head.trim())
  if (isPrefix) {
    for (const m of head.matchAll(/([A-F])\s*:\s*(\d+)/gi)) {
      counts[m[1].toUpperCase()] = Math.max(0, Number(m[2]) || 0)
    }
    return { counts, note: parts.slice(1).join(' · ').trim() }
  }
  for (const m of text.matchAll(/\b([A-F])\s*:\s*(\d+)\b/gi)) {
    counts[m[1].toUpperCase()] = Math.max(0, Number(m[2]) || 0)
  }
  return { counts, note: text }
}

function calcSapItemScore(counts, jumlahSs, nilaiMaks) {
  if (!jumlahSs || jumlahSs <= 0) return 0
  const perSs = Number(nilaiMaks || 0) / Number(jumlahSs)
  const total = SAP_GRADES.reduce((sum, g) => sum + perSs * g.weight * Number(counts?.[g.key] || 0), 0)
  return Number(Math.min(total, Number(nilaiMaks || 0)).toFixed(2))
}

function parseAI(raw) {
  if (!raw) return null
  try {
    return JSON.parse(raw)
  } catch {
    return null
  }
}

export default function App() {
  const [courses, setCourses] = useState([])
  const [assignments, setAssignments] = useState([])
  const [submissions, setSubmissions] = useState([])

  const [selectedCourseId, setSelectedCourseId] = useState(null)
  const [selectedAssignmentId, setSelectedAssignmentId] = useState(null)
  const [selectedSubId, setSelectedSubId] = useState(null)

  const [pageNum, setPageNum] = useState(1)
  const [pageEnd, setPageEnd] = useState(false)
  const [zoomed, setZoomed] = useState(false)
  const [codeData, setCodeData] = useState(null)
  const [centerTab, setCenterTab] = useState('pdf') // 'pdf' | 'code'
  const [expectedId, setExpectedId] = useState('')
  const [isLateUpload, setIsLateUpload] = useState(false)

  const [scoreDrafts, setScoreDrafts] = useState({})
  const [sapCountDrafts, setSapCountDrafts] = useState({})
  const [sapTemplateKeys, setSapTemplateKeys] = useState([])
  const [sapTemplateItems, setSapTemplateItems] = useState([])
  const [noteDraft, setNoteDraft] = useState('')
  const [penaltyDraft, setPenaltyDraft] = useState(0)

  const [busy, setBusy] = useState('')
  const [autoGradeProgress, setAutoGradeProgress] = useState(null)
  const [skippedUploadNotice, setSkippedUploadNotice] = useState([])
  const [toast, setToast] = useState(null)
  const [showCourseModal, setShowCourseModal] = useState(false)
  const [showAssignmentModal, setShowAssignmentModal] = useState(false)
  const [editingAssignment, setEditingAssignment] = useState(null)

  const [showSapPanel, setShowSapPanel] = useState(false)

  const fileInputRef = useRef(null)

  const showToast = (message, type = 'ok') => {
    setToast({ message, type })
    setTimeout(() => setToast(null), 3500)
  }

  const loadCourses = async (keepId) => {
    try {
      const data = await api.getCourses()
      setCourses(data)
      if (data.length > 0 && !keepId) setSelectedCourseId(data[0].id)
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  const loadAssignments = async (courseId, keepAssignmentId) => {
    if (!courseId) {
      setAssignments([])
      setSelectedAssignmentId(null)
      return []
    }
    try {
      const data = await api.getAssignments(courseId)
      setAssignments(data)
      if (keepAssignmentId && data.some((a) => a.id === keepAssignmentId)) {
        setSelectedAssignmentId(keepAssignmentId)
      } else {
        setSelectedAssignmentId(data[0]?.id ?? null)
      }
      return data
    } catch (e) {
      showToast(e.message, 'error')
      return []
    }
  }

  const loadSubmissions = async (assignmentId, keepSubId) => {
    if (!assignmentId) {
      setSubmissions([])
      setSelectedSubId(null)
      return
    }
    try {
      const data = await api.getSubmissions(assignmentId)
      setSubmissions(data)
      if (keepSubId && data.some((s) => s.id === keepSubId)) {
        setSelectedSubId(keepSubId)
      } else {
        setSelectedSubId(data[0]?.id ?? null)
      }
    } catch (e) {
      showToast(e.message, 'error')
    }
  }

  useEffect(() => {
    loadCourses()
    api
      .getSapTemplates()
      .then((list) => setSapTemplateKeys((list || []).map((t) => t.key)))
      .catch(() => setSapTemplateKeys([]))
  }, [])

  useEffect(() => {
    loadAssignments(selectedCourseId)
  }, [selectedCourseId])

  useEffect(() => {
    loadSubmissions(selectedAssignmentId)
  }, [selectedAssignmentId])

  const activeCourse = useMemo(
    () => courses.find((c) => c.id === selectedCourseId) || null,
    [courses, selectedCourseId]
  )
  const activeAssignment = useMemo(
    () => assignments.find((a) => a.id === selectedAssignmentId) || null,
    [assignments, selectedAssignmentId]
  )
  const activeSub = useMemo(
    () => submissions.find((s) => s.id === selectedSubId) || null,
    [submissions, selectedSubId]
  )
  const activeAI = useMemo(() => parseAI(activeSub?.ai_raw_json), [activeSub])

  const criteria = useMemo(
    () => [...(activeAssignment?.criteria || [])].sort((a, b) => a.order_index - b.order_index),
    [activeAssignment]
  )

  const isSapAssignment = useMemo(() => {
    const title = (activeAssignment?.title || '').trim()
    return Boolean(title && sapTemplateKeys.includes(title))
  }, [activeAssignment?.title, sapTemplateKeys])

  useEffect(() => {
    let active = true
    const title = (activeAssignment?.title || '').trim()
    if (!isSapAssignment || !title) {
      setSapTemplateItems([])
      return
    }
    api
      .getSapTemplate(title)
      .then((res) => {
        if (!active) return
        setSapTemplateItems(Array.isArray(res?.items) ? res.items : Array.isArray(res) ? res : [])
      })
      .catch(() => {
        if (active) setSapTemplateItems([])
      })
    return () => {
      active = false
    }
  }, [isSapAssignment, activeAssignment?.title])

  useEffect(() => {
    setPageNum(1)
    setPageEnd(false)
    setZoomed(false)
    setPenaltyDraft(activeSub?.auto_penalty_score ?? 0)
    if (!activeSub) {
      setScoreDrafts({})
      setSapCountDrafts({})
      setNoteDraft('')
      setPenaltyDraft(0)
      return
    }
    const drafts = {}
    const countDrafts = {}
    for (const sc of activeSub.scores || []) {
      drafts[sc.criterion_id] = sc.final_score ?? sc.ai_score ?? 0
      countDrafts[sc.criterion_id] = parseSapReason(sc.ai_reason).counts
    }
    setScoreDrafts(drafts)
    setSapCountDrafts(countDrafts)
    setNoteDraft(activeSub.assistant_note || '')
  }, [activeSub?.id, activeSub?.status, activeSub?.ai_raw_json])

  useEffect(() => {
  let active = true
  if (!activeSub || activeSub.status === 'pending') {
    setCodeData(null)
    setCenterTab('pdf')
    return
  }
  api
    .getSubmissionCode(activeSub.id)
    .then((res) => {
      if (!active) return
      if (res?.has_code) {
        setCodeData(res)
        setCenterTab('code')
      } else {
        setCodeData(null)
        setCenterTab('pdf')
      }
    })
    .catch(() => {
      if (active) setCodeData(null)
    })
  return () => {
    active = false
  }
}, [activeSub?.id, activeSub?.status, activeSub?.ai_raw_json])

  const previewFinalScore = useMemo(() => {
    if (!activeSub) return 0
    const raw = criteria.reduce((sum, c) => {
      const val = Number(scoreDrafts[c.id] ?? 0)
      return sum + val * Number(c.weight ?? 1)
    }, 0)
    return Math.max(0, Number((raw - Math.max(0, Number(penaltyDraft || 0))).toFixed(2)))
  }, [activeSub, criteria, scoreDrafts, penaltyDraft])

  const handleUpload = async (e) => {
    const files = Array.from(e.target.files || [])
    if (!files.length || !selectedCourseId) return

    const hasZip = files.some((f) => f.name.toLowerCase().endsWith('.zip'))
    const courseLooksSap =
      isSapAssignment ||
      !selectedAssignmentId ||
      /sap|enterprise|\bse\b/i.test(`${activeCourse?.code || ''} ${activeCourse?.name || ''}`)
    const useSapMultiZip = Boolean(courseLooksSap && (hasZip || !selectedAssignmentId))

    setBusy('upload')
    setSkippedUploadNotice([])
    try {
      if (useSapMultiZip) {
        const res = await api.uploadSapZip(selectedCourseId, files, isLateUpload)
        if (res.skipped?.length) {
          setSkippedUploadNotice(res.skipped)
        }
        if (!res.items?.length) {
          showToast(
            res.skipped?.length
              ? `Tidak ada file yang diproses (${res.skipped.length} file dilewati).`
              : 'Tidak ada file PDF SAP yang ditemukan.',
            'error'
          )
          return
        }

        const firstAsgId = res.items[0].assignment_id
        const firstSubId = res.items[0].id
        await loadAssignments(selectedCourseId, firstAsgId)
        await loadSubmissions(firstAsgId, firstSubId)

        const newModText = res.created_modules?.length
          ? ` · ${res.created_modules.length} modul baru dibuat`
          : ''
        showToast(`${res.uploaded} PDF masuk${newModText}. Mulai penilaian AI otomatis...`)

        let okCount = 0
        let failCount = 0
        for (let i = 0; i < res.items.length; i += 1) {
          const item = res.items[i]
          setAutoGradeProgress({
            current: i + 1,
            total: res.items.length,
            label: `${item.template_key} — ${item.filename}`,
          })
          try {
            await api.gradeSubmission(item.id)
            okCount += 1
          } catch {
            failCount += 1
          }
        }
        setAutoGradeProgress(null)
        await loadSubmissions(firstAsgId, firstSubId)

        const skipText = res.skipped?.length ? `, ${res.skipped.length} dilewati` : ''
        const failText = failCount ? `, ${failCount} gagal (bisa klik Nilai Ulang AI)` : ''
        showToast(
          `Selesai menilai otomatis: ${okCount}/${res.items.length} file${failText}${skipText}.`,
          failCount ? 'error' : 'ok'
        )
        return
      }

      if (!selectedAssignmentId) return
      const res = await api.uploadSubmissions(selectedAssignmentId, files, isLateUpload)
      showToast(`${res.uploaded} file berhasil diupload.`)
      await loadSubmissions(selectedAssignmentId, res.items?.[0]?.id)
    } catch (err) {
      setAutoGradeProgress(null)
      showToast(err.message, 'error')
    } finally {
      setBusy('')
      e.target.value = ''
    }
  }

  const handleGrade = async () => {
    if (!activeSub) return
    setBusy('grade')
    try {
      const res = await api.gradeSubmission(activeSub.id, expectedId.trim())
      showToast(`Grading AI selesai (${res.page_count} halaman) — Nilai akhir: ${res.final_score}`)
      await loadSubmissions(selectedAssignmentId, activeSub.id)
      setPageNum(1)
      setPageEnd(false)
    } catch (err) {
      showToast(err.message, 'error')
    } finally {
      setBusy('')
    }
  }

  const handleSaveReview = async () => {
    if (!activeSub) return
    setBusy('review')
    try {
      const payload = {
        scores: criteria.map((c, idx) => {
          const tpl = isSapAssignment ? sapTemplateItems[idx] : null
          const useCounts = Boolean(tpl && !tpl.is_feedback && Number(tpl.jumlah_ss || 0) > 0)
          return {
            criterion_id: c.id,
            final_score: Number(scoreDrafts[c.id] ?? 0),
            ...(useCounts ? { sap_counts: sapCountDrafts[c.id] || emptySapCounts() } : {}),
          }
        }),
        assistant_note: noteDraft || null,
        penalty_score: Math.max(0, Number(penaltyDraft || 0)),
      }
      const res = await api.reviewSubmission(activeSub.id, payload)
      showToast(`Review disimpan — Nilai akhir: ${res.final_score}`)
      await loadSubmissions(selectedAssignmentId, activeSub.id)
    } catch (err) {
      showToast(err.message, 'error')
    } finally {
      setBusy('')
    }
  }

  const handleDeleteAssignment = async () => {
    if (!activeAssignment) return
    const ok = window.confirm(
      `Hapus modul/tugas "${activeAssignment.title}" beserta seluruh submission di dalamnya?`
    )
    if (!ok) return
    setBusy('delete-assignment')
    try {
      await api.deleteAssignment(activeAssignment.id)
      showToast(`Modul "${activeAssignment.title}" berhasil dihapus.`)
      await loadAssignments(selectedCourseId)
    } catch (err) {
      showToast(err.message, 'error')
    } finally {
      setBusy('')
    }
  }

  const handleDeleteSubmission = async (e, sub) => {
    e.stopPropagation()
    const label = sub.student_name || sub.original_filename || `#${sub.id}`
    const ok = window.confirm(`Hapus submission "${label}" dari antrean tugas ini?`)
    if (!ok) return
    setBusy(`delete-sub-${sub.id}`)
    try {
      await api.deleteSubmission(sub.id)
      showToast(`Submission "${label}" berhasil dihapus.`)
      const nextKeep = sub.id === selectedSubId ? null : selectedSubId
      await loadSubmissions(selectedAssignmentId, nextKeep)
    } catch (err) {
      showToast(err.message, 'error')
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="flex h-screen overflow-hidden bg-slate-50 text-slate-900">
      {/* Sidebar Mata Kuliah & Modul */}
      <aside className="flex w-64 shrink-0 flex-col border-r border-slate-200 bg-white">
        <div className="border-b border-slate-200 px-4 py-4">
          <h1 className="text-base font-semibold tracking-tight text-slate-900">Asprak Grader</h1>
          <p className="text-xs text-slate-500">Workspace penilaian localhost</p>
        </div>

        <div className="flex-1 overflow-y-auto p-3 space-y-5">
          <section>
            <div className="mb-2 flex items-center justify-between px-1">
              <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                Mata Kuliah
              </span>
              <button
                onClick={() => setShowCourseModal(true)}
                className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
              >
                <Plus className="h-3.5 w-3.5" /> Tambah
              </button>
            </div>
            <div className="space-y-1">
              {courses.map((c) => (
                <button
                  key={c.id}
                  onClick={() => setSelectedCourseId(c.id)}
                  className={`w-full rounded-lg px-3 py-2 text-left text-sm transition ${
                    c.id === selectedCourseId
                      ? 'bg-slate-900 text-white'
                      : 'text-slate-700 hover:bg-slate-100'
                  }`}
                >
                  <div className="font-medium leading-tight">{c.name}</div>
                  <div
                    className={`mt-0.5 text-[11px] ${
                      c.id === selectedCourseId ? 'text-slate-300' : 'text-slate-400'
                    }`}
                  >
                    {c.code} · {c.allowed_ext}
                  </div>
                </button>
              ))}
              {courses.length === 0 && (
                <p className="px-2 py-3 text-xs text-slate-400">Belum ada mata kuliah.</p>
              )}
            </div>
          </section>

          {activeCourse && (
            <section>
              <div className="mb-2 flex items-center justify-between px-1">
                <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                  Modul / Tugas
                </span>
                <button
                  onClick={() => setShowAssignmentModal(true)}
                  className="inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-xs font-medium text-slate-600 hover:bg-slate-100"
                >
                  <Plus className="h-3.5 w-3.5" /> Tambah
                </button>
              </div>
              <div className="space-y-1">
                {assignments.map((a) => (
                  <button
                    key={a.id}
                    onClick={() => setSelectedAssignmentId(a.id)}
                    className={`w-full rounded-lg border px-3 py-2 text-left text-sm transition ${
                      a.id === selectedAssignmentId
                        ? 'border-slate-300 bg-slate-100 font-medium text-slate-900'
                        : 'border-transparent text-slate-600 hover:bg-slate-50'
                    }`}
                  >
                    <div className="truncate">{a.title}</div>
                    <div className="mt-0.5 text-[11px] font-normal text-slate-400">
                      {a.criteria?.length || 0} kriteria
                    </div>
                  </button>
                ))}
                {assignments.length === 0 && (
                  <p className="px-2 py-3 text-xs text-slate-400">Belum ada modul.</p>
                )}
              </div>
            </section>
          )}
        </div>
      </aside>

      {/* Main Content */}
      <main className="flex flex-1 flex-col overflow-hidden">
        {/* Top Bar */}
        <header className="flex h-14 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-5">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold text-slate-900">
              {activeAssignment ? activeAssignment.title : 'Pilih mata kuliah & modul'}
            </h2>
            {activeCourse && (
              <p className="truncate text-xs text-slate-500">
                {activeCourse.name} · {submissions.length} submission
              </p>
            )}
          </div>

          <div className="flex items-center gap-2.5">
            {activeCourse && (
              <>
                <button
                  type="button"
                  onClick={() => setShowSapPanel(true)}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                >
                  SAP Generator
                </button>

                <label className="flex cursor-pointer items-center gap-1.5 text-xs text-slate-600">
                  <input
                    type="checkbox"
                    checked={isLateUpload}
                    onChange={(e) => setIsLateUpload(e.target.checked)}
                    className="rounded border-slate-300"
                  />
                  Terlambat
                </label>

                <input
                  ref={fileInputRef}
                  type="file"
                  multiple
                  accept=".pdf,.zip,.cs"
                  className="hidden"
                  onChange={handleUpload}
                />

                <button
                  onClick={() => fileInputRef.current?.click()}
                  disabled={busy === 'upload'}
                  title="Upload file PDF/CS atau ZIP per praktikan (otomatis buat modul & nilai untuk SAP)"
                  className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {busy === 'upload' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Upload className="h-3.5 w-3.5" />
                  )}
                  {autoGradeProgress
                    ? `Menilai ${autoGradeProgress.current}/${autoGradeProgress.total}...`
                    : 'Upload File'}
                </button>
              </>
            )}

            {activeAssignment && (
              <>
                <button
                  onClick={() => {
                    setEditingAssignment(activeAssignment)
                    setShowAssignmentModal(true)
                  }}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-slate-600 hover:bg-slate-50"
                  title="Edit modul & rubrik"
                >
                  <Pencil className="h-3.5 w-3.5" /> Edit
                </button>

                <button
                  onClick={handleDeleteAssignment}
                  disabled={busy === 'delete-assignment'}
                  className="inline-flex items-center gap-1 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-xs font-medium text-rose-600 hover:border-rose-200 hover:bg-rose-50 disabled:opacity-40"
                  title="Hapus modul/tugas ini"
                >
                  {busy === 'delete-assignment' ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Trash2 className="h-3.5 w-3.5" />
                  )}
                  Hapus
                </button>

                {isSapAssignment && activeCourse && (
                  <a
                    href={api.exportSapAllStudentsUrl(activeCourse.id)}
                    title="Unduh ZIP berisi 1 Excel (4 sheet: Modul 1–4) per praktikan"
                    className="inline-flex items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    <Download className="h-3.5 w-3.5" />
                    Export Semua (.zip)
                  </a>
                )}

                <a
                  href={api.exportUrl(activeAssignment.id)}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
                >
                  <Download className="h-3.5 w-3.5" />
                  Export Excel
                </a>
              </>
            )}
          </div>
        </header>

        {autoGradeProgress && (
          <div className="flex items-center justify-between border-b border-slate-200 bg-slate-900 px-5 py-2 text-xs text-white">
            <div className="flex items-center gap-2 truncate">
              <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin" />
              <span className="truncate">
                Menilai otomatis ({autoGradeProgress.current}/{autoGradeProgress.total}):{' '}
                <span className="font-medium">{autoGradeProgress.label}</span>
              </span>
            </div>
            <span className="tabular-nums shrink-0 text-[11px] text-slate-300">
              {Math.round((autoGradeProgress.current / autoGradeProgress.total) * 100)}%
            </span>
          </div>
        )}

        {skippedUploadNotice.length > 0 && (
          <div className="flex items-start justify-between gap-3 border-b border-amber-200 bg-amber-50 px-5 py-2.5 text-xs text-amber-900">
            <div className="space-y-0.5">
              <div className="font-semibold">
                {skippedUploadNotice.length} file dilewati saat upload ZIP:
              </div>
              <ul className="list-disc pl-4 text-[11px] text-amber-800">
                {skippedUploadNotice.map((s, i) => (
                  <li key={`${s.filename}-${i}`}>
                    <span className="font-medium">{s.filename}</span> — {s.reason}
                  </li>
                ))}
              </ul>
            </div>
            <button
              type="button"
              onClick={() => setSkippedUploadNotice([])}
              className="rounded p-1 text-amber-700 hover:bg-amber-100"
              title="Tutup pemberitahuan"
            >
              <X className="h-3.5 w-3.5" />
            </button>
          </div>
        )}

        {/* Workspace Split */}
        <div className="flex flex-1 overflow-hidden">
          {/* Queue */}
          <section className="flex w-64 shrink-0 flex-col border-r border-slate-200 bg-white">
            <div className="border-b border-slate-100 px-3.5 py-2.5 text-[11px] font-semibold uppercase tracking-wider text-slate-400">
              Antrean Tugas ({submissions.length})
            </div>
            <div className="flex-1 overflow-y-auto divide-y divide-slate-100">
              {submissions.map((sub) => (
                <div
                  key={sub.id}
                  role="button"
                  tabIndex={0}
                  onClick={() => setSelectedSubId(sub.id)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' || e.key === ' ') {
                      e.preventDefault()
                      setSelectedSubId(sub.id)
                    }
                  }}
                  className={`group w-full cursor-pointer px-3.5 py-3 text-left transition ${
                    sub.id === selectedSubId ? 'bg-slate-50' : 'hover:bg-slate-50/70'
                  }`}
                >
                  <div className="flex items-start justify-between gap-2">
                    <span className="line-clamp-2 text-xs font-medium text-slate-800">
                      {sub.student_name || sub.original_filename}
                    </span>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <span className="tabular-nums text-xs font-semibold text-slate-900">
                        {sub.final_score ?? '—'}
                      </span>
                      <button
                        type="button"
                        onClick={(e) => handleDeleteSubmission(e, sub)}
                        disabled={busy === `delete-sub-${sub.id}`}
                        title="Hapus submission ini"
                        className="rounded p-0.5 text-slate-400 opacity-70 transition hover:bg-rose-50 hover:text-rose-600 group-hover:opacity-100 disabled:opacity-40"
                      >
                        <Trash2 className="h-3.5 w-3.5" />
                      </button>
                    </div>
                  </div>
                  <div className="mt-1.5 flex items-center justify-between gap-2">
                    <span
                      className={`inline-flex rounded border px-1.5 py-0.5 text-[10px] font-medium capitalize ${
                        STATUS_STYLE[sub.status] || STATUS_STYLE.pending
                      }`}
                    >
                      {sub.status}
                    </span>
                    <span className="truncate text-[10px] text-slate-400">
                      {sub.nim || `#${sub.id}`}
                    </span>
                  </div>
                </div>
              ))}
              {submissions.length === 0 && (
                <div className="flex flex-col items-center justify-center px-4 py-12 text-center text-xs text-slate-400">
                  <FileText className="mb-2 h-6 w-6 text-slate-300" />
                  Belum ada file diupload.
                </div>
              )}
            </div>
          </section>

          {/* PDF Viewer */}
          <section className="flex flex-1 flex-col overflow-hidden bg-slate-100">
            {!activeSub ? (
              <div className="flex flex-1 items-center justify-center text-sm text-slate-400">
                Pilih satu submission untuk mulai memeriksa.
              </div>
            ) : activeSub.status === 'pending' && !activeAI ? (
              <div className="flex flex-1 flex-col items-center justify-center px-6 text-center">
                <div className="w-full max-w-sm rounded-xl border border-slate-200 bg-white p-6">
                  <Sparkles className="mx-auto mb-3 h-7 w-7 text-slate-700" />
                  <h3 className="text-sm font-semibold text-slate-900">Siap Dinilai Gemini</h3>
                  <p className="mt-1 text-xs text-slate-500 break-all">
                    {activeSub.original_filename}
                  </p>
                  <input
                    type="text"
                    value={expectedId}
                    onChange={(e) => setExpectedId(e.target.value)}
                    placeholder="Identitas opsional (mis. _0122 atau 05SCM5K-15)"
                    className="mt-4 w-full rounded-lg border border-slate-200 px-3 py-2 text-xs focus:border-slate-400 focus:outline-none"
                  />
                  <button
                    onClick={handleGrade}
                    disabled={busy === 'grade'}
                    className="mt-3 inline-flex w-full items-center justify-center gap-2 rounded-lg bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                  >
                    {busy === 'grade' ? (
                      <>
                        <Loader2 className="h-3.5 w-3.5 animate-spin" /> Sedang membaca PDF...
                      </>
                    ) : (
                      <>
                        <Sparkles className="h-3.5 w-3.5" /> Jalankan Grading AI
                      </>
                    )}
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div className="flex h-11 shrink-0 items-center justify-between border-b border-slate-200 bg-white px-4">
                  <div className="flex items-center gap-2 min-w-0">
                    {codeData?.has_code ? (
                      <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-[11px] font-medium">
                        <button
                          onClick={() => setCenterTab('code')}
                          className={`rounded-md px-2.5 py-1 transition ${
                            centerTab === 'code' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-500 hover:text-slate-700'
                          }`}
                        >
                          Kode & Output
                        </button>
                        <button
                          onClick={() => setCenterTab('pdf')}
                          className={`rounded-md px-2.5 py-1 transition ${
                            centerTab === 'pdf' ? 'bg-white text-slate-900 shadow-xs' : 'text-slate-500 hover:text-slate-700'
                          }`}
                        >
                          Laprak (PDF)
                        </button>
                      </div>
                    ) : (
                      <span className="truncate text-xs text-slate-600">{activeSub.original_filename}</span>
                    )}
                  </div>

                  {centerTab === 'pdf' && (
                    <div className="flex items-center gap-1.5">
                      <button
                        onClick={() => {
                          setPageNum((p) => Math.max(1, p - 1))
                          setPageEnd(false)
                        }}
                        disabled={pageNum <= 1}
                        className="rounded border border-slate-200 p-1 text-slate-600 hover:bg-slate-50 disabled:opacity-40"
                      >
                        <ChevronLeft className="h-3.5 w-3.5" />
                      </button>
                      <span className="tabular-nums min-w-[54px] text-center text-xs font-medium text-slate-700">
                        Hal {pageNum}
                      </span>
                      <button
                        onClick={() => setPageNum((p) => p + 1)}
                        disabled={pageEnd}
                        className="rounded border border-slate-200 p-1 text-slate-600 hover:bg-slate-50 disabled:opacity-40"
                      >
                        <ChevronRight className="h-3.5 w-3.5" />
                      </button>
                      <button
                        onClick={() => setZoomed((z) => !z)}
                        className="ml-2 rounded border border-slate-200 p-1 text-slate-600 hover:bg-slate-50"
                        title={zoomed ? 'Fit layar' : 'Perbesar'}
                      >
                        {zoomed ? <ZoomOut className="h-3.5 w-3.5" /> : <ZoomIn className="h-3.5 w-3.5" />}
                      </button>
                    </div>
                  )}
                </div>

                {centerTab === 'code' && codeData?.has_code ? (
                  <div className="flex-1 overflow-auto p-4 space-y-4">
                    <div className="flex flex-wrap items-center gap-2 text-xs">
                      <span
                        className={`inline-flex items-center rounded-md border px-2 py-0.5 font-medium ${
                          codeData.run_ok
                            ? 'border-emerald-200 bg-emerald-50 text-emerald-700'
                            : 'border-rose-200 bg-rose-50 text-rose-700'
                        }`}
                      >
                        {codeData.timed_out
                          ? 'Timeout'
                          : codeData.run_ok
                          ? 'dotnet run: Berhasil'
                          : 'dotnet run: Error'}
                      </span>
                      <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-slate-600">
                        File .cs: {codeData.cs_files?.join(', ') || '-'}
                      </span>
                      <span className="rounded-md border border-slate-200 bg-white px-2 py-0.5 text-slate-600">
                        Laprak: {codeData.laprak_found ? codeData.laprak_filename : 'Tidak ada'}
                      </span>
                    </div>

                    <div className="rounded-xl border border-slate-800 bg-slate-950 p-3.5 text-slate-100">
                      <div className="mb-1.5 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                        Terminal Output
                      </div>
                      <pre className="whitespace-pre-wrap font-mono text-xs leading-relaxed text-emerald-300">
                        {codeData.stdout || '(tidak ada output stdout)'}
                      </pre>
                      {codeData.stderr && (
                        <pre className="mt-3 whitespace-pre-wrap border-t border-slate-800 pt-2 font-mono text-xs text-rose-300">
                          {codeData.stderr}
                        </pre>
                      )}
                    </div>

                    <div className="rounded-xl border border-slate-200 bg-white p-3.5">
                      <div className="mb-2 text-[10px] font-semibold uppercase tracking-wider text-slate-400">
                        Source Code (.cs)
                      </div>
                      <pre className="overflow-x-auto whitespace-pre font-mono text-xs leading-relaxed text-slate-800">
                        {codeData.source_code || '(tidak ada kode .cs)'}
                      </pre>
                    </div>
                  </div>
                ) : (
                  <div className="flex-1 overflow-auto p-4">
                    {pageEnd ? (
                      <div className="flex h-full items-center justify-center text-xs text-slate-500">
                        Tidak ada halaman PDF (atau laprak berformat .docx).
                      </div>
                    ) : (
                      <img
                        key={`${activeSub.id}-${pageNum}`}
                        src={api.pageImageUrl(activeSub.id, pageNum)}
                        alt={`Halaman ${pageNum}`}
                        onError={() => setPageEnd(true)}
                        className={`mx-auto rounded border border-slate-200 bg-white shadow-sm ${
                          zoomed ? 'max-w-none w-[160%]' : 'max-w-full'
                        }`}
                      />
                    )}
                  </div>
                )}
              </>
            )}
          </section>

          {/* Right Panel: AI Findings & Rubric Review */}
          <aside className="flex w-96 shrink-0 flex-col border-l border-slate-200 bg-white">
            {!activeSub ? (
              <div className="flex flex-1 items-center justify-center px-6 text-center text-xs text-slate-400">
                Detail rubrik akan tampil di sini.
              </div>
            ) : (
              <>
                <div className="flex-1 overflow-y-auto p-4 space-y-4">
                  {isSapAssignment && activeCourse && activeSub.nim && (
                    <a
                      href={api.exportSapStudentUrl(activeCourse.id, activeSub.nim)}
                      title="Unduh Excel khusus praktikan ini (4 sheet: Modul 1–4, Jurnal & Take Home)"
                      className="flex w-full items-center justify-center gap-1.5 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
                    >
                      <Download className="h-3.5 w-3.5" />
                      Export Excel Praktikan (Modul 1–4)
                    </a>
                  )}

                  {/* Checks Summary */}
                  <div className="grid grid-cols-2 gap-2">
                    <div className="rounded-lg border border-slate-200 p-2.5">
                      <div className="text-[10px] uppercase tracking-wider text-slate-400">
                        Full Screen
                      </div>
                      <div className="mt-1 flex items-center gap-1.5 text-xs font-medium">
                        {activeAI ? (
                          activeAI.fullscreen_all_ok ? (
                            <>
                              <CheckCircle2 className="h-3.5 w-3.5 text-emerald-600" />
                              <span className="text-emerald-700">Sesuai</span>
                            </>
                          ) : (
                            <>
                              <AlertCircle className="h-3.5 w-3.5 text-amber-600" />
                              <span className="text-amber-700">
                                Hal {activeAI.fullscreen_issue_pages?.join(', ')}
                              </span>
                            </>
                          )
                        ) : (
                          <span className="text-slate-400">—</span>
                        )}
                      </div>
                    </div>
                    <div className="rounded-lg border border-slate-200 p-2.5">
                      <div className="text-[10px] uppercase tracking-wider text-slate-400">
                        Penalti Auto
                      </div>
                      <div className="mt-1 flex items-center gap-1">
                        <span className="text-xs font-semibold text-rose-600">-</span>
                        <input
                          type="number"
                          min="0"
                          step="0.5"
                          value={penaltyDraft}
                          onChange={(e) => setPenaltyDraft(e.target.value)}
                          className="tabular-nums w-16 rounded border border-slate-200 px-1.5 py-0.5 text-xs font-semibold text-rose-600 focus:border-slate-500 focus:outline-none"
                        />
                      </div>
                    </div>
                  </div>

                  {activeSub.auto_penalty_note && (
                    <div className="rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-800">
                      {activeSub.auto_penalty_note}
                    </div>
                  )}

                  {activeAI?.detected_identities?.length > 0 && (
                    <div className="flex flex-wrap items-center gap-1.5 text-xs">
                      <span className="text-slate-400">Identitas:</span>
                      {activeAI.detected_identities.map((id) => (
                        <span
                          key={id}
                          className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-[11px] text-slate-700"
                        >
                          {id}
                        </span>
                      ))}
                    </div>
                  )}

                  {activeAI?.overall_summary && (
                    <p className="rounded-lg border border-slate-100 bg-slate-50 p-3 text-xs leading-relaxed text-slate-600">
                      {activeAI.overall_summary}
                    </p>
                  )}

                  {/* Criteria Scores */}
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between">
                      <span className="text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                        Rubrik Penilaian
                      </span>
                      <button
                        onClick={handleGrade}
                        disabled={busy === 'grade'}
                        className="inline-flex items-center gap-1 text-[11px] font-medium text-slate-500 hover:text-slate-900 disabled:opacity-40"
                      >
                        <RefreshCw
                          className={`h-3 w-3 ${busy === 'grade' ? 'animate-spin' : ''}`}
                        />
                        Nilai Ulang AI
                      </button>
                    </div>

                    {criteria.map((c, idx) => {
                      const sc = (activeSub.scores || []).find((x) => x.criterion_id === c.id)
                      const tpl = isSapAssignment ? sapTemplateItems[idx] : null
                      const jumlahSs = Number(tpl?.jumlah_ss || 0)
                      const isSapSsItem = Boolean(tpl && !tpl.is_feedback && jumlahSs > 0)
                      const nilaiMaks = Number(tpl?.nilai_maks ?? c.max_score ?? 0)
                      const perSs = isSapSsItem ? nilaiMaks / jumlahSs : 0
                      const counts = sapCountDrafts[c.id] || emptySapCounts()
                      const filledSs = SAP_GRADES.reduce((sum, g) => sum + Number(counts[g.key] || 0), 0)
                      const { note: parsedNote } = parseSapReason(sc?.ai_reason)

                      const handleSapCountChange = (gradeKey, rawVal) => {
                        const cleanVal = Math.max(0, Math.floor(Number(rawVal) || 0))
                        const nextCounts = { ...counts, [gradeKey]: cleanVal }
                        setSapCountDrafts((prev) => ({ ...prev, [c.id]: nextCounts }))
                        const nextScore = calcSapItemScore(nextCounts, jumlahSs, nilaiMaks)
                        setScoreDrafts((prev) => ({ ...prev, [c.id]: nextScore }))
                      }

                      return (
                        <div key={c.id} className="rounded-lg border border-slate-200 p-3">
                          <div className="flex items-start justify-between gap-2">
                            <div>
                              <div className="text-xs font-medium text-slate-900">{c.name}</div>
                              <div className="text-[10px] text-slate-400">
                                {isSapSsItem ? (
                                  <>
                                    Target {jumlahSs} SS · Maks {nilaiMaks} ·{' '}
                                    <span className="font-medium text-slate-600 tabular-nums">
                                      {perSs.toFixed(2)} / SS
                                    </span>{' '}
                                    · AI: {sc?.ai_score ?? '—'}
                                  </>
                                ) : (
                                  <>Maks {c.max_score} · AI: {sc?.ai_score ?? '—'}</>
                                )}
                              </div>
                            </div>
                            {isSapSsItem ? (
                              <span className="tabular-nums rounded bg-slate-100 px-2 py-1 text-xs font-semibold text-slate-900">
                                {Number(scoreDrafts[c.id] ?? 0).toFixed(2)}
                              </span>
                            ) : (
                              <input
                                type="number"
                                min="0"
                                max={c.max_score}
                                step="0.5"
                                value={scoreDrafts[c.id] ?? ''}
                                onChange={(e) =>
                                  setScoreDrafts((prev) => ({ ...prev, [c.id]: e.target.value }))
                                }
                                className="tabular-nums w-16 rounded border border-slate-300 px-2 py-1 text-right text-xs font-semibold text-slate-900 focus:border-slate-600 focus:outline-none"
                              />
                            )}
                          </div>

                          {isSapSsItem && (
                            <div className="mt-2.5 overflow-hidden rounded-md border border-slate-200">
                              <div className="grid grid-cols-6 divide-x divide-slate-200 bg-slate-50 text-center">
                                {SAP_GRADES.map((g) => (
                                  <div key={g.key} className="px-1 py-1 text-[9px] font-semibold text-slate-600">
                                    {g.label}
                                  </div>
                                ))}
                              </div>
                              <div className="grid grid-cols-6 divide-x divide-slate-200 border-t border-slate-200 bg-white">
                                {SAP_GRADES.map((g) => (
                                  <input
                                    key={g.key}
                                    type="number"
                                    min="0"
                                    step="1"
                                    value={counts[g.key] ?? 0}
                                    onChange={(e) => handleSapCountChange(g.key, e.target.value)}
                                    title={`Jumlah SS kategori ${g.key}`}
                                    className="tabular-nums w-full bg-transparent px-1 py-1 text-center text-[11px] font-medium text-slate-900 focus:bg-slate-50 focus:outline-none"
                                  />
                                ))}
                              </div>
                              <div className="grid grid-cols-6 divide-x divide-slate-200 border-t border-slate-200 bg-slate-50/60 text-center">
                                {SAP_GRADES.map((g) => {
                                  const subScore = Number(counts[g.key] || 0) * perSs * g.weight
                                  return (
                                    <div
                                      key={g.key}
                                      className={`tabular-nums px-1 py-1 text-[10px] ${
                                        subScore > 0 ? 'font-semibold text-slate-800' : 'text-slate-400'
                                      }`}
                                    >
                                      {subScore.toFixed(2)}
                                    </div>
                                  )
                                })}
                              </div>
                            </div>
                          )}

                          {isSapSsItem && filledSs > jumlahSs && (
                            <p className="mt-1.5 text-[10px] font-medium text-amber-700">
                              Total SS terisi ({filledSs}) melebihi target ({jumlahSs}).
                            </p>
                          )}

                          {(isSapSsItem ? parsedNote : sc?.ai_reason) && (
                            <p className="mt-2 text-[11px] leading-relaxed text-slate-500">
                              {isSapSsItem ? parsedNote : sc.ai_reason}
                            </p>
                          )}
                        </div>
                      )
                    })}
                  </div>

                  {/* Note */}
                  <div>
                    <label className="mb-1 block text-[11px] font-semibold uppercase tracking-wider text-slate-400">
                      Catatan Asisten
                    </label>
                    <textarea
                      rows={3}
                      value={noteDraft}
                      onChange={(e) => setNoteDraft(e.target.value)}
                      placeholder="Opsional: alasan perubahan nilai atau feedback..."
                      className="w-full rounded-lg border border-slate-200 p-2.5 text-xs focus:border-slate-400 focus:outline-none"
                    />
                  </div>
                </div>

                {/* Sticky Footer */}
                <div className="flex items-center justify-between border-t border-slate-200 bg-slate-50 px-4 py-3">
                  <div>
                    <div className="text-[10px] uppercase tracking-wider text-slate-400">
                      Nilai Akhir
                    </div>
                    <div className="tabular-nums text-xl font-semibold text-slate-900">
                      {previewFinalScore}
                    </div>
                  </div>
                  <button
                    onClick={handleSaveReview}
                    disabled={busy === 'review' || !activeSub.scores?.length}
                    className="inline-flex items-center gap-1.5 rounded-lg bg-slate-900 px-4 py-2 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-40"
                  >
                    {busy === 'review' ? (
                      <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    ) : (
                      <Save className="h-3.5 w-3.5" />
                    )}
                    Simpan Review
                  </button>
                </div>
              </>
            )}
          </aside>
        </div>
      </main>

      {/* Toast */}
      {toast && (
        <div
          className={`fixed bottom-4 right-4 z-50 rounded-lg border px-3.5 py-2 text-xs font-medium shadow-sm ${
            toast.type === 'error'
              ? 'border-rose-200 bg-rose-50 text-rose-700'
              : 'border-slate-200 bg-slate-900 text-white'
          }`}
        >
          {toast.message}
        </div>
      )}

      {showCourseModal && (
        <CreateCourseModal
          onClose={() => setShowCourseModal(false)}
          onCreated={async (course) => {
            setShowCourseModal(false)
            await loadCourses(course.id)
            setSelectedCourseId(course.id)
            showToast(`Mata kuliah "${course.name}" dibuat.`)
          }}
          onError={(msg) => showToast(msg, 'error')}
        />
      )}

      {showAssignmentModal && activeCourse && (
        <CreateAssignmentModal
          courseId={activeCourse.id}
          initialData={editingAssignment}
          onClose={() => {
            setShowAssignmentModal(false)
            setEditingAssignment(null)
          }}
          onCreated={async (a) => {
            setShowAssignmentModal(false)
            setEditingAssignment(null)
            await loadAssignments(activeCourse.id)
            setSelectedAssignmentId(a.id)
            showToast(editingAssignment ? `Modul "${a.title}" diperbarui.` : `Modul "${a.title}" dibuat.`)
          }}
          onError={(msg) => showToast(msg, 'error')}
        />
      )}
      
      {showSapPanel && (
        <SapPanel
          courseId={selectedCourseId}
          courseName={activeCourse?.name}
          onClose={() => setShowSapPanel(false)}
          onSaved={async (assignmentId, submissionId) => {
            setShowSapPanel(false)
            await loadAssignments(selectedCourseId)
            setSelectedAssignmentId(assignmentId)
            await loadSubmissions(assignmentId, submissionId)
            showToast('Nilai SAP berhasil disimpan ke modul & antrean.')
          }}
        />
      )}      
    </div>
  )
}

function CreateCourseModal({ onClose, onCreated, onError }) {
  const [name, setName] = useState('')
  const [code, setCode] = useState('')
  const [allowedExt, setAllowedExt] = useState('.pdf')
  const [regex, setRegex] = useState('')

  const submit = async (e) => {
    e.preventDefault()
    try {
      const course = await api.createCourse({
        name,
        code,
        allowed_ext: allowedExt,
        filename_regex: regex || null,
      })
      onCreated(course)
    } catch (err) {
      onError(err.message)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-4">
      <form onSubmit={submit} className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-5 space-y-3">
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold">Tambah Mata Kuliah</h3>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600">
            <X className="h-4 w-4" />
          </button>
        </div>
        <input required value={name} onChange={(e) => setName(e.target.value)} placeholder="Nama matkul (mis. Manajemen Rantai Pasok)" className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs" />
        <input required value={code} onChange={(e) => setCode(e.target.value)} placeholder="Kode singkat (mis. SCM)" className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs" />
        <input value={allowedExt} onChange={(e) => setAllowedExt(e.target.value)} placeholder="Ekstensi wajib (.pdf)" className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs" />
        <input value={regex} onChange={(e) => setRegex(e.target.value)} placeholder="Regex nama file (opsional)" className="w-full rounded-lg border border-slate-200 px-3 py-2 font-mono text-xs" />
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs">Batal</button>
          <button type="submit" className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white">Simpan</button>
        </div>
      </form>
    </div>
  )
}

function CreateAssignmentModal({ courseId, initialData, onClose, onCreated, onError }) {
  const isEdit = Boolean(initialData)
  const [title, setTitle] = useState(initialData?.title || '')
  const [instructions, setInstructions] = useState(initialData?.instructions || '')
  const [criteria, setCriteria] = useState(
    initialData?.criteria?.length
      ? [...initialData.criteria]
          .sort((a, b) => a.order_index - b.order_index)
          .map((c) => ({ ...c }))
      : [
          { name: 'Kerapihan', max_score: 95, weight: 0.3, ai_guideline: '' },
          { name: 'Kesesuaian', max_score: 95, weight: 0.3, ai_guideline: '' },
          { name: 'Laprak', max_score: 95, weight: 0.4, ai_guideline: '' },
        ]
  )

  const updateCrit = (idx, key, val) => {
    setCriteria((prev) => prev.map((c, i) => (i === idx ? { ...c, [key]: val } : c)))
  }

  const submit = async (e) => {
    e.preventDefault()
    try {
      const payload = {
        title,
        instructions: instructions || null,
        criteria: criteria.map((c, i) => ({
          id: c.id ?? null,
          name: c.name,
          max_score: Number(c.max_score),
          weight: Number(c.weight),
          ai_guideline: c.ai_guideline || null,
          order_index: i + 1,
        })),
      }
      const data = isEdit
        ? await api.updateAssignment(initialData.id, payload)
        : await api.createAssignment({ course_id: courseId, ...payload })
      onCreated(data)
    } catch (err) {
      onError(err.message)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/30 p-4">
      <form
        onSubmit={submit}
        className="w-full max-w-lg max-h-[85vh] overflow-y-auto rounded-xl border border-slate-200 bg-white p-5 space-y-3"
      >
        <div className="flex items-center justify-between">
          <h3 className="text-sm font-semibold">{isEdit ? 'Edit Modul & Rubrik' : 'Tambah Modul & Rubrik'}</h3>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600">
            <X className="h-4 w-4" />
          </button>
        </div>
        <input
          required
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          placeholder="Judul modul"
          className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
        />
        <textarea
          rows={2}
          value={instructions}
          onChange={(e) => setInstructions(e.target.value)}
          placeholder="Instruksi soal singkat..."
          className="w-full rounded-lg border border-slate-200 px-3 py-2 text-xs"
        />
        <div className="space-y-2">
          <div className="flex items-center justify-between">
            <span className="text-xs font-medium text-slate-600">Kriteria (Nama · Maks · Bobot)</span>
            <button
              type="button"
              onClick={() => setCriteria((p) => [...p, { name: '', max_score: 95, weight: 0.3, ai_guideline: '' }])}
              className="text-xs text-slate-600 hover:text-slate-900"
            >
              + Kriteria
            </button>
          </div>
          {criteria.map((c, idx) => (
            <div key={idx} className="rounded-lg border border-slate-200 p-2.5 space-y-2">
              <div className="flex gap-2">
                <input
                  required
                  value={c.name}
                  onChange={(e) => updateCrit(idx, 'name', e.target.value)}
                  placeholder="Nama kriteria"
                  className="flex-1 rounded border border-slate-200 px-2 py-1 text-xs"
                />
                <input
                  type="number"
                  required
                  value={c.max_score}
                  onChange={(e) => updateCrit(idx, 'max_score', e.target.value)}
                  placeholder="Maks"
                  title="Skor maksimal"
                  className="w-16 rounded border border-slate-200 px-2 py-1 text-xs"
                />
                <input
                  type="number"
                  step="0.05"
                  required
                  value={c.weight}
                  onChange={(e) => updateCrit(idx, 'weight', e.target.value)}
                  placeholder="Bobot"
                  title="Bobot (mis. 0.3 untuk 30%)"
                  className="w-16 rounded border border-slate-200 px-2 py-1 text-xs"
                />
              </div>
              <input
                value={c.ai_guideline || ''}
                onChange={(e) => updateCrit(idx, 'ai_guideline', e.target.value)}
                placeholder="Panduan penilaian untuk AI..."
                className="w-full rounded border border-slate-200 px-2 py-1 text-xs"
              />
            </div>
          ))}
        </div>
        <div className="flex justify-end gap-2 pt-2">
          <button type="button" onClick={onClose} className="rounded-lg border border-slate-200 px-3 py-1.5 text-xs">
            Batal
          </button>
          <button type="submit" className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white">
            Simpan
          </button>
        </div>
      </form>
    </div>
  )
}