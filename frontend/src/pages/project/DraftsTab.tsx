import { useCallback, useEffect, useState } from 'react'

import {
  EXPORT_STATUS_LABELS,
  batchZipUrl,
  createExportBatch,
  describeError,
  exportDownloadUrl,
  fetchDrafts,
  fetchProjectBatches,
  fetchProjectJobs,
  fetchProjectTopics,
  generateDrafts,
  getExportBatch,
  retryExportBatch,
  type BatchRecord,
  type Clip,
  type Draft,
  type Topic,
} from '../../api/client'
import { DraftEditor } from '../DraftEditor'

const DURATION_OPTIONS = [15, 30, 60]

export function DraftsTab({ projectId, clips }: { projectId: string; clips: Clip[] }) {
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [topics, setTopics] = useState<Topic[]>([])
  const [selectedDraftId, setSelectedDraftId] = useState<string | null>(null)
  const [targetDuration, setTargetDuration] = useState(30)
  const [candidateCount, setCandidateCount] = useState(3)
  const [topicId, setTopicId] = useState('')
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [batchSelected, setBatchSelected] = useState<string[]>([])
  const [batch, setBatch] = useState<BatchRecord | null>(null)
  const [batchError, setBatchError] = useState<string | null>(null)
  const [batchSubmitting, setBatchSubmitting] = useState(false)

  const reloadDrafts = useCallback(async () => {
    try {
      const list = await fetchDrafts(projectId)
      setDrafts(list)
      setSelectedDraftId((prev) =>
        prev && list.some((draft) => draft.id === prev) ? prev : (list[0]?.id ?? null),
      )
      setBatchSelected((prev) => prev.filter((id) => list.some((draft) => draft.id === id)))
    } catch (err) {
      setError(describeError(err))
    }
  }, [projectId])

  useEffect(() => {
    reloadDrafts()
    fetchProjectTopics(projectId)
      .then((list) => setTopics(list.filter((topic) => topic.adopted_at)))
      .catch(() => setTopics([]))
    fetchProjectBatches(projectId)
      .then((list) => setBatch(list[0] ?? null))
      .catch(() => setBatch(null))
  }, [projectId, reloadDrafts])

  const batchActive = batch != null && (batch.status === 'pending' || batch.status === 'running')
  useEffect(() => {
    if (!batch || !batchActive) return
    const timer = window.setInterval(() => {
      getExportBatch(batch.id)
        .then(setBatch)
        .catch((err: unknown) => setBatchError(describeError(err)))
    }, 1500)
    return () => window.clearInterval(timer)
  }, [batch, batchActive])

  const waitForJob = async (jobId: string) => {
    for (let attempt = 0; attempt < 120; attempt += 1) {
      const jobs = await fetchProjectJobs(projectId, 'generate_drafts')
      const job = jobs.find((item) => item.id === jobId)
      if (job && (job.status === 'succeeded' || job.status === 'failed')) return job
      await new Promise((resolve) => window.setTimeout(resolve, 1500))
    }
    throw new Error('草稿生成超时，请稍后在任务状态中查看')
  }

  const handleGenerate = async () => {
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const started = await generateDrafts(projectId, {
        target_duration_seconds: targetDuration,
        candidate_count: candidateCount,
        topic_id: topicId || null,
      })
      const job = await waitForJob(started.job_id)
      if (job.status === 'failed') {
        setError(job.error_message ?? '草稿生成失败')
      } else {
        await reloadDrafts()
        const warning = job.result?.warning
        setNotice(
          typeof warning === 'string' && warning
            ? `候选草稿已生成。${warning}`
            : `候选草稿已生成（${targetDuration} 秒 · ${candidateCount} 条）。`,
        )
      }
    } catch (err) {
      setError(describeError(err))
    } finally {
      setGenerating(false)
    }
  }

  const toggleBatchDraft = (draftId: string, checked: boolean) => {
    setBatchSelected((prev) =>
      checked ? [...new Set([...prev, draftId])] : prev.filter((id) => id !== draftId),
    )
  }

  const handleBatchExport = async () => {
    if (batchSelected.length === 0) return
    setBatchSubmitting(true)
    setBatchError(null)
    try {
      setBatch(await createExportBatch(projectId, batchSelected))
      setBatchSelected([])
    } catch (err) {
      setBatchError(describeError(err))
    } finally {
      setBatchSubmitting(false)
    }
  }

  const handleBatchRetry = async () => {
    if (!batch) return
    try {
      setBatch(await retryExportBatch(batch.id))
      setBatchError(null)
    } catch (err) {
      setBatchError(describeError(err))
    }
  }

  const selectedDraft = drafts.find((draft) => draft.id === selectedDraftId) ?? null

  return (
    <>
      {error && <div className="banner error">{error}</div>}
      {notice && <div className="banner success">{notice}</div>}

      <div className="card generator-card">
        <div className="section-head">
          <h3>生成候选草稿</h3>
          <span className="muted small-text">
            编导 agent 按目标时长与选题（可选）自动编排，重新生成会替换现有候选
          </span>
        </div>
        <div className="generator-row">
          <div className="form-field">
            <span className="field-label">目标时长</span>
            <div className="segment-group">
              {DURATION_OPTIONS.map((seconds) => (
                <button
                  key={seconds}
                  type="button"
                  className={targetDuration === seconds ? 'segment-btn active' : 'segment-btn'}
                  onClick={() => setTargetDuration(seconds)}
                >
                  {seconds} 秒
                </button>
              ))}
            </div>
          </div>
          <div className="form-field narrow">
            <label className="field-label" htmlFor="candidate-count">
              候选数
            </label>
            <input
              id="candidate-count"
              type="number"
              min={1}
              max={10}
              className="input"
              value={candidateCount}
              onChange={(event) =>
                setCandidateCount(Math.max(1, Math.min(10, Number(event.target.value) || 1)))
              }
            />
          </div>
          <div className="form-field grow">
            <label className="field-label" htmlFor="draft-topic">
              选题（可选）
            </label>
            <select
              id="draft-topic"
              className="input select"
              value={topicId}
              onChange={(event) => setTopicId(event.target.value)}
            >
              <option value="">不选择题（按高光自动编排）</option>
              {topics.map((topic) => (
                <option key={topic.id} value={topic.id}>
                  {topic.title}
                </option>
              ))}
            </select>
          </div>
          <button
            type="button"
            className="button primary"
            onClick={handleGenerate}
            disabled={generating}
          >
            {generating ? '编导编排中…' : drafts.length > 0 ? '重新生成候选' : '生成候选草稿'}
          </button>
        </div>
        {topics.length === 0 && (
          <div className="field-hint">
            还没有已采用的选题，可先到「选题策划」让点子王生成并采用一条。
          </div>
        )}
      </div>

      {drafts.length === 0 ? (
        <div className="card empty-state">
          <div className="empty-icon">✂</div>
          <div className="empty-title">还没有剪辑草稿</div>
          <div className="empty-desc">
            素材完成视频分析后，在上方选择目标时长与候选数并点击「生成候选草稿」。
          </div>
        </div>
      ) : (
        <div className="candidate-layout">
          <aside className="card candidate-panel">
            <div className="section-head">
              <h3>候选草稿</h3>
              <span className="count-pill">{drafts.length}</span>
            </div>
            <div className="candidate-list">
              {drafts.map((draft) => (
                <div
                  key={draft.id}
                  className={
                    draft.id === selectedDraftId ? 'candidate-card active' : 'candidate-card'
                  }
                >
                  <label className="candidate-check" title="选择用于批量导出">
                    <input
                      type="checkbox"
                      checked={batchSelected.includes(draft.id)}
                      onChange={(event) => toggleBatchDraft(draft.id, event.target.checked)}
                    />
                  </label>
                  <button
                    type="button"
                    className="candidate-main"
                    onClick={() => setSelectedDraftId(draft.id)}
                  >
                    <span className="candidate-title">{draft.title ?? '候选'}</span>
                    <span className="candidate-meta">
                      {draft.total_duration_seconds.toFixed(1)} 秒 ·{' '}
                      {draft.content_category ?? '未分类'}
                      {draft.includes_disclaimer ? ' · 含提示语' : ''}
                    </span>
                  </button>
                </div>
              ))}
            </div>
            <div className="candidate-footer">
              <button
                type="button"
                className="button primary small"
                disabled={batchSubmitting || batchSelected.length === 0}
                onClick={handleBatchExport}
              >
                {batchSubmitting
                  ? '提交中…'
                  : `批量导出选中（${batchSelected.length}）`}
              </button>
              <span className="field-hint">逐条渲染成片后打包为 zip</span>
            </div>
          </aside>

          <div className="candidate-main-col">
            {selectedDraft && (
              <DraftEditor
                draft={selectedDraft}
                clips={clips}
                onUpdated={(updated) => {
                  setDrafts((prev) =>
                    prev.map((item) => (item.id === updated.id ? updated : item)),
                  )
                  setNotice('已自动保存')
                }}
              />
            )}
          </div>
        </div>
      )}

      {batchError && <div className="banner error">{batchError}</div>}
      {batch && (
        <div className="card batch-panel">
          <div className="section-head">
            <h3>批量导出批次</h3>
            <span className="muted small-text">
              共 {batch.summary.total} 条 · 成功 {batch.summary.succeeded} · 失败{' '}
              {batch.summary.failed}
              {batch.summary.pending + batch.summary.running > 0
                ? ` · 进行中 ${batch.summary.pending + batch.summary.running}`
                : ''}
            </span>
          </div>
          <div className="export-status">
            <span
              className={
                batch.status === 'succeeded'
                  ? 'status-badge status-ready'
                  : batch.status === 'failed'
                    ? 'status-badge status-failed'
                    : 'status-badge status-processing'
              }
            >
              {EXPORT_STATUS_LABELS[batch.status] ?? batch.status}（{batch.progress}%）
            </span>
            {batchActive && (
              <div className="progress-bar">
                <div className="progress-fill" style={{ width: `${batch.progress}%` }} />
              </div>
            )}
            {batch.status === 'succeeded' && batch.zip_available && (
              <a className="button small primary" href={batchZipUrl(batch.id)}>
                下载 zip
              </a>
            )}
            {batch.status === 'failed' && batch.zip_available && (
              <a className="button small" href={batchZipUrl(batch.id)}>
                下载部分成功 zip
              </a>
            )}
            {batch.status === 'failed' && (
              <button type="button" className="button small" onClick={handleBatchRetry}>
                重试失败项
              </button>
            )}
          </div>
          {batch.error_message && (
            <div className="banner error small">{batch.error_message}</div>
          )}
          <div className="batch-items">
            {batch.items.map((item) => (
              <div className="batch-item" key={item.id}>
                <span className="batch-item-title">
                  {item.draft_title ?? item.draft_id.slice(0, 8)}
                </span>
                <span
                  className={
                    item.status === 'succeeded'
                      ? 'status-badge status-ready'
                      : item.status === 'failed'
                        ? 'status-badge status-failed'
                        : 'status-badge status-processing'
                  }
                >
                  {EXPORT_STATUS_LABELS[item.status] ?? item.status}
                  {item.status === 'running' ? ` ${item.progress}%` : ''}
                </span>
                {item.error_message && (
                  <span className="field-hint danger-text">{item.error_message}</span>
                )}
                {item.status === 'succeeded' && (
                  <a className="button small" href={exportDownloadUrl(item.id)}>
                    下载成片
                  </a>
                )}
              </div>
            ))}
          </div>
        </div>
      )}
    </>
  )
}
