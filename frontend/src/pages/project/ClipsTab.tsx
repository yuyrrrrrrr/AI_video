import { useCallback, useEffect, useRef, useState } from 'react'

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
  retryClip,
  updateClipCategory,
  updateClipMasking,
  uploadClips,
  type Clip,
  type ClipAnalysis,
  type ContentCategory,
  type ProjectDetail,
} from '../../api/client'

interface SelectedFile {
  file: File
  needsMasking: boolean
}

const ANALYSIS_BADGE_CLASS: Record<string, string> = {
  idle: '',
  pending: 'status-processing',
  running: 'status-processing',
  succeeded: 'status-ready',
  failed: 'status-failed',
}

export function ClipsTab({
  project,
  reload,
}: {
  project: ProjectDetail
  reload: (silent?: boolean) => void
}) {
  const [selected, setSelected] = useState<SelectedFile[]>([])
  const [uploading, setUploading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const fileInputRef = useRef<HTMLInputElement | null>(null)

  const hasPending = project.clips.some(
    (clip) =>
      clip.status === 'uploaded' ||
      clip.status === 'processing' ||
      clip.analysis_status === 'pending' ||
      clip.analysis_status === 'running',
  )

  const handlePickFiles = (fileList: FileList | null) => {
    if (!fileList) return
    const picked: SelectedFile[] = Array.from(fileList).map((file) => ({
      file,
      needsMasking: true,
    }))
    setSelected((prev) => [...prev, ...picked])
  }

  const handleUpload = async () => {
    if (selected.length === 0) return
    setUploading(true)
    setNotice(null)
    try {
      const clips = await uploadClips(project.id, selected)
      setSelected([])
      if (fileInputRef.current) fileInputRef.current.value = ''
      setError(null)
      setNotice(`已上传 ${clips.length} 条素材，等待后台任务执行器处理。`)
      reload(true)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setUploading(false)
    }
  }

  return (
    <>
      {error && <div className="banner error">{error}</div>}
      {notice && <div className="banner info">{notice}</div>}
      {hasPending && (
        <div className="banner info">
          有素材正在排队或处理中（转码 / 打码 / 视频分析），状态会自动刷新。若长时间无变化，请确认后台任务执行器已启动：
          <code>cd backend &amp;&amp; python -m app.worker</code>
        </div>
      )}

      <div className="card upload-card">
        <div className="section-head">
          <h3>上传原始素材</h3>
          <span className="muted small-text">
            mp4 / mov · 单条 15 秒–3 分钟 · 单项目最多 20 条 · 单文件 ≤500MB
          </span>
        </div>
        <label className="dropzone">
          <input
            ref={fileInputRef}
            type="file"
            accept=".mp4,.mov,video/mp4,video/quicktime"
            multiple
            className="visually-hidden"
            onChange={(event) => handlePickFiles(event.target.files)}
          />
          <span className="dropzone-icon">⇪</span>
          <span className="dropzone-title">点击选择视频文件（支持多选）</span>
          <span className="dropzone-desc">
            每上传一条素材可单独设置「需要肖像打码」开关，默认开启；打码处理开始前可修改。
          </span>
        </label>

        {selected.length > 0 && (
          <div className="selected-files">
            {selected.map((item, index) => (
              <div className="selected-file" key={`${item.file.name}-${index}`}>
                <span className="selected-file-name">
                  {item.file.name}
                  <span className="muted small-text">
                    （{(item.file.size / 1024 / 1024).toFixed(1)} MB）
                  </span>
                </span>
                <div className="row-actions">
                  <label className="checkbox-label">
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
                  </label>
                  <button
                    type="button"
                    className="button small ghost"
                    onClick={() =>
                      setSelected((prev) => prev.filter((_, i) => i !== index))
                    }
                  >
                    移除
                  </button>
                </div>
              </div>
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

      <div className="section-head section-head-spaced">
        <h3>素材列表</h3>
        <span className="muted small-text">{project.clips.length} / 20 条</span>
      </div>

      {project.clips.length === 0 ? (
        <div className="card empty-state">
          <div className="empty-icon">⇪</div>
          <div className="empty-title">还没有素材</div>
          <div className="empty-desc">
            选择多条 mp4 / mov 视频一次上传；上传完成后会自动转码、打码并进入视频分析。
          </div>
        </div>
      ) : (
        <div className="clip-list">
          {project.clips.map((clip) => (
            <ClipCard key={clip.id} clip={clip} reload={reload} />
          ))}
        </div>
      )}
    </>
  )
}

function ClipCard({ clip, reload }: { clip: Clip; reload: (silent?: boolean) => void }) {
  const [analysis, setAnalysis] = useState<ClipAnalysis | null>(null)
  const [analyzing, setAnalyzing] = useState(false)
  const [categorySaving, setCategorySaving] = useState(false)
  const [expanded, setExpanded] = useState(clip.status === 'ready')
  const [actionError, setActionError] = useState<string | null>(null)

  const canEditMasking = clip.status === 'uploaded'
  const analysisPending =
    clip.analysis_status === 'pending' || clip.analysis_status === 'running'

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

  const act = async (action: () => Promise<unknown>, after?: () => Promise<void>) => {
    setActionError(null)
    try {
      await action()
      if (after) await after()
      reload(true)
    } catch (err) {
      setActionError(describeError(err))
    }
  }

  const handleAnalyze = async () => {
    setAnalyzing(true)
    await act(() => analyzeClip(clip.id))
    setAnalyzing(false)
  }

  const handleCategoryChange = async (category: ContentCategory) => {
    setCategorySaving(true)
    await act(
      () => updateClipCategory(clip.id, category),
      loadAnalysis,
    )
    setCategorySaving(false)
  }

  const handleDelete = () => {
    if (!window.confirm(`确定删除素材「${clip.original_filename}」？`)) return
    void act(() => deleteClip(clip.id))
  }

  return (
    <div className="clip-card">
      <div className="clip-header">
        <div className="clip-title-block">
          <button
            type="button"
            className="clip-expand"
            onClick={() => setExpanded((value) => !value)}
            title={expanded ? '收起' : '展开预览与分析'}
          >
            {expanded ? '▾' : '▸'}
          </button>
          <div>
            <div className="clip-name">{clip.original_filename}</div>
            <div className="clip-meta">
              <span className={`status-badge status-${clip.status}`}>
                {CLIP_STATUS_LABELS[clip.status] ?? clip.status}
              </span>
              {clip.status === 'ready' && (
                <span className={`status-badge ${ANALYSIS_BADGE_CLASS[clip.analysis_status] ?? ''}`}>
                  分析：{ANALYSIS_STATUS_LABELS[clip.analysis_status] ?? clip.analysis_status}
                </span>
              )}
              {clip.duration_seconds != null && (
                <span>时长 {Number(clip.duration_seconds).toFixed(1)} 秒</span>
              )}
              {clip.width != null && clip.height != null && (
                <span>
                  {clip.width}×{clip.height}
                  {clip.rotation_degrees ? `（旋转 ${clip.rotation_degrees}° 已归一化）` : ''}
                </span>
              )}
              {clip.needs_masking && <span className="badge">需打码</span>}
            </div>
          </div>
        </div>
        <div className="row-actions">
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
          {clip.status === 'failed' && (
            <button
              type="button"
              className="button small"
              onClick={() => void act(() => retryClip(clip.id))}
            >
              重试处理
            </button>
          )}
          <button type="button" className="button small danger" onClick={handleDelete}>
            删除
          </button>
        </div>
      </div>

      {clip.failure_reason && <div className="banner error small">{clip.failure_reason}</div>}
      {actionError && <div className="banner error small">{actionError}</div>}

      {expanded && (
        <div className="clip-body">
          <div className="clip-preview-col">
            {clip.status === 'ready' ? (
              <video
                className="clip-preview"
                controls
                preload="metadata"
                src={clipMediaUrl(clip.id)}
              />
            ) : (
              <div className="clip-placeholder">
                {clip.status === 'failed' ? '处理失败' : '处理完成后可预览'}
              </div>
            )}
            <label
              className={canEditMasking ? 'checkbox-label' : 'checkbox-label disabled'}
              title={canEditMasking ? '打码处理开始前可修改' : '处理已开始，打码标注不可修改'}
            >
              <input
                type="checkbox"
                checked={clip.needs_masking}
                disabled={!canEditMasking}
                onChange={(event) =>
                  void act(() => updateClipMasking(clip.id, event.target.checked))
                }
              />
              需要肖像打码{canEditMasking ? '（处理开始前可修改）' : ''}
            </label>
          </div>

          <div className="clip-analysis-col">
            {clip.status !== 'ready' ? (
              <div className="muted small-text">
                {clip.status === 'failed'
                  ? '素材处理失败，可点击「重试处理」。'
                  : '素材正在转码 / 打码，完成后自动进入视频分析。'}
              </div>
            ) : analysisPending ? (
              <div className="muted small-text">视频分析进行中（排队 / 转写 / 评分）…</div>
            ) : clip.analysis_status === 'failed' ? (
              <div className="banner error small">
                视频分析失败，可点击「重试分析」重新运行。{analysis?.transcript_lines?.length ? '' : ''}
              </div>
            ) : analysis ? (
              <AnalysisPanel
                analysis={analysis}
                categorySaving={categorySaving}
                onCategoryChange={handleCategoryChange}
              />
            ) : (
              <div className="muted small-text">尚未分析。</div>
            )}
          </div>
        </div>
      )}
    </div>
  )
}

function AnalysisPanel({
  analysis,
  categorySaving,
  onCategoryChange,
}: {
  analysis: ClipAnalysis
  categorySaving: boolean
  onCategoryChange: (category: ContentCategory) => void
}) {
  return (
    <div className="analysis-panel">
      <div className="analysis-row">
        <label className="field-label" htmlFor={`category-${analysis.clip_id}`}>
          内容分类
        </label>
        <select
          id={`category-${analysis.clip_id}`}
          className="input select compact"
          value={analysis.content_category ?? '知识科普'}
          disabled={categorySaving}
          onChange={(event) => onCategoryChange(event.target.value as ContentCategory)}
        >
          {CONTENT_CATEGORIES.map((category) => (
            <option key={category} value={category}>
              {category}
            </option>
          ))}
        </select>
        {analysis.content_category_source && (
          <span className="badge">
            来源：
            {CATEGORY_SOURCE_LABELS[analysis.content_category_source] ??
              analysis.content_category_source}
          </span>
        )}
        {analysis.degraded && <span className="badge degraded-badge">已降级</span>}
      </div>

      <div className="analysis-grid-two">
        <div className="analysis-section">
          <div className="analysis-title">高光选段（{analysis.highlights.length}）</div>
          {analysis.highlights.length === 0 ? (
            <div className="muted small-text">暂无高光选段</div>
          ) : (
            analysis.highlights.slice(0, 4).map((item, index) => (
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
      </div>

      <div className="analysis-meta">
        <span>镜头 {analysis.shots.length} 个</span>
        <span>
          静音 / 气口 {analysis.silences.length} 段
          {analysis.silences.length > 0 &&
            `（${analysis.silences
              .slice(0, 4)
              .map((s) => `${s.start_seconds.toFixed(1)}–${s.end_seconds.toFixed(1)}s`)
              .join('、')}${analysis.silences.length > 4 ? '…' : ''}）`}
        </span>
      </div>
    </div>
  )
}
