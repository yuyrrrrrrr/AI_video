import { useCallback, useEffect, useRef, useState } from 'react'

import {
  CATEGORY_SOURCE_LABELS,
  CONTENT_CATEGORIES,
  EXPORT_STATUS_LABELS,
  acknowledgeDraftCompliance,
  addDraftSegment,
  clipMediaUrl,
  createExport,
  deleteDraftSegment,
  describeError,
  exportDownloadUrl,
  fetchDraftCompliance,
  fetchDraftExports,
  reorderDraftSegments,
  retryExport,
  updateDraftCategory,
  updateDraftSegment,
  updateDraftSubtitle,
  type Clip,
  type ComplianceHit,
  type ComplianceResult,
  type ContentCategory,
  type Draft,
  type DraftSegment,
  type DraftSubtitle,
  type ExportRecord,
} from '../api/client'
import { DistributionPanel } from './DistributionPanel'

type EditorTab = 'edit' | 'compliance' | 'export'

const EDITOR_TABS: { key: EditorTab; label: string }[] = [
  { key: 'edit', label: '选段与字幕' },
  { key: 'compliance', label: '合规审查' },
  { key: 'export', label: '导出与宣发' },
]

function segmentOffsets(draft: Draft): number[] {
  const offsets: number[] = []
  let acc = 0
  for (const seg of draft.segments) {
    offsets.push(acc)
    acc += seg.source_end_seconds - seg.source_start_seconds
  }
  return offsets
}

interface DraftEditorProps {
  draft: Draft
  clips: Clip[]
  onUpdated: (draft: Draft) => void
}

