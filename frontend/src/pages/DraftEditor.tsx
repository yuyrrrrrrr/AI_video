import { useCallback, useEffect, useRef, useState } from 'react'

import {
  CATEGORY_SOURCE_LABELS,
  addDraftSegment,
  clipMediaUrl,
  deleteDraftSegment,
  describeError,
  fetchProjectScripts,
  reorderDraftSegments,
  updateDraftSegment,
  updateDraftSubtitle,
  updateScript,
  type Clip,
  type Draft,
  type DraftSegment,
  type DraftSubtitle,
  type ScriptRecord,
} from '../api/client'

function segmentDurations(draft: Draft): number[] {
  return draft.segments.map((seg) => seg.source_end_seconds - seg.source_start_seconds)
}

function segmentOffsets(draft: Draft): number[] {
  const offsets: number[] = []
  let acc = 0
  for (const duration of segmentDurations(draft)) {
    offsets.push(acc)
    acc += duration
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
  const [playing, setPlaying] = useState(false)
  const [segmentIndex, setSegmentIndex] = useState(0)
  const [draftTime, setDraftTime] = useState(0)
  const videoRef = useRef<HTMLVideoElement | null>(null)

  const offsets = segmentOffsets(draft)
  const segmentIdsKey = draft.segments.map((seg) => seg.id).join(',')
  const currentSeg: DraftSegment | undefined = draft.segments[segmentIndex]

  useEffect(() => {
    setSegmentIndex(0)
    setDraftTime(0)
    setPlaying(false)
  }, [draft.id, segmentIdsKey])

  const clipName = (clipId: string) =>
    clips.find((clip) => clip.id === clipId)?.original_filename ?? clipId.slice(0, 8)

  const currentSubtitle = draft.subtitles.find(
    (sub) => sub.start_seconds <= draftTime && draftTime < sub.end_seconds,
  )

  const handleLoaded = () => {
    const video = videoRef.current
    if (!video || !currentSeg) return
    video.currentTime = currentSeg.source_start_seconds
    if (playing) {
      void video.play().catch(() => setPlaying(false))
    }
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

  const apply = useCallback(
    (updated: Draft, message = '已自动保存') => {
      onUpdated(updated)
      setError(null)
      setNotice(message)
    },
    [onUpdated],
  )

  const run = async (action: () => Promise<Draft>) => {
    try {
      apply(await action())
    } catch (err) {
      setError(describeError(err))
    }
  }

  const moveSegment = (index: number, delta: number) => {
    const target = index + delta
    if (target < 0 || target >= draft.segments.length) return
    const ids = draft.segments.map((seg) => seg.id)
    ;[ids[index], ids[target]] = [ids[target], ids[index]]
    void run(() => reorderDraftSegments(draft.id, ids))
  }

  return (
    <div className="card draft-detail">
      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}

      <div className="clip-meta">
        <span className="badge">
          目标 {draft.target_duration_seconds} 秒 · 实际 {draft.total_duration_seconds.toFixed(1)} 秒
        </span>
        <span className="badge">
          分类：{draft.content_category ?? '未分类'}（
          {CATEGORY_SOURCE_LABELS[draft.category_source ?? ''] ?? draft.category_source ?? '—'}）
        </span>
        {draft.includes_disclaimer && <span className="badge">含科普提示语</span>}
      </div>

      <div className="editor-layout">
        {/* 9:16 预览播放器：使用对应素材版本（就绪工作副本），叠加当前字幕 */}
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
            <span className="muted small-text">
              {Math.min(draftTime, draft.total_duration_seconds).toFixed(1)}s /{' '}
              {draft.total_duration_seconds.toFixed(1)}s
              {currentSeg ? ` · 第 ${segmentIndex + 1}/${draft.segments.length} 段` : ''}
            </span>
          </div>
        </div>

        <div className="editor-column">
          <div className="analysis-section">
            <div className="analysis-title">选段（{draft.segments.length} 段）</div>
            {draft.segments.map((segment, index) => (
              <SegmentRow
                key={segment.id}
                draftId={draft.id}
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
            <div className="analysis-title">字幕（{draft.subtitles.length} 行，可编辑）</div>
            {draft.subtitles.map((subtitle) => (
              <SubtitleRow
                key={subtitle.id}
                subtitle={subtitle}
                onSave={(text) => run(() => updateDraftSubtitle(draft.id, subtitle.id, text))}
              />
            ))}
          </div>
        </div>
      </div>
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
  draftId: string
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

  const changed =
    start !== segment.source_start_seconds || end !== segment.source_end_seconds

  return (
    <div className="segment-row">
      <span className="score-pill">#{segment.order_index + 1}</span>
      <span className="segment-name">{clipName}</span>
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
          保存起止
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
        添加到末尾
      </button>
    </div>
  )
}

function SubtitleRow({
  subtitle,
  onSave,
}: {
  subtitle: DraftSubtitle
  onSave: (text: string) => void
}) {
  const [text, setText] = useState(subtitle.text)

  useEffect(() => {
    setText(subtitle.text)
  }, [subtitle.text])

  const changed = text.trim() !== '' && text.trim() !== subtitle.text

  return (
    <div className="subtitle-row">
      <span className="time-tag">
        {subtitle.start_seconds.toFixed(1)}s–{subtitle.end_seconds.toFixed(1)}s
      </span>
      <input
        className="input"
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
  )
}

export function ScriptsPanel({ projectId }: { projectId: string }) {
  const [scripts, setScripts] = useState<ScriptRecord[]>([])
  const [selectedId, setSelectedId] = useState('')
  const [content, setContent] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const load = useCallback(async () => {
    try {
      const list = await fetchProjectScripts(projectId)
      setScripts(list)
      setSelectedId((prev) =>
        prev && list.some((item) => item.id === prev) ? prev : (list[0]?.id ?? ''),
      )
    } catch (err) {
      setError(describeError(err))
    }
  }, [projectId])

  useEffect(() => {
    load()
  }, [load])

  const selected = scripts.find((item) => item.id === selectedId) ?? null
  useEffect(() => {
    setContent(selected?.content ?? '')
    setNotice(null)
  }, [selected?.id, selected?.updated_at])

  const handleSave = async () => {
    if (!selected) return
    setSaving(true)
    try {
      await updateScript(selected.id, content)
      setError(null)
      setNotice('脚本已保存')
      await load()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <h3 className="section-title">口播脚本</h3>
      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}
      {scripts.length === 0 ? (
        <div className="empty-state">
          <div className="empty-title">暂无口播脚本</div>
          <div className="empty-desc">
            有选题时由编导 agent 生成；也可以通过选题面板单独生成脚本（ticket 13）。
          </div>
        </div>
      ) : (
        <div className="card draft-detail">
          {scripts.length > 1 && (
            <select
              className="input select compact"
              value={selectedId}
              onChange={(event) => setSelectedId(event.target.value)}
            >
              {scripts.map((item, index) => (
                <option key={item.id} value={item.id}>
                  脚本 {index + 1}
                </option>
              ))}
            </select>
          )}
          <textarea
            className="script-textarea"
            rows={8}
            value={content}
            onChange={(event) => setContent(event.target.value)}
          />
          <div className="row-actions">
            <button
              type="button"
              className="button primary"
              onClick={handleSave}
              disabled={saving || !selected || content.trim() === selected.content}
            >
              {saving ? '保存中…' : '保存脚本'}
            </button>
            <span className="muted small-text">编辑后的脚本在生成草稿时优先被编排采用</span>
          </div>
        </div>
      )}
    </>
  )
}
