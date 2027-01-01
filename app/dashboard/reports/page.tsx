'use client'

import { useState, useEffect, useCallback, useMemo } from 'react'
import { useDashboard } from '../layout'
import VoiceTextarea from '@/components/VoiceTextarea'
import {
  StudentReport,
  getTasks,
  getStudentReports,
  getReport,
  createReport,
  updateReport,
  deleteReport,
  generateReportDraft,
} from '@/lib/api'

type TaskOption = {
  id: number
  title: string
  description?: string
  cc?: number
  department?: string
  status?: string
  category?: string
}

function formatDateTime(value?: string | null) {
  if (!value) return 'Just now'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
}

function countWords(text: string) {
  const trimmed = text.trim()
  if (!trimmed) return 0
  return trimmed.split(/\s+/).length
}

export default function ReportsPage() {
  const { user, tasks: contextTasks } = useDashboard()
  const studentUid = user?.uid || user?.studentid || ''

  const [activeTab, setActiveTab] = useState<'editor' | 'history'>('editor')
  const [reports, setReports] = useState<StudentReport[]>([])
  const [taskOptions, setTaskOptions] = useState<TaskOption[]>([])
  const [loadingReports, setLoadingReports] = useState(true)
  const [reportsError, setReportsError] = useState('')

  // Form state
  const [editingReportId, setEditingReportId] = useState<number | null>(null)
  const [title, setTitle] = useState('')
  const [selectedTaskId, setSelectedTaskId] = useState('')
  const [content, setContent] = useState('')
  const [saving, setSaving] = useState(false)

  // AI Writer state
  const [aiInstructions, setAiInstructions] = useState('')
  const [generating, setGenerating] = useState(false)
  const [aiError, setAiError] = useState('')
  const [previousContent, setPreviousContent] = useState<string | null>(null)
  const [lastDraftUsedTask, setLastDraftUsedTask] = useState<boolean | null>(null)

  // Feedback banner
  const [feedback, setFeedback] = useState<{ type: 'success' | 'error'; text: string } | null>(null)

  // History / Search / Modals state
  const [searchQuery, setSearchQuery] = useState('')
  const [viewingReport, setViewingReport] = useState<StudentReport | null>(null)
  const [loadingView, setLoadingView] = useState(false)
  const [copiedReportId, setCopiedReportId] = useState<number | null>(null)
  const [deleteTarget, setDeleteTarget] = useState<StudentReport | null>(null)
  const [deleting, setDeleting] = useState(false)

  const showFeedback = useCallback((type: 'success' | 'error', text: string) => {
    setFeedback({ type, text })
    if (type === 'success') {
      setTimeout(() => {
        setFeedback((curr) => (curr?.text === text ? null : curr))
      }, 4000)
    }
  }, [])

  // Merge context tasks with full task list (including completed tasks) from backend
  useEffect(() => {
    let active = true
    const loadAllTasks = async () => {
      try {
        const apiTasks = await getTasks(true)
        if (!active) return
        const map = new Map<number, TaskOption>()
        if (Array.isArray(contextTasks)) {
          contextTasks.forEach((t: any) => {
            const id = Number(t.id ?? t.taskid)
            if (id) {
              map.set(id, {
                id,
                title: t.title,
                description: t.description,
                cc: t.cc ?? t.creditcoins,
                department: t.department,
                status: t.status,
                category: t.category,
              })
            }
          })
        }
        if (Array.isArray(apiTasks)) {
          apiTasks.forEach((t: any) => {
            const id = Number(t.id ?? t.taskid)
            if (id) {
              map.set(id, {
                id,
                title: t.title,
                description: t.description,
                cc: t.cc ?? t.creditcoins,
                department: t.department,
                status: t.status,
                category: t.category,
              })
            }
          })
        }
        setTaskOptions(Array.from(map.values()).sort((a, b) => b.id - a.id))
      } catch {
        if (!active) return
        setTaskOptions(
          (contextTasks || []).map((t: any) => ({
            id: Number(t.id ?? t.taskid),
            title: t.title,
            description: t.description,
            cc: t.cc ?? t.creditcoins,
            department: t.department,
            status: t.status,
            category: t.category,
          }))
        )
      }
    }
    loadAllTasks()
    return () => {
      active = false
    }
  }, [contextTasks])

  const loadReports = useCallback(async () => {
    if (!studentUid) return
    setLoadingReports(true)
    setReportsError('')
    try {
      const data = await getStudentReports(studentUid)
      setReports(Array.isArray(data) ? data : [])
    } catch (err: any) {
      setReportsError(err.message || 'Failed to load your reports.')
    } finally {
      setLoadingReports(false)
    }
  }, [studentUid])

  useEffect(() => {
    loadReports()
  }, [loadReports])

  // Close modals on Escape key
  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') {
        if (deleteTarget && !deleting) {
          setDeleteTarget(null)
        } else if (viewingReport) {
          setViewingReport(null)
        }
      }
    }
    window.addEventListener('keydown', onKeyDown)
    return () => window.removeEventListener('keydown', onKeyDown)
  }, [viewingReport, deleteTarget, deleting])

  const selectedTask = useMemo(() => {
    if (!selectedTaskId) return null
    return taskOptions.find((t) => String(t.id) === selectedTaskId) || null
  }, [taskOptions, selectedTaskId])

  const filteredReports = useMemo(() => {
    const q = searchQuery.trim().toLowerCase()
    if (!q) return reports
    return reports.filter((r) => {
      const haystack = `${r.title} ${r.content} ${r.taskTitle || ''}`.toLowerCase()
      return haystack.includes(q)
    })
  }, [reports, searchQuery])

  const resetForm = () => {
    setEditingReportId(null)
    setTitle('')
    setSelectedTaskId('')
    setContent('')
    setAiInstructions('')
    setAiError('')
    setPreviousContent(null)
    setLastDraftUsedTask(null)
  }

  const handleSaveReport = async (event: React.FormEvent) => {
    event.preventDefault()
    const cleanTitle = title.trim()
    const cleanContent = content.trim()

    if (!cleanTitle) {
      showFeedback('error', 'Please enter a report title.')
      return
    }
    if (!cleanContent) {
      showFeedback('error', 'Please enter report content before saving.')
      return
    }

    const payload = {
      title: cleanTitle,
      content: cleanContent,
      taskId: selectedTaskId ? Number(selectedTaskId) : null,
    }

    setSaving(true)
    setFeedback(null)
    try {
      if (editingReportId !== null) {
        const updated: StudentReport = await updateReport(editingReportId, payload)
        setReports((prev) =>
          prev
            .map((r) => (r.reportId === updated.reportId ? updated : r))
            .sort((a, b) => new Date(b.updatedAt || 0).getTime() - new Date(a.updatedAt || 0).getTime())
        )
        showFeedback('success', 'Report updated successfully.')
      } else {
        const created: StudentReport = await createReport(payload)
        setReports((prev) => [created, ...prev])
        showFeedback('success', 'Report saved to your history.')
      }
      resetForm()
    } catch (err: any) {
      showFeedback('error', err.message || 'Could not save report. Please try again.')
    } finally {
      setSaving(false)
    }
  }

  const handleGenerateReport = async () => {
    const cleanInstructions = aiInstructions.trim()
    if (!cleanInstructions) {
      setAiError('Enter a few bullet points or instructions before generating a draft.')
      return
    }

    setGenerating(true)
    setAiError('')
    setFeedback(null)
    try {
      const res = await generateReportDraft({
        instructions: cleanInstructions,
        taskId: selectedTaskId ? Number(selectedTaskId) : null,
        title: title.trim() || undefined,
      })
      const generatedText = (res?.draft || res?.content || '').trim()
      if (!generatedText) {
        setAiError('The AI writer returned an empty draft. Please try again.')
        return
      }
      setPreviousContent(content)
      setContent(generatedText)
      setLastDraftUsedTask(Boolean(res?.taskContextUsed))
      showFeedback('success', 'Draft generated! Review, edit as needed, and save your report.')
    } catch (err: any) {
      setAiError(err.message || 'Failed to generate report draft.')
    } finally {
      setGenerating(false)
    }
  }

  const handleUndoDraft = () => {
    if (previousContent === null) return
    setContent(previousContent)
    setPreviousContent(null)
    setLastDraftUsedTask(null)
  }

  const handleStartView = async (report: StudentReport) => {
    setViewingReport(report)
    setLoadingView(true)
    try {
      const fresh: StudentReport = await getReport(report.reportId)
      setViewingReport(fresh)
    } catch (err: any) {
      showFeedback('error', err.message || 'Failed to load full report details.')
    } finally {
      setLoadingView(false)
    }
  }

  const handleStartEdit = async (report: StudentReport) => {
    setFeedback(null)
    setAiError('')
    try {
      const fresh: StudentReport = await getReport(report.reportId)
      setEditingReportId(fresh.reportId)
      setTitle(fresh.title)
      setSelectedTaskId(fresh.taskId ? String(fresh.taskId) : '')
      setContent(fresh.content)
      setPreviousContent(null)
      setLastDraftUsedTask(null)
      setViewingReport(null)
      setActiveTab('editor')
    } catch (err: any) {
      showFeedback('error', err.message || 'Unable to load report for editing.')
    }
  }

  const handleConfirmDelete = async () => {
    if (!deleteTarget) return
    setDeleting(true)
    setFeedback(null)
    try {
      await deleteReport(deleteTarget.reportId)
      setReports((prev) => prev.filter((r) => r.reportId !== deleteTarget.reportId))
      if (editingReportId === deleteTarget.reportId) {
        resetForm()
      }
      if (viewingReport?.reportId === deleteTarget.reportId) {
        setViewingReport(null)
      }
      setDeleteTarget(null)
      showFeedback('success', 'Report deleted successfully.')
    } catch (err: any) {
      showFeedback('error', err.message || 'Failed to delete report.')
    } finally {
      setDeleting(false)
    }
  }

  const handleCopyContent = async (report: StudentReport) => {
    try {
      await navigator.clipboard.writeText(`${report.title}\n\n${report.content}`)
      setCopiedReportId(report.reportId)
      setTimeout(() => setCopiedReportId(null), 2000)
    } catch {
      showFeedback('error', 'Could not copy report to clipboard.')
    }
  }

  const contentWords = countWords(content)

  return (
    <div className="space-y-4">
      {/* Page Header */}
      <div className="overflow-hidden rounded-xl border border-border bg-card">
        <div className="flex flex-col gap-3 px-5 py-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <h1 className="flex items-center gap-2 text-lg font-bold text-foreground">
              <i className="ti ti-file-text text-xl text-primary" aria-hidden="true" />
              My Reports
            </h1>
            <p className="mt-0.5 text-xs text-muted-foreground">
              Draft activity reports manually or with the AI Report Writer, and manage your saved report history.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <span className="inline-flex items-center gap-1.5 rounded-full border border-border bg-background px-3 py-1 text-xs font-semibold text-foreground">
              <i className="ti ti-archive text-sm text-primary" aria-hidden="true" />
              {reports.length} Saved
            </span>
          </div>
        </div>

        {/* Navigation Tabs */}
        <div className="flex border-t border-border bg-background/40 px-3 pt-2" role="tablist" aria-label="Reports sections">
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'editor'}
            onClick={() => setActiveTab('editor')}
            className={`flex items-center gap-2 border-b-2 px-4 py-2 text-xs font-semibold transition-colors ${
              activeTab === 'editor'
                ? 'border-primary text-primary'
                : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            <i className={`ti ${editingReportId !== null ? 'ti-edit' : 'ti-file-plus'} text-sm`} aria-hidden="true" />
            {editingReportId !== null ? 'Edit Report' : 'New Report'}
          </button>

          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'history'}
            onClick={() => setActiveTab('history')}
            className={`flex items-center gap-2 border-b-2 px-4 py-2 text-xs font-semibold transition-colors ${
              activeTab === 'history'
                ? 'border-primary text-primary'
                : 'border-transparent text-muted-foreground hover:text-foreground'
            }`}
          >
            <i className="ti ti-history text-sm" aria-hidden="true" />
            History
            <span className="rounded-full bg-secondary px-1.5 py-0.5 text-[10px] font-bold text-foreground">
              {reports.length}
            </span>
          </button>
        </div>
      </div>

      {/* Inline Feedback Banner */}
      {feedback && (
        <div
          role={feedback.type === 'error' ? 'alert' : 'status'}
          className={`flex items-start justify-between gap-3 rounded-xl border px-4 py-3 text-xs font-medium ${
            feedback.type === 'success'
              ? 'border-accent/40 bg-accent/10 text-foreground'
              : 'border-destructive/40 bg-destructive/10 text-destructive'
          }`}
        >
          <div className="flex items-center gap-2">
            <i
              className={`ti ${feedback.type === 'success' ? 'ti-circle-check text-accent' : 'ti-alert-circle'} text-base shrink-0`}
              aria-hidden="true"
            />
            <span>{feedback.text}</span>
          </div>
          <button
            type="button"
            onClick={() => setFeedback(null)}
            aria-label="Dismiss notification"
            className="text-muted-foreground hover:text-foreground"
          >
            <i className="ti ti-x text-sm" aria-hidden="true" />
          </button>
        </div>
      )}

      {/* Editor Tab */}
      {activeTab === 'editor' && (
        <form onSubmit={handleSaveReport} className="overflow-hidden rounded-xl border border-border bg-card">
          <div className="flex items-center justify-between border-b border-border px-5 py-3.5">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <i className={`ti ${editingReportId !== null ? 'ti-edit' : 'ti-pencil'} text-base text-primary`} aria-hidden="true" />
              {editingReportId !== null ? `Editing Report #${editingReportId}` : 'Create a New Report'}
            </h2>

            {editingReportId !== null && (
              <button
                type="button"
                onClick={resetForm}
                className="rounded-lg border border-border bg-background px-3 py-1 text-xs font-medium text-muted-foreground transition-colors hover:text-foreground"
              >
                Cancel Edit
              </button>
            )}
          </div>

          <div className="space-y-5 p-5">
            {/* Title & Task Row */}
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <div>
                <label htmlFor="report-title" className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Report Title <span className="text-destructive">*</span>
                </label>
                <input
                  id="report-title"
                  type="text"
                  maxLength={255}
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  placeholder="e.g., Tech Fest Poster Design Summary"
                  required
                  className="w-full rounded-lg border border-border bg-input px-3.5 py-2 text-sm text-foreground placeholder:text-muted-foreground/70 focus:border-primary focus:outline-none"
                />
              </div>

              <div>
                <label htmlFor="report-task" className="mb-1.5 block text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Related Task <span className="font-normal normal-case text-muted-foreground">(Optional)</span>
                </label>
                <select
                  id="report-task"
                  value={selectedTaskId}
                  onChange={(e) => setSelectedTaskId(e.target.value)}
                  className="w-full rounded-lg border border-border bg-input px-3.5 py-2 text-sm text-foreground focus:border-primary focus:outline-none"
                >
                  <option value="">No specific task</option>
                  {taskOptions.map((task) => (
                    <option key={task.id} value={String(task.id)}>
                      {task.title}
                      {task.status ? ` (${task.status})` : ''}
                    </option>
                  ))}
                </select>
              </div>
            </div>

            {selectedTask && (
              <div className="rounded-lg border border-border bg-background/70 px-3.5 py-2.5 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-semibold text-foreground">{selectedTask.title}</span>
                  {selectedTask.department && (
                    <span className="rounded-full bg-secondary px-2 py-0.5 text-[10px] font-medium text-muted-foreground">
                      {selectedTask.department}
                    </span>
                  )}
                  {selectedTask.cc !== undefined && (
                    <span className="rounded-full bg-secondary px-2 py-0.5 text-[10px] font-semibold text-coin">
                      {selectedTask.cc} CC
                    </span>
                  )}
                </div>
                {selectedTask.description && (
                  <p className="mt-1 line-clamp-2 text-muted-foreground">{selectedTask.description}</p>
                )}
              </div>
            )}

            {/* AI Report Writer Section */}
            <section
              aria-labelledby="ai-writer-heading"
              className="rounded-xl border border-primary/25 bg-secondary/40 p-4"
            >
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div>
                  <h3 id="ai-writer-heading" className="flex items-center gap-1.5 text-xs font-bold uppercase tracking-wider text-primary">
                    <i className="ti ti-sparkles text-sm" aria-hidden="true" />
                    AI Report Writer
                  </h3>
                  <p className="mt-0.5 text-xs text-muted-foreground">
                    Add bullet points or key notes below and generate an editable draft report.
                  </p>
                </div>

                {selectedTask && (
                  <span className="inline-flex items-center gap-1 rounded-full border border-primary/30 bg-card px-2.5 py-0.5 text-[11px] font-medium text-primary">
                    <i className="ti ti-link text-xs" aria-hidden="true" />
                    Uses selected task context
                  </span>
                )}
              </div>

              <label htmlFor="ai-instructions" className="sr-only">
                Bullet points or instructions for AI Report Writer
              </label>
              <textarea
                id="ai-instructions"
                rows={4}
                maxLength={4000}
                value={aiInstructions}
                onChange={(e) => {
                  setAiInstructions(e.target.value)
                  if (aiError) setAiError('')
                }}
                placeholder={`- Designed A3 event poster in Canva with schedule and sponsor logos\n- Coordinated review with faculty lead and updated color contrast\n- Delivered print-ready PDF before deadline`}
                className="mt-3 w-full resize-y rounded-lg border border-border bg-input px-3.5 py-2.5 text-sm text-foreground placeholder:text-muted-foreground/70 focus:border-primary focus:outline-none"
              />

              {aiError && (
                <div
                  role="alert"
                  className="mt-2.5 flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs text-destructive"
                >
                  <i className="ti ti-alert-triangle mt-0.5 shrink-0 text-sm" aria-hidden="true" />
                  <span>{aiError}</span>
                </div>
              )}

              <div className="mt-3 flex flex-wrap items-center justify-between gap-2">
                <span className="text-[11px] text-muted-foreground">
                  {aiInstructions.length}/4000 chars · Draft populates the editor below for review.
                </span>

                <button
                  type="button"
                  onClick={handleGenerateReport}
                  disabled={generating || !aiInstructions.trim()}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <i
                    className={`ti ${generating ? 'ti-loader-2 animate-spin' : 'ti-sparkles'} text-sm`}
                    aria-hidden="true"
                  />
                  {generating ? 'Generating...' : 'Generate Report'}
                </button>
              </div>
            </section>

            {/* Editable Report Content */}
            <div>
              <div className="mb-1.5 flex flex-wrap items-center justify-between gap-2">
                <label htmlFor="report-content" className="block text-xs font-semibold uppercase tracking-wider text-muted-foreground">
                  Report Content <span className="text-destructive">*</span>
                </label>

                <div className="flex items-center gap-3">
                  {lastDraftUsedTask !== null && (
                    <span className="text-[11px] text-muted-foreground">
                      {lastDraftUsedTask ? 'AI draft included task context' : 'AI draft generated from notes'}
                    </span>
                  )}
                  {previousContent !== null && (
                    <button
                      type="button"
                      onClick={handleUndoDraft}
                      className="inline-flex items-center gap-1 text-[11px] font-semibold text-primary hover:underline"
                    >
                      <i className="ti ti-arrow-back-up text-xs" aria-hidden="true" />
                      Undo AI draft
                    </button>
                  )}
                  <span className="text-[11px] text-muted-foreground">
                    {contentWords} {contentWords === 1 ? 'word' : 'words'}
                  </span>
                </div>
              </div>

              <VoiceTextarea
                id="report-content"
                rows={11}
                value={content}
                onChange={(nextValue) => setContent(nextValue)}
                placeholder="Write your report here, use Voice Typing above, or generate an editable draft with the AI Report Writer..."
                required
                className="w-full resize-y rounded-lg border border-border bg-input px-3.5 py-3 text-sm leading-relaxed text-foreground placeholder:text-muted-foreground/70 focus:border-primary focus:outline-none"
              />
            </div>

            {/* Footer Actions */}
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-border pt-4">
              <button
                type="button"
                onClick={resetForm}
                disabled={saving || generating}
                className="rounded-lg border border-border bg-background px-4 py-2 text-xs font-semibold text-muted-foreground transition-colors hover:text-foreground disabled:opacity-50"
              >
                {editingReportId !== null ? 'Cancel Edit' : 'Clear Form'}
              </button>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => setActiveTab('history')}
                  className="rounded-lg border border-border bg-background px-4 py-2 text-xs font-semibold text-foreground transition-colors hover:bg-secondary"
                >
                  View History ({reports.length})
                </button>
                <button
                  type="submit"
                  disabled={saving || generating}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-primary px-5 py-2 text-xs font-semibold text-primary-foreground transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-50"
                >
                  <i className={`ti ${saving ? 'ti-loader-2 animate-spin' : 'ti-device-floppy'} text-sm`} aria-hidden="true" />
                  {saving ? 'Saving...' : editingReportId !== null ? 'Update Report' : 'Save Report'}
                </button>
              </div>
            </div>
          </div>
        </form>
      )}

      {/* History Tab */}
      {activeTab === 'history' && (
        <div className="overflow-hidden rounded-xl border border-border bg-card">
          <div className="flex flex-col gap-3 border-b border-border px-5 py-3.5 sm:flex-row sm:items-center sm:justify-between">
            <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
              <i className="ti ti-history text-base text-primary" aria-hidden="true" />
              Saved Reports History
            </h2>

            <div className="relative w-full sm:w-64">
              <i
                className="ti ti-search pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-sm text-muted-foreground"
                aria-hidden="true"
              />
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search title, task, or content..."
                aria-label="Search reports"
                className="w-full rounded-lg border border-border bg-input py-1.5 pl-9 pr-3 text-xs text-foreground placeholder:text-muted-foreground/70 focus:border-primary focus:outline-none"
              />
            </div>
          </div>

          <div className="p-4">
            {loadingReports ? (
              <div className="flex items-center justify-center gap-2 py-12 text-xs text-muted-foreground">
                <i className="ti ti-loader-2 animate-spin text-base text-primary" aria-hidden="true" />
                Loading your reports...
              </div>
            ) : reportsError ? (
              <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-4 py-6 text-center">
                <i className="ti ti-alert-circle text-2xl text-destructive" aria-hidden="true" />
                <p className="mt-2 text-xs font-medium text-destructive">{reportsError}</p>
                <button
                  type="button"
                  onClick={loadReports}
                  className="mt-3 rounded-lg border border-border bg-card px-3.5 py-1.5 text-xs font-semibold text-foreground hover:bg-secondary"
                >
                  Retry
                </button>
              </div>
            ) : filteredReports.length === 0 ? (
              <div className="py-12 text-center">
                <i className="ti ti-file-off text-3xl text-muted" aria-hidden="true" />
                <p className="mt-2 text-sm font-medium text-foreground">
                  {reports.length === 0 ? 'No reports saved yet' : 'No matching reports found'}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {reports.length === 0
                    ? 'Create your first report manually or generate a draft with the AI Report Writer.'
                    : 'Try adjusting your search keywords.'}
                </p>
                {reports.length === 0 && (
                  <button
                    type="button"
                    onClick={() => setActiveTab('editor')}
                    className="mt-4 inline-flex items-center gap-1.5 rounded-lg bg-primary px-4 py-2 text-xs font-semibold text-primary-foreground hover:opacity-90"
                  >
                    <i className="ti ti-file-plus text-sm" aria-hidden="true" />
                    Create First Report
                  </button>
                )}
              </div>
            ) : (
              <div className="space-y-3">
                {filteredReports.map((report) => {
                  const words = countWords(report.content)
                  return (
                    <article
                      key={report.reportId}
                      className="rounded-xl border border-border bg-background p-4 transition-colors hover:border-muted-foreground/40"
                    >
                      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                        <div className="min-w-0 flex-1">
                          <h3 className="truncate text-sm font-semibold text-foreground">
                            {report.title}
                          </h3>
                          <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                            {report.taskTitle && (
                              <span className="inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5 font-medium text-foreground">
                                <i className="ti ti-list-check text-xs text-primary" aria-hidden="true" />
                                {report.taskTitle}
                              </span>
                            )}
                            <span>Updated {formatDateTime(report.updatedAt || report.createdAt)}</span>
                            <span>· {words} {words === 1 ? 'word' : 'words'}</span>
                          </div>
                        </div>

                        <div className="flex shrink-0 items-center gap-1.5">
                          <button
                            type="button"
                            onClick={() => handleStartView(report)}
                            className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-secondary"
                          >
                            <i className="ti ti-eye text-sm" aria-hidden="true" />
                            View
                          </button>
                          <button
                            type="button"
                            onClick={() => handleStartEdit(report)}
                            className="inline-flex items-center gap-1 rounded-lg border border-border bg-card px-2.5 py-1.5 text-xs font-medium text-foreground transition-colors hover:bg-secondary"
                          >
                            <i className="ti ti-edit text-sm" aria-hidden="true" />
                            Edit
                          </button>
                          <button
                            type="button"
                            onClick={() => setDeleteTarget(report)}
                            className="inline-flex items-center gap-1 rounded-lg border border-destructive/30 bg-card px-2.5 py-1.5 text-xs font-medium text-destructive transition-colors hover:bg-destructive/10"
                          >
                            <i className="ti ti-trash text-sm" aria-hidden="true" />
                            Delete
                          </button>
                        </div>
                      </div>

                      <p className="mt-2.5 line-clamp-2 whitespace-pre-line text-xs leading-relaxed text-muted-foreground">
                        {report.content}
                      </p>
                    </article>
                  )
                })}
              </div>
            )}
          </div>
        </div>
      )}

      {/* View Report Modal */}
      {viewingReport && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
          onClick={() => setViewingReport(null)}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="view-report-title"
            className="flex max-h-[85vh] w-full max-w-2xl flex-col overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-start justify-between gap-3 border-b border-border px-5 py-4">
              <div className="min-w-0">
                <h2 id="view-report-title" className="text-base font-bold text-foreground">
                  {viewingReport.title}
                </h2>
                <div className="mt-1 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground">
                  {viewingReport.taskTitle && (
                    <span className="inline-flex items-center gap-1 rounded-full bg-secondary px-2 py-0.5 font-medium text-foreground">
                      <i className="ti ti-list-check text-xs text-primary" aria-hidden="true" />
                      {viewingReport.taskTitle}
                    </span>
                  )}
                  <span>Created {formatDateTime(viewingReport.createdAt)}</span>
                  <span>· Updated {formatDateTime(viewingReport.updatedAt || viewingReport.createdAt)}</span>
                </div>
              </div>
              <button
                type="button"
                onClick={() => setViewingReport(null)}
                aria-label="Close report modal"
                className="rounded-lg p-1 text-muted-foreground transition-colors hover:bg-secondary hover:text-foreground"
              >
                <i className="ti ti-x text-lg" aria-hidden="true" />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto px-5 py-4">
              {loadingView ? (
                <div className="flex items-center justify-center gap-2 py-8 text-xs text-muted-foreground">
                  <i className="ti ti-loader-2 animate-spin text-base text-primary" aria-hidden="true" />
                  Refreshing report...
                </div>
              ) : (
                <div className="whitespace-pre-wrap rounded-lg border border-border bg-background p-4 text-sm leading-relaxed text-foreground">
                  {viewingReport.content}
                </div>
              )}
            </div>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-5 py-3">
              <button
                type="button"
                onClick={() => handleCopyContent(viewingReport)}
                className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-3 py-1.5 text-xs font-medium text-foreground hover:bg-secondary"
              >
                <i
                  className={`ti ${copiedReportId === viewingReport.reportId ? 'ti-check text-accent' : 'ti-copy'} text-sm`}
                  aria-hidden="true"
                />
                {copiedReportId === viewingReport.reportId ? 'Copied!' : 'Copy Report'}
              </button>

              <div className="flex items-center gap-2">
                <button
                  type="button"
                  onClick={() => handleStartEdit(viewingReport)}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-background px-3 py-1.5 text-xs font-semibold text-foreground hover:bg-secondary"
                >
                  <i className="ti ti-edit text-sm" aria-hidden="true" />
                  Edit
                </button>
                <button
                  type="button"
                  onClick={() => setViewingReport(null)}
                  className="rounded-lg bg-primary px-4 py-1.5 text-xs font-semibold text-primary-foreground hover:opacity-90"
                >
                  Close
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* Delete Confirmation Modal */}
      {deleteTarget && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4 backdrop-blur-xs"
          onClick={() => {
            if (!deleting) setDeleteTarget(null)
          }}
        >
          <div
            role="dialog"
            aria-modal="true"
            aria-labelledby="delete-report-title"
            className="w-full max-w-md overflow-hidden rounded-xl border border-border bg-card shadow-2xl"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="px-5 py-4">
              <div className="flex items-start gap-3">
                <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-destructive/15 text-destructive">
                  <i className="ti ti-trash text-lg" aria-hidden="true" />
                </div>
                <div>
                  <h2 id="delete-report-title" className="text-sm font-bold text-foreground">
                    Delete Report?
                  </h2>
                  <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                    Are you sure you want to permanently delete{' '}
                    <span className="font-semibold text-foreground">&ldquo;{deleteTarget.title}&rdquo;</span>?
                    This action cannot be undone.
                  </p>
                </div>
              </div>
            </div>

            <div className="flex items-center justify-end gap-2 border-t border-border bg-background/40 px-5 py-3">
              <button
                type="button"
                onClick={() => setDeleteTarget(null)}
                disabled={deleting}
                className="rounded-lg border border-border bg-card px-3.5 py-1.5 text-xs font-semibold text-foreground hover:bg-secondary disabled:opacity-50"
              >
                Cancel
              </button>
              <button
                type="button"
                onClick={handleConfirmDelete}
                disabled={deleting}
                className="inline-flex items-center gap-1.5 rounded-lg bg-destructive px-4 py-1.5 text-xs font-semibold text-white hover:opacity-90 disabled:opacity-50"
              >
                <i className={`ti ${deleting ? 'ti-loader-2 animate-spin' : 'ti-trash'} text-sm`} aria-hidden="true" />
                {deleting ? 'Deleting...' : 'Delete Report'}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  )
}
