import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import {
  ANALYSIS_STATUS_LABELS,
  CATEGORY_SOURCE_LABELS,
  CLIP_STATUS_LABELS,
  CONTENT_CATEGORIES,
  analyzeClip,
  clipMediaUrl,
  deleteClip,
  describeError,
  fetchClipAnalysis,
  fetchDrafts,
  fetchProject,
  fetchProjectJobs,
  fetchProjectTopics,
  generateDrafts,
  retryClip,
  updateClipCategory,
  updateClipMasking,
  uploadClips,
  type Clip,
  type ClipAnalysis,
  type ContentCategory,
  type Draft,
  type ProjectDetail,
  type Topic,
} from '../api/client'

interface SelectedFile {
  file: File
  needsMasking: boolean
}

export function ProjectDetailPage() {
  const { projectId } = useParams<{ projectId: string }>()
  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [selected, setSelected] = useState<SelectedFile[]>([])
  const [uploading, setUploading] = useState(false)
  const [notice, setNotice] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const load = useCallback(
    async (silent = false) => {
      if (!projectId) return
      if (!silent) setLoading(true)
      try {
        const data = await fetchProject(projectId)
        setProject(data)
        if (!silent) setError(null)
      } catch (err) {
        if (!silent) setError(describeError(err))
      } finally {
        if (!silent) setLoading(false)
      }
    },
    [projectId],
  )

  useEffect(() => {
    load()
  }, [load])

  const hasPending = Boolean(
    project?.clips.some(
      (clip) =>
        clip.status === 'uploaded' ||
        clip.status === 'processing' ||
        clip.analysis_status === 'pending' ||
        clip.analysis_status === 'running',
    ),
  )

  useEffect(() => {
    if (!hasPending) return
    const timer = window.setInterval(() => {
      load(true)
    }, 2000)
    return () => window.clearInterval(timer)
  }, [hasPending, load])

  const handlePickFiles = (fileList: FileList | null) => {
    if (!fileList) return
    const picked: SelectedFile[] = Array.from(fileList).map((file) => ({
      file,
      needsMasking: true,
    }))
    setSelected((prev) => [...prev, ...picked])
  }

  const handleUpload = async () => {
    if (!projectId || selected.length === 0) return
    setUploading(true)
    setNotice(null)
    try {
      const clips = await uploadClips(projectId, selected)
      setSelected([])
      if (fileInputRef.current) fileInputRef.current.value = ''
      setError(null)
      setNotice(`已上传 ${clips.length} 条素材，等待后台执行器转码。`)
      await load(true)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setUploading(false)
    }
  }

  const handleToggleMasking = async (clip: Clip, needsMasking: boolean) => {
    try {
      await updateClipMasking(clip.id, needsMasking)
      setError(null)
      await load(true)
    } catch (err) {
      setError(describeError(err))
    }
  }

  const handleDeleteClip = async (clip: Clip) => {
    if (!window.confirm(`确定删除素材「${clip.original_filename}」？`)) return
    try {
      await deleteClip(clip.id)
      setError(null)
      await load(true)
    } catch (err) {
      setError(describeError(err))
    }
  }

  const handleRetry = async (clip: Clip) => {
    try {
      await retryClip(clip.id)
      setError(null)
      await load(true)
    } catch (err) {
      setError(describeError(err))
    }
  }

  if (loading && !project) {
    return (
      <section>
        <div className="empty-state">
          <div className="empty-desc">加载中…</div>
        </div>
      </section>
    )
  }

  if (!project) {
    return (
      <section>
        <header className="page-header">
          <div>
            <h2>项目不存在</h2>
            <p className="muted">{error ?? '该项目可能已被删除。'}</p>
          </div>
          <Link className="button" to="/projects">
            返回项目列表
          </Link>
        </header>
      </section>
    )
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <div className="breadcrumb">
            <Link to="/projects">项目</Link> / {project.name}
          </div>
          <h2>{project.name}</h2>
          <p className="muted">
            上传门店实拍的原始素材（mp4 / mov · 单条 15 秒–3 分钟 · 单项目最多 20 条 · 单文件 ≤500MB）。
          </p>
        </div>
        <Link className="button" to="/projects">
          返回列表
        </Link>
      </header>

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}

      <h3 className="section-title">上传原始素材</h3>
      <div className="card upload-card">
        <input
          ref={fileInputRef}
          type="file"
          accept=".mp4,.mov,video/mp4,video/quicktime"
          multiple
          onChange={(event) => handlePickFiles(event.target.files)}
        />
        {selected.length > 0 && (
          <div className="selected-files">
            {selected.map((item, index) => (
              <label className="selected-file" key={`${item.file.name}-${index}`}>
                <span className="selected-file-name">
                  {item.file.name}（{(item.file.size / 1024 / 1024).toFixed(1)} MB）
                </span>
                <span className="checkbox-label">
                  <input
                    type="checkbox"
                    checked={item.needsMasking}
                    onChange={(event) => {
                      const checked = event.target.checked
                      setSelected((prev) =>
                        prev.map((entry, i) =>
                          i === index ? { ...entry, needsMasking: checked } : entry,
                        ),
                      )
                    }}
                  />
                  需要肖像打码
                </span>
              </label>
            ))}
            <div className="row-actions">
              <button
                type="button"
                className="button primary"
                onClick={handleUpload}
                disabled={uploading}
              >
                {uploading ? '上传中…' : `上传 ${selected.length} 条素材`}
              </button>
              <button
                type="button"
                className="button"
                onClick={() => {
                  setSelected([])
                  if (fileInputRef.current) fileInputRef.current.value = ''
                }}
                disabled={uploading}
              >
                清空选择
              </button>
            </div>
          </div>
        )}
      </div>

      <h3 className="section-title">素材列表（{project.clips.length} / 20）</h3>
      {hasPending && (
        <div className="notice-banner">
          有素材正在等待 / 执行转码、打码或视频分析，页面会自动刷新。若长时间未变化，请确认后台已启动：
          <code>python -m app.worker</code>
        </div>
      )}
      {project.clips.length === 0 ? (
        <div className="empty-state">
          <div className="empty-title">还没有素材</div>
          <div className="empty-desc">选择多条 mp4 / mov 视频一次上传，每条可单独设置是否需要肖像打码。</div>
        </div>
      ) : (
        <div className="clip-list">
          {project.clips.map((clip) => (
            <ClipCard
              key={clip.id}
              clip={clip}
              onToggleMasking={handleToggleMasking}
              onDelete={handleDeleteClip}
              onRetry={handleRetry}
              onChanged={() => load(true)}
            />
          ))}
        </div>
      )}

      <DraftsSection projectId={project.id} clips={project.clips} />
    </section>
  )
}