export function DraftEditor({ draft, clips, onUpdated }: DraftEditorProps) {
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [editorTab, setEditorTab] = useState<EditorTab>('edit')
  const [playing, setPlaying] = useState(false)
  const [segmentIndex, setSegmentIndex] = useState(0)
  const [draftTime, setDraftTime] = useState(0)
  const [compliance, setCompliance] = useState<ComplianceResult | null>(null)
  const [acknowledging, setAcknowledging] = useState(false)
  const [categorySaving, setCategorySaving] = useState(false)
  const videoRef = useRef<HTMLVideoElement | null>(null)

  const offsets = segmentOffsets(draft)
  const segmentIdsKey = draft.segments.map((seg) => seg.id).join(',')
  const currentSeg: DraftSegment | undefined = draft.segments[segmentIndex]

  useEffect(() => {
    setSegmentIndex(0)
    setDraftTime(0)
    setPlaying(false)
  }, [draft.id, segmentIdsKey])

  const reloadCompliance = useCallback(async () => {
    try {
      setCompliance(await fetchDraftCompliance(draft.id))
    } catch {
      setCompliance(null)
    }
  }, [draft.id])

  useEffect(() => {
    reloadCompliance()
  }, [reloadCompliance, draft.updated_at, draft.subtitles.map((s) => s.text).join('|')])

  const clipName = (clipId: string) =>
    clips.find((clip) => clip.id === clipId)?.original_filename ?? clipId.slice(0, 8)

  const currentSubtitle = draft.subtitles.find(
    (sub) => sub.start_seconds <= draftTime && draftTime < sub.end_seconds,
  )

  const handleLoaded = () => {
    const video = videoRef.current
    if (!video || !currentSeg) return
    video.currentTime = currentSeg.source_start_seconds
    if (playing) void video.play().catch(() => setPlaying(false))
  }

  const handleTimeUpdate = () => {
    const video = videoRef.current
    if (!video || !currentSeg) return
    if (video.currentTime >= currentSeg.source_end_seconds - 0.01) {
      if (segmentIndex + 1 < draft.segments.length) {
        setSegmentIndex(segmentIndex + 1)
      } else {
        video.pause()
        setPlaying(false)
        setDraftTime(draft.total_duration_seconds)
      }
      return
    }
    const elapsed = Math.max(0, video.currentTime - currentSeg.source_start_seconds)
    setDraftTime((offsets[segmentIndex] ?? 0) + elapsed)
  }

  const togglePlay = () => {
    const video = videoRef.current
    if (!video) return
    if (playing) {
      video.pause()
      setPlaying(false)
    } else {
      if (draftTime >= draft.total_duration_seconds - 0.05) {
        setSegmentIndex(0)
        setDraftTime(0)
      }
      void video.play().catch(() => setPlaying(false))
      setPlaying(true)
    }
  }

  const restart = () => {
    setSegmentIndex(0)
    setDraftTime(0)
    setPlaying(true)
    const video = videoRef.current
    if (video && segmentIndex === 0) {
      video.currentTime = draft.segments[0]?.source_start_seconds ?? 0
      void video.play().catch(() => setPlaying(false))
    }
  }

  const run = async (action: () => Promise<Draft>, message = '已自动保存') => {
    try {
      onUpdated(await action())
      setError(null)
      setNotice(message)
    } catch (err) {
      setError(describeError(err))
    }
  }

  const handleAcknowledge = async () => {
    setAcknowledging(true)
    try {
      setCompliance(await acknowledgeDraftCompliance(draft.id))
      setNotice('已确认命中项，确认状态已保存（再次修改草稿后需重新确认）')
    } catch (err) {
      setError(describeError(err))
    } finally {
      setAcknowledging(false)
    }
  }

  const handleCategoryChange = async (category: ContentCategory) => {
    setCategorySaving(true)
    try {
      onUpdated(await updateDraftCategory(draft.id, category))
      setNotice('草稿分类已保存（来源：手动），科普提示语已同步')
    } catch (err) {
      setError(describeError(err))
    } finally {
      setCategorySaving(false)
    }
  }

  const moveSegment = (index: number, delta: number) => {
    const target = index + delta
    if (target < 0 || target >= draft.segments.length) return
    const ids = draft.segments.map((seg) => seg.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    void run(() => reorderDraftSegments(draft.id, ids))
  }

  const hitsForSubtitle = (index: number) =>
    compliance?.hits.filter((hit) => hit.subtitle_index === index) ?? []

  const pendingHits = compliance != null && compliance.requires_ack && !compliance.acknowledged

  return (
    <div className="card draft-editor">
      {error && <div className="banner error">{error}</div>}
      {notice && <div className="banner success">{notice}</div>}

      <div className="draft-editor-head">
        <div className="draft-editor-title">
          <span className="draft-editor-name">{draft.title ?? '剪辑草稿'}</span>
          <span className="badge">
            目标 {draft.target_duration_seconds}s · 实际 {draft.total_duration_seconds.toFixed(1)}s
          </span>
        </div>
        <div className="draft-editor-controls">
          <label className="field-label" htmlFor="draft-category">
            草稿分类
          </label>
          <select
            id="draft-category"
            className="input select compact"
            value={draft.content_category ?? '知识科普'}
            disabled={categorySaving}
            onChange={(event) => handleCategoryChange(event.target.value as ContentCategory)}
          >
            {CONTENT_CATEGORIES.map((category) => (
              <option key={category} value={category}>
                {category}
              </option>
            ))}
          </select>
          <span className="badge">
            来源：
            {CATEGORY_SOURCE_LABELS[draft.category_source ?? ''] ?? draft.category_source ?? '—'}
          </span>
          {draft.includes_disclaimer && <span className="badge">含科普提示语</span>}
        </div>
      </div>

      {pendingHits && (
        <div className="banner error small banner-row">
          <span>
            合规审查命中 {compliance?.hits.length} 处违禁词 / 敏感词，需修改字幕或显式确认后才能导出。
          </span>
          <button
            type="button"
            className="button small"
            onClick={() => setEditorTab('compliance')}
          >
            去处理
          </button>
        </div>
      )}

      <div className="editor-layout">
        <div className="preview-column">
          <div className="preview-frame" onClick={togglePlay}>
            {currentSeg && (
              <video
                ref={videoRef}
                key={`${currentSeg.id}-${segmentIndex}`}
                src={clipMediaUrl(currentSeg.clip_id)}
                preload="auto"
                playsInline
                onLoadedMetadata={handleLoaded}
                onTimeUpdate={handleTimeUpdate}
                onEnded={() => {
                  if (segmentIndex + 1 < draft.segments.length) {
                    setSegmentIndex(segmentIndex + 1)
                  } else {
                    setPlaying(false)
                  }
                }}
              />
            )}
            {currentSubtitle && <div className="preview-subtitle">{currentSubtitle.text}</div>}
            {!playing && (
              <div className="preview-overlay">
                <span>▶ 点击播放</span>
              </div>
            )}
          </div>
          <div className="preview-controls">
            <button type="button" className="button small primary" onClick={togglePlay}>
              {playing ? '暂停' : '播放'}
            </button>
            <button type="button" className="button small" onClick={restart}>
              重播
            </button>
          </div>
          <div className="muted small-text preview-time">
            {Math.min(draftTime, draft.total_duration_seconds).toFixed(1)}s /{' '}
            {draft.total_duration_seconds.toFixed(1)}s
            {currentSeg ? ` · 第 ${segmentIndex + 1}/${draft.segments.length} 段` : ''}
          </div>
        </div>

        <div className="editor-column">
          <div className="sub-tabs">
            {EDITOR_TABS.map((tab) => (
              <button
                key={tab.key}
                type="button"
                className={editorTab === tab.key ? 'sub-tab active' : 'sub-tab'}
                onClick={() => setEditorTab(tab.key)}
              >
                {tab.label}
                {tab.key === 'compliance' && compliance && compliance.hits.length > 0 && (
                  <span className={compliance.acknowledged ? 'sub-tab-dot ok' : 'sub-tab-dot bad'}>
                    {compliance.hits.length}
                  </span>
                )}
              </button>
            ))}
          </div>

          {editorTab === 'edit' && (
            <>
              <div className="analysis-section">
                <div className="analysis-title">选段（{draft.segments.length} 段）</div>
                {draft.segments.map((segment, index) => (
                  <SegmentRow
                    key={segment.id}
                    segment={segment}
                    clipName={clipName(segment.clip_id)}
                    canMoveUp={index > 0}
                    canMoveDown={index < draft.segments.length - 1}
                    onMoveUp={() => moveSegment(index, -1)}
                    onMoveDown={() => moveSegment(index, 1)}
                    onSave={(start, end) =>
                      run(() =>
                        updateDraftSegment(draft.id, segment.id, {
                          source_start_seconds: start,
                          source_end_seconds: end,
                        }),
                      )
                    }
                    onDelete={() => run(() => deleteDraftSegment(draft.id, segment.id))}
                  />
                ))}
                <AddSegmentForm
                  clips={clips.filter((clip) => clip.status === 'ready')}
                  onAdd={(clipId, start, end) =>
                    run(() =>
                      addDraftSegment(draft.id, {
                        clip_id: clipId,
                        source_start_seconds: start,
                        source_end_seconds: end,
                      }),
                    )
                  }
                />
              </div>

              <div className="analysis-section">
                <div className="analysis-title">
                  字幕（{draft.subtitles.length} 行，编辑后失焦自动保存）
                </div>
                {draft.subtitles.map((subtitle, index) => (
                  <SubtitleRow
                    key={subtitle.id}
                    rowIndex={index}
                    subtitle={subtitle}
                    hits={hitsForSubtitle(index)}
                    onSave={(text) => run(() => updateDraftSubtitle(draft.id, subtitle.id, text))}
                  />
                ))}
              </div>
            </>
          )}

          {editorTab === 'compliance' && (
            <CompliancePanel
              compliance={compliance}
              acknowledging={acknowledging}
              onAcknowledge={handleAcknowledge}
              onLocate={(subtitleIndex) => {
                setEditorTab('edit')
                window.setTimeout(() => {
                  document
                    .getElementById(`subtitle-row-${subtitleIndex}`)
                    ?.scrollIntoView({ behavior: 'smooth', block: 'center' })
                }, 50)
              }}
            />
          )}

          {editorTab === 'export' && (
            <ExportPanel
              draftId={draft.id}
              canExport={compliance ? compliance.can_export : true}
              refreshToken={`${draft.updated_at}|${compliance?.acknowledged ?? false}|${compliance?.hits.length ?? 0}`}
            />
          )}
        </div>
      </div>
    </div>
  )
}

function CompliancePanel({
  compliance,
  acknowledging,
  onAcknowledge,
  onLocate,
}: {
  compliance: ComplianceResult | null
  acknowledging: boolean
  onAcknowledge: () => void
  onLocate: (subtitleIndex: number) => void
}) {
  if (!compliance) {
    return <div className="muted small-text">正在检查字幕文本…</div>
  }
  return (
    <div className="compliance-panel">
      <div className={compliance.can_export ? 'compliance-box ok' : 'compliance-box warning'}>
        <div className="compliance-summary">
          {compliance.hits.length === 0 ? (
            <span>合规审查通过：未命中违禁词 / 敏感词，可导出成片。</span>
          ) : (
            <span>
              合规审查命中 {compliance.hits.length} 处
              {compliance.acknowledged
                ? '（已显式确认，可导出）'
                : '（需修改字幕或显式确认后才能导出）'}
            </span>
          )}
          {compliance.requires_ack && !compliance.acknowledged && (
            <button
              type="button"
              className="button small"
              onClick={onAcknowledge}
              disabled={acknowledging}
            >
              {acknowledging ? '确认中…' : '我已确认，继续导出'}
            </button>
          )}
        </div>
        {compliance.hits.length > 0 && (
          <ul className="hit-list">
            {compliance.hits.map((hit, index) => (
              <li key={`${hit.term}-${hit.subtitle_index}-${index}`}>
                <button
                  type="button"
                  className={`hit-link ${hit.risk_level}`}
                  onClick={() => onLocate(hit.subtitle_index)}
                >
                  <span className="hit-term">{hit.matched_text}</span>
                  <span className="hit-meta">
                    {hit.risk_label} · 词库词「{hit.term}」 · 第 {hit.subtitle_index + 1} 行（
                    {hit.start_seconds.toFixed(1)}s–{hit.end_seconds.toFixed(1)}s）· 点击定位
                  </span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </div>
      <div className="disclaimer-card">
        <div className="analysis-title">科普提示语</div>
        {compliance.includes_disclaimer && compliance.disclaimer_text ? (
          <>
            <div className="muted small-text">
              当前成片为「知识科普」分类，将在片尾最后 3 秒叠加固定提示语（不延长总时长）：
            </div>
            <div className="disclaimer-text">{compliance.disclaimer_text}</div>
          </>
        ) : (
          <div className="muted small-text">当前分类不是「知识科普」，成片不叠加科普提示语。</div>
        )}
      </div>
    </div>
  )
}

function ExportPanel({
  draftId,
  canExport,
  refreshToken,
}: {
  draftId: string
  canExport: boolean
  refreshToken: string
}) {
  const [exports, setExports] = useState<ExportRecord[]>([])
  const [creating, setCreating] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setExports(await fetchDraftExports(draftId))
    } catch (err) {
      setError(describeError(err))
    }
  }, [draftId])

  useEffect(() => {
    load()
  }, [load, refreshToken])

  const latest = exports[0] ?? null
  const active = latest && (latest.status === 'pending' || latest.status === 'running')

  useEffect(() => {
    if (!active) return
    const timer = window.setInterval(() => {
      load()
    }, 1500)
    return () => window.clearInterval(timer)
  }, [active, load])

  const handleExport = async () => {
    setCreating(true)
    setError(null)
    try {
      const created = await createExport(draftId)
      setExports((prev) => [created, ...prev])
    } catch (err) {
      setError(describeError(err))
    } finally {
      setCreating(false)
    }
  }

  const handleRetry = async () => {
    if (!latest) return
    try {
      const retried = await retryExport(latest.id)
      setExports((prev) => prev.map((item) => (item.id === retried.id ? retried : item)))
      setError(null)
    } catch (err) {
      setError(describeError(err))
    }
  }

  return (
    <div className="export-panel">
      <div className="analysis-title">成片导出</div>
      <div className="muted small-text">
        1080×1920（9:16）· 30fps · H.264 + AAC · 烧录底部字幕；知识科普成片片尾 3 秒叠加提示语
      </div>
      {error && <div className="banner error small">{error}</div>}
      <div className="row-actions">
        <button
          type="button"
          className="button primary"
          onClick={handleExport}
          disabled={creating || Boolean(active) || !canExport}
          title={!canExport ? '存在未确认的违禁词命中，修改字幕或显式确认后可导出' : undefined}
        >
          {active ? '导出中…' : creating ? '提交中…' : '导出成片'}
        </button>
        {!canExport && (
          <span className="field-hint danger-text">
            存在未确认的违禁词命中，请先到「合规审查」处理或显式确认
          </span>
        )}
      </div>

      {latest && (
        <div className="export-status-card">
          <div className="export-status">
            <span
              className={
                latest.status === 'succeeded'
                  ? 'status-badge status-ready'
                  : latest.status === 'failed'
                    ? 'status-badge status-failed'
                    : 'status-badge status-processing'
              }
            >
              {EXPORT_STATUS_LABELS[latest.status] ?? latest.status}
              {latest.status === 'running' ? `（${latest.progress}%）` : ''}
            </span>
            {latest.status === 'running' && (
              <div className="progress-bar">
                <div className="progress-fill" style={{ width: `${latest.progress}%` }} />
              </div>
            )}
            {latest.status === 'failed' && (
              <>
                <span className="field-hint danger-text">
                  {latest.error_message ?? '导出失败'}
                </span>
                <button type="button" className="button small" onClick={handleRetry}>
                  重试导出
                </button>
              </>
            )}
            {latest.status === 'succeeded' && (
              <a className="button small primary" href={exportDownloadUrl(latest.id)}>
                下载成片
              </a>
            )}
          </div>
          {latest.status === 'succeeded' && <DistributionPanel exportId={latest.id} />}
        </div>
      )}

      {exports.length > 1 && (
        <div className="export-history">
          <div className="analysis-title">历史导出</div>
          {exports.slice(1).map((item) => (
            <div className="export-history-row" key={item.id}>
              <span className="muted small-text">
                {new Date(item.created_at).toLocaleString('zh-CN')} ·{' '}
                {EXPORT_STATUS_LABELS[item.status] ?? item.status}
                {item.error_message ? ` · ${item.error_message}` : ''}
              </span>
              {item.status === 'succeeded' && (
                <a className="button small" href={exportDownloadUrl(item.id)}>
                  下载
                </a>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}

function SegmentRow({
  segment,
  clipName,
  canMoveUp,
  canMoveDown,
  onSave,
  onDelete,
  onMoveUp,
  onMoveDown,
}: {
  segment: DraftSegment
  clipName: string
  canMoveUp: boolean
  canMoveDown: boolean
  onSave: (start: number, end: number) => void
  onDelete: () => void
  onMoveUp: () => void
  onMoveDown: () => void
}) {
  const [start, setStart] = useState(segment.source_start_seconds)
  const [end, setEnd] = useState(segment.source_end_seconds)

  useEffect(() => {
    setStart(segment.source_start_seconds)
    setEnd(segment.source_end_seconds)
  }, [segment.source_start_seconds, segment.source_end_seconds])

  const changed = start !== segment.source_start_seconds || end !== segment.source_end_seconds

  return (
    <div className="segment-row">
      <span className="score-pill">#{segment.order_index + 1}</span>
      <span className="segment-name" title={clipName}>
        {clipName}
      </span>
      <label className="segment-time">
        起
        <input
          type="number"
          step="0.1"
          min={0}
          className="input tiny"
          value={start}
          onChange={(event) => setStart(Number(event.target.value))}
        />
      </label>
      <label className="segment-time">
        止
        <input
          type="number"
          step="0.1"
          min={0}
          className="input tiny"
          value={end}
          onChange={(event) => setEnd(Number(event.target.value))}
        />
      </label>
      <div className="row-actions">
        <button type="button" className="button small" disabled={!canMoveUp} onClick={onMoveUp}>
          ↑
        </button>
        <button type="button" className="button small" disabled={!canMoveDown} onClick={onMoveDown}>
          ↓
        </button>
        <button
          type="button"
          className="button small primary"
          disabled={!changed}
          onClick={() => onSave(start, end)}
        >
          保存
        </button>
        <button type="button" className="button small danger" onClick={onDelete}>
          删除
        </button>
      </div>
    </div>
  )
}

function AddSegmentForm({
  clips,
  onAdd,
}: {
  clips: Clip[]
  onAdd: (clipId: string, start: number, end: number) => void
}) {
  const [clipId, setClipId] = useState('')
  const [start, setStart] = useState(0)
  const [end, setEnd] = useState(3)

  useEffect(() => {
    if (!clipId && clips.length > 0) setClipId(clips[0].id)
  }, [clipId, clips])

  return (
    <div className="segment-row add-segment-row">
      <select
        className="input select compact"
        value={clipId}
        onChange={(event) => setClipId(event.target.value)}
      >
        {clips.map((clip) => (
          <option key={clip.id} value={clip.id}>
            {clip.original_filename}
          </option>
        ))}
      </select>
      <label className="segment-time">
        起
        <input
          type="number"
          step="0.1"
          min={0}
          className="input tiny"
          value={start}
          onChange={(event) => setStart(Number(event.target.value))}
        />
      </label>
      <label className="segment-time">
        止
        <input
          type="number"
          step="0.1"
          min={0}
          className="input tiny"
          value={end}
          onChange={(event) => setEnd(Number(event.target.value))}
        />
      </label>
      <button
        type="button"
        className="button small"
        disabled={!clipId}
        onClick={() => onAdd(clipId, start, end)}
      >
        ＋ 添加选段
      </button>
    </div>
  )
}

function SubtitleRow({
  rowIndex,
  subtitle,
  hits,
  onSave,
}: {
  rowIndex: number
  subtitle: DraftSubtitle
  hits: ComplianceHit[]
  onSave: (text: string) => void
}) {
  const [text, setText] = useState(subtitle.text)

  useEffect(() => {
    setText(subtitle.text)
  }, [subtitle.text])

  const changed = text.trim() !== '' && text.trim() !== subtitle.text

  return (
    <div
      id={`subtitle-row-${rowIndex}`}
      className={hits.length > 0 ? 'subtitle-block has-hit' : 'subtitle-block'}
    >
      <div className="subtitle-row">
        <span className="time-tag">
          {subtitle.start_seconds.toFixed(1)}s–{subtitle.end_seconds.toFixed(1)}s
        </span>
        <input
          className={hits.length > 0 ? 'input hit-input' : 'input'}
          value={text}
          onChange={(event) => setText(event.target.value)}
          onBlur={() => {
            if (changed) onSave(text)
          }}
          onKeyDown={(event) => {
            if (event.key === 'Enter' && changed) onSave(text)
          }}
        />
        <button
          type="button"
          className="button small"
          disabled={!changed}
          onClick={() => onSave(text)}
        >
          保存
        </button>
      </div>
      {hits.length > 0 && (
        <div className="hit-tags">
          {hits.map((hit, index) => (
            <span
              key={`${hit.term}-${index}`}
              className={hit.risk_level === 'forbidden' ? 'hit-tag forbidden' : 'hit-tag warning'}
            >
              {hit.risk_label}：{hit.matched_text}（{hit.term}）
            </span>
          ))}
        </div>
      )}
    </div>
  )
}
