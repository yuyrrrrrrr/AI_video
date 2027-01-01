import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import {
  CLIP_STATUS_LABELS,
  clipMediaUrl,
  deleteClip,
  describeError,
  fetchProject,
  retryClip,
  updateClipMasking,
  uploadClips,
  type Clip,
  type ProjectDetail,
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
    project?.clips.some((clip) => clip.status === 'uploaded' || clip.status === 'processing'),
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
          有素材正在等待/执行转码，页面会自动刷新。若长时间未变化，请确认后台已启动：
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
            />
          ))}
        </div>
      )}
    </section>
  )
}

interface ClipCardProps {
  clip: Clip
  onToggleMasking: (clip: Clip, needsMasking: boolean) => void
  onDelete: (clip: Clip) => void
  onRetry: (clip: Clip) => void
}

function ClipCard({ clip, onToggleMasking, onDelete, onRetry }: ClipCardProps) {
  const canEditMasking = clip.status === 'uploaded'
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
          </div>
        </div>
        <div className="row-actions">
          {clip.status === 'failed' && (
            <button type="button" className="button small" onClick={() => onRetry(clip)}>
              重试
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
    </div>
  )
}