function DraftsSection({ projectId, clips }: { projectId: string; clips: Clip[] }) {
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [topics, setTopics] = useState<Topic[]>([])
  const [selectedDraftId, setSelectedDraftId] = useState<string | null>(null)
  const [targetDuration, setTargetDuration] = useState(30)
  const [candidateCount, setCandidateCount] = useState(3)
  const [topicId, setTopicId] = useState('')
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const reloadDrafts = useCallback(async () => {
    try {
      const list = await fetchDrafts(projectId)
      setDrafts(list)
      setSelectedDraftId((prev) =>
        prev && list.some((draft) => draft.id === prev) ? prev : (list[0]?.id ?? null),
      )
    } catch (err) {
      setError(describeError(err))
    }
  }, [projectId])

  useEffect(() => {
    reloadDrafts()
    fetchProjectTopics(projectId)
      .then((list) => setTopics(list.filter((topic) => topic.adopted_at)))
      .catch(() => setTopics([]))
  }, [projectId, reloadDrafts])

  const waitForJob = async (jobId: string) => {
    for (let attempt = 0; attempt < 120; attempt += 1) {
      const jobs = await fetchProjectJobs(projectId, 'generate_drafts')
      const job = jobs.find((item) => item.id === jobId)
      if (job && (job.status === 'succeeded' || job.status === 'failed')) {
        return job
      }
      await new Promise((resolve) => window.setTimeout(resolve, 1500))
    }
    throw new Error('草稿生成超时，请稍后在任务列表查看状态')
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
            ? `已生成候选草稿。${warning}`
            : '已生成候选草稿。',
        )
      }
    } catch (err) {
      setError(describeError(err))
    } finally {
      setGenerating(false)
    }
  }

  const clipName = (clipId: string) =>
    clips.find((clip) => clip.id === clipId)?.original_filename ?? clipId.slice(0, 8)
  const selectedDraft = drafts.find((draft) => draft.id === selectedDraftId) ?? null

  return (
    <>
      <h3 className="section-title">剪辑草稿（编导 agent）</h3>
      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}

      <div className="card routing-card">
        <div className="form-field">
          <label className="field-label" htmlFor="target-duration">
            目标时长
          </label>
          <select
            id="target-duration"
            className="input select compact"
            value={targetDuration}
            onChange={(event) => setTargetDuration(Number(event.target.value))}
          >
            <option value={15}>15 秒</option>
            <option value={30}>30 秒</option>
            <option value={60}>60 秒</option>
          </select>
        </div>
        <div className="form-field">
          <label className="field-label" htmlFor="candidate-count">
            候选数
          </label>
          <input
            id="candidate-count"
            type="number"
            min={1}
            max={10}
            className="input select compact"
            value={candidateCount}
            onChange={(event) =>
              setCandidateCount(Math.max(1, Math.min(10, Number(event.target.value) || 1)))
            }
          />
        </div>
        <div className="form-field">
          <label className="field-label" htmlFor="draft-topic">
            选题（可选，来自已采用选题）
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
        <div className="row-actions">
          <button
            type="button"
            className="button primary"
            onClick={handleGenerate}
            disabled={generating}
          >
            {generating ? '生成中…' : drafts.length > 0 ? '重新生成候选' : '生成候选草稿'}
          </button>
        </div>
      </div>

      {drafts.length === 0 ? (
        <div className="empty-state">
          <div className="empty-title">还没有剪辑草稿</div>
          <div className="empty-desc">
            素材完成视频分析后，选择目标时长与候选数生成候选草稿；可在下方切换对比。
          </div>
        </div>
      ) : (
        <>
          <div className="draft-tabs">
            {drafts.map((draft) => (
              <button
                key={draft.id}
                type="button"
                className={draft.id === selectedDraftId ? 'draft-tab active' : 'draft-tab'}
                onClick={() => setSelectedDraftId(draft.id)}
              >
                <div className="draft-tab-title">{draft.title ?? '候选'}</div>
                <div className="draft-tab-meta">
                  {draft.total_duration_seconds.toFixed(1)} 秒 · {draft.content_category ?? '未分类'}
                </div>
              </button>
            ))}
          </div>

          {selectedDraft && (
            <div className="card draft-detail">
              <div className="clip-meta">
                <span className="badge">
                  目标 {selectedDraft.target_duration_seconds} 秒 · 实际{' '}
                  {selectedDraft.total_duration_seconds.toFixed(1)} 秒
                </span>
                <span className="badge">
                  分类：{selectedDraft.content_category ?? '未分类'}（
                  {CATEGORY_SOURCE_LABELS[selectedDraft.category_source ?? ''] ??
                    selectedDraft.category_source ??
                    '—'}
                  ）
                </span>
                {selectedDraft.includes_disclaimer && <span className="badge">含科普提示语</span>}
              </div>

              <div className="analysis-section">
                <div className="analysis-title">
                  选段顺序（{selectedDraft.segments.length} 段）
                </div>
                {selectedDraft.segments.map((segment) => (
                  <div className="highlight-item" key={segment.id}>
                    <span className="score-pill">#{segment.order_index + 1}</span>
                    <span>{clipName(segment.clip_id)}</span>
                    <span className="muted small-text">
                      {segment.source_start_seconds.toFixed(1)}s –{' '}
                      {segment.source_end_seconds.toFixed(1)}s（
                      {(segment.source_end_seconds - segment.source_start_seconds).toFixed(1)} 秒）
                    </span>
                  </div>
                ))}
              </div>

              <div className="analysis-section">
                <div className="analysis-title">
                  字幕时间轴（{selectedDraft.subtitles.length} 行）
                </div>
                <ul className="transcript-list">
                  {selectedDraft.subtitles.map((subtitle) => (
                    <li key={subtitle.id}>
                      <span className="time-tag">
                        {subtitle.start_seconds.toFixed(1)}s–{subtitle.end_seconds.toFixed(1)}s
                      </span>
                      {subtitle.text}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </>
      )}
    </>
  )
}

const ANALYSIS_BADGE_CLASS: Record<string, string> = {
  idle: '',
  pending: 'status-processing',
  running: 'status-processing',
  succeeded: 'status-ready',
  failed: 'status-failed',
}

interface ClipCardProps {
  clip: Clip
  onToggleMasking: (clip: Clip, needsMasking: boolean) => void
  onDelete: (clip: Clip) => void
  onRetry: (clip: Clip) => void
  onChanged: () => void
}

function ClipCard({ clip, onToggleMasking, onDelete, onRetry, onChanged }: ClipCardProps) {
  const canEditMasking = clip.status === 'uploaded'
  const [analysis, setAnalysis] = useState<ClipAnalysis | null>(null)
  const [analyzing, setAnalyzing] = useState(false)
  const [categorySaving, setCategorySaving] = useState(false)

  const loadAnalysis = useCallback(async () => {
    if (clip.status !== 'ready' || clip.analysis_status === 'idle') {
      setAnalysis(null)
      return
    }
    try {
      setAnalysis(await fetchClipAnalysis(clip.id))
    } catch {
      setAnalysis(null)
    }
  }, [clip.id, clip.status, clip.analysis_status])

  useEffect(() => {
    loadAnalysis()
  }, [loadAnalysis, clip.updated_at])

  const handleAnalyze = async () => {
    setAnalyzing(true)
    try {
      await analyzeClip(clip.id)
      onChanged()
    } catch (err) {
      window.alert(describeError(err))
    } finally {
      setAnalyzing(false)
    }
  }

  const handleCategoryChange = async (category: ContentCategory) => {
    setCategorySaving(true)
    try {
      await updateClipCategory(clip.id, category)
      await loadAnalysis()
      onChanged()
    } catch (err) {
      window.alert(describeError(err))
    } finally {
      setCategorySaving(false)
    }
  }

  const analysisPending =
    clip.analysis_status === 'pending' || clip.analysis_status === 'running'

  return (
    <div className="clip-card">
      <div className="clip-header">
        <div>
          <div className="clip-name">{clip.original_filename}</div>
          <div className="clip-meta">
            <span className={`status-badge status-${clip.status}`}>
              {CLIP_STATUS_LABELS[clip.status] ?? clip.status}
            </span>
            {clip.duration_seconds != null && (
              <span>时长 {Number(clip.duration_seconds).toFixed(1)} 秒</span>
            )}
            {clip.width != null && clip.height != null && (
              <span>
                {clip.width}×{clip.height}
                {clip.rotation_degrees ? `（已按旋转 ${clip.rotation_degrees}° 归一化）` : ''}
              </span>
            )}
            {clip.status === 'ready' && (
              <span className={`status-badge ${ANALYSIS_BADGE_CLASS[clip.analysis_status] ?? ''}`}>
                分析：{ANALYSIS_STATUS_LABELS[clip.analysis_status] ?? clip.analysis_status}
              </span>
            )}
          </div>
        </div>
        <div className="row-actions">
          {clip.status === 'failed' && (
            <button type="button" className="button small" onClick={() => onRetry(clip)}>
              重试
            </button>
          )}
          {clip.status === 'ready' && (
            <button
              type="button"
              className="button small"
              onClick={handleAnalyze}
              disabled={analyzing || analysisPending}
            >
              {analyzing ? '提交中…' : clip.analysis_status === 'failed' ? '重试分析' : '重新分析'}
            </button>
          )}
          <button
            type="button"
            className="button small danger"
            onClick={() => onDelete(clip)}
          >
            删除
          </button>
        </div>
      </div>

      {clip.failure_reason && <div className="error-banner small">{clip.failure_reason}</div>}

      <label
        className={canEditMasking ? 'checkbox-label' : 'checkbox-label disabled'}
        title={canEditMasking ? '打码处理开始前可修改' : '处理已开始，打码标注不可修改'}
      >
        <input
          type="checkbox"
          checked={clip.needs_masking}
          disabled={!canEditMasking}
          onChange={(event) => onToggleMasking(clip, event.target.checked)}
        />
        需要肖像打码{canEditMasking ? '（处理开始前可修改）' : ''}
      </label>

      {clip.status === 'ready' && (
        <video className="clip-preview" controls preload="metadata" src={clipMediaUrl(clip.id)} />
      )}

      {clip.status === 'ready' && analysis && (
        <div className="analysis-panel">
          <div className="analysis-row">
            <label className="field-label" htmlFor={`category-${clip.id}`}>
              内容分类
            </label>
            <select
              id={`category-${clip.id}`}
              className="input select compact"
              value={analysis.content_category ?? '知识科普'}
              disabled={categorySaving}
              onChange={(event) =>
                handleCategoryChange(event.target.value as ContentCategory)
              }
            >
              {CONTENT_CATEGORIES.map((category) => (
                <option key={category} value={category}>
                  {category}
                </option>
              ))}
            </select>
            {analysis.content_category_source && (
              <span className="badge">
                来源：{CATEGORY_SOURCE_LABELS[analysis.content_category_source] ?? analysis.content_category_source}
              </span>
            )}
            {analysis.degraded && <span className="badge degraded-badge">已降级</span>}
          </div>

          {analysis.analysis_status === 'failed' && (
            <div className="error-banner small">分析失败，可点击「重试分析」重新运行。</div>
          )}

          <div className="analysis-section">
            <div className="analysis-title">高光选段（{analysis.highlights.length}）</div>
            {analysis.highlights.length === 0 ? (
              <div className="muted small-text">暂无高光选段</div>
            ) : (
              analysis.highlights.map((item, index) => (
                <div className="highlight-item" key={index}>
                  <span className="score-pill">{item.score.toFixed(0)} 分</span>
                  <span>
                    {item.start_seconds.toFixed(1)}s – {item.end_seconds.toFixed(1)}s
                  </span>
                  <span className="badge">{item.source === 'llm' ? '大模型' : '启发式兜底'}</span>
                  {item.reason && <span className="muted small-text">{item.reason}</span>}
                </div>
              ))
            )}
          </div>

          <div className="analysis-section">
            <div className="analysis-title">转写字幕（{analysis.transcript_lines.length} 行）</div>
            {analysis.transcript_lines.length === 0 ? (
              <div className="muted small-text">无口播转写</div>
            ) : (
              <ul className="transcript-list">
                {analysis.transcript_lines.map((line) => (
                  <li key={line.line_index}>
                    <span className="time-tag">
                      {line.start_seconds.toFixed(1)}s–{line.end_seconds.toFixed(1)}s
                    </span>
                    {line.text}
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="analysis-meta">
            <span>镜头 {analysis.shots.length} 个</span>
            <span>
              静音 / 气口 {analysis.silences.length} 段
              {analysis.silences.length > 0 &&
                `（${analysis.silences
                  .map((s) => `${s.start_seconds.toFixed(1)}–${s.end_seconds.toFixed(1)}s`)
                  .join('、')}）`}
            </span>
          </div>
        </div>
      )}
    </div>
  )
}
