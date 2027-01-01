import { useCallback, useEffect, useState } from 'react'

import {
  CONTENT_CATEGORIES,
  adoptTopic,
  describeError,
  fetchProjectTopics,
  generateTopics,
  unadoptTopic,
  updateTopic,
  type Topic,
} from '../api/client'

interface TopicEditState {
  title: string
  angle: string
  hook: string
  suggested_category: string
  material_hint: string
  reason: string
}

function toEditState(topic: Topic): TopicEditState {
  return {
    title: topic.title,
    angle: topic.angle ?? '',
    hook: topic.hook ?? '',
    suggested_category: topic.suggested_category ?? '',
    material_hint: topic.material_hint ?? '',
    reason: topic.reason ?? '',
  }
}

export function TopicsPanel({
  projectId,
  onChanged,
}: {
  projectId: string
  onChanged: () => void
}) {
  const [topics, setTopics] = useState<Topic[]>([])
  const [storeOrProduct, setStoreOrProduct] = useState('')
  const [targetAudience, setTargetAudience] = useState('')
  const [focus, setFocus] = useState('')
  const [extraNotes, setExtraNotes] = useState('')
  const [count, setCount] = useState(5)
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editState, setEditState] = useState<TopicEditState | null>(null)
  const [saving, setSaving] = useState(false)

  const reload = useCallback(async () => {
    try {
      setTopics(await fetchProjectTopics(projectId))
    } catch (err) {
      setError(describeError(err))
    }
  }, [projectId])

  useEffect(() => {
    reload()
  }, [reload])

  const handleGenerate = async () => {
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const result = await generateTopics(projectId, {
        store_or_product: storeOrProduct || null,
        target_audience: targetAudience || null,
        focus: focus || null,
        extra_notes: extraNotes || null,
        count,
      })
      setNotice(`点子王已生成 ${result.topics.length} 条选题。`)
      await reload()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setGenerating(false)
    }
  }

  const handleAdopt = async (topic: Topic) => {
    setError(null)
    try {
      if (topic.adopted_at) {
        await unadoptTopic(topic.id)
        setNotice('已取消采用该选题。')
      } else {
        await adoptTopic(topic.id)
        setNotice('已采用该选题（同一时间只采用一条；采用不会自动触发生成草稿）。')
      }
      await reload()
      onChanged()
    } catch (err) {
      setError(describeError(err))
    }
  }

  const startEdit = (topic: Topic) => {
    setEditingId(topic.id)
    setEditState(toEditState(topic))
    setNotice(null)
  }

  const handleSave = async (topicId: string) => {
    if (!editState) return
    if (!editState.title.trim()) {
      setError('选题标题不能为空')
      return
    }
    setSaving(true)
    try {
      await updateTopic(topicId, {
        title: editState.title,
        angle: editState.angle,
        hook: editState.hook,
        suggested_category: editState.suggested_category || null,
        material_hint: editState.material_hint,
        reason: editState.reason,
      })
      setEditingId(null)
      setEditState(null)
      setError(null)
      setNotice('选题已保存。')
      await reload()
      onChanged()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <div className="section-head">
        <h3>让点子王生成选题</h3>
        <span className="muted small-text">同步生成 · 不联网 · 不接知识库</span>
      </div>
      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}

      <div className="card topics-form">
        <div className="topics-form-grid">
          <div className="form-field">
            <label className="field-label" htmlFor="topic-store">
              门店 / 产品（可选）
            </label>
            <input
              id="topic-store"
              className="input"
              value={storeOrProduct}
              maxLength={200}
              placeholder="例如：社区中医艾灸馆"
              onChange={(event) => setStoreOrProduct(event.target.value)}
            />
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="topic-audience">
              目标人群（可选）
            </label>
            <input
              id="topic-audience"
              className="input"
              value={targetAudience}
              maxLength={200}
              placeholder="例如：手脚冰凉的上班族"
              onChange={(event) => setTargetAudience(event.target.value)}
            />
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="topic-focus">
              想推的方向（可选）
            </label>
            <input
              id="topic-focus"
              className="input"
              value={focus}
              maxLength={200}
              placeholder="例如：秋季艾灸体验"
              onChange={(event) => setFocus(event.target.value)}
            />
          </div>
          <div className="form-field">
            <label className="field-label" htmlFor="topic-notes">
              补充说明（可选）
            </label>
            <input
              id="topic-notes"
              className="input"
              value={extraNotes}
              maxLength={1000}
              placeholder="例如：突出环境干净和体验感"
              onChange={(event) => setExtraNotes(event.target.value)}
            />
          </div>
          <div className="form-field narrow">
            <label className="field-label" htmlFor="topic-count">
              生成数量
            </label>
            <input
              id="topic-count"
              type="number"
              min={1}
              max={10}
              className="input"
              value={count}
              onChange={(event) =>
                setCount(Math.max(1, Math.min(10, Number(event.target.value) || 1)))
              }
            />
          </div>
        </div>
        <div className="row-actions">
          <button
            type="button"
            className="button primary"
            onClick={handleGenerate}
            disabled={generating}
          >
            {generating ? '点子王思考中…' : '生成选题'}
          </button>
          <span className="muted small-text">
            不联网、不接知识库；项目已有素材分析结果时会自动参考
          </span>
        </div>
      </div>

      {topics.length === 0 ? (
        <div className="empty-state">
          <div className="empty-title">还没有选题</div>
          <div className="empty-desc">
            填写门店 / 人群 / 方向（均可选）后让点子王生成一批选题；项目还没上传素材也可以生成。
          </div>
        </div>
      ) : (
        <div className="topic-list">
          {topics.map((topic) => (
            <div
              className={topic.adopted_at ? 'card topic-card adopted' : 'card topic-card'}
              key={topic.id}
            >
              {editingId === topic.id && editState ? (
                <div className="topic-edit">
                  <div className="form-field">
                    <label className="field-label">标题</label>
                    <input
                      className="input"
                      value={editState.title}
                      onChange={(event) =>
                        setEditState({ ...editState, title: event.target.value })
                      }
                    />
                  </div>
                  <div className="form-field">
                    <label className="field-label">切入角度</label>
                    <input
                      className="input"
                      value={editState.angle}
                      onChange={(event) =>
                        setEditState({ ...editState, angle: event.target.value })
                      }
                    />
                  </div>
                  <div className="form-field">
                    <label className="field-label">开头钩子</label>
                    <input
                      className="input"
                      value={editState.hook}
                      onChange={(event) =>
                        setEditState({ ...editState, hook: event.target.value })
                      }
                    />
                  </div>
                  <div className="form-field">
                    <label className="field-label">建议内容分类</label>
                    <select
                      className="input select compact"
                      value={editState.suggested_category}
                      onChange={(event) =>
                        setEditState({ ...editState, suggested_category: event.target.value })
                      }
                    >
                      <option value="">（不指定）</option>
                      {CONTENT_CATEGORIES.map((category) => (
                        <option key={category} value={category}>
                          {category}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div className="form-field">
                    <label className="field-label">素材建议</label>
                    <input
                      className="input"
                      value={editState.material_hint}
                      onChange={(event) =>
                        setEditState({ ...editState, material_hint: event.target.value })
                      }
                    />
                  </div>
                  <div className="form-field">
                    <label className="field-label">理由</label>
                    <input
                      className="input"
                      value={editState.reason}
                      onChange={(event) =>
                        setEditState({ ...editState, reason: event.target.value })
                      }
                    />
                  </div>
                  <div className="row-actions">
                    <button
                      type="button"
                      className="button primary small"
                      onClick={() => handleSave(topic.id)}
                      disabled={saving}
                    >
                      {saving ? '保存中…' : '保存'}
                    </button>
                    <button
                      type="button"
                      className="button small"
                      onClick={() => {
                        setEditingId(null)
                        setEditState(null)
                      }}
                    >
                      取消
                    </button>
                  </div>
                </div>
              ) : (
                <>
                  <div className="topic-header">
                    <div className="topic-title">
                      {topic.title}
                      {topic.adopted_at && <span className="badge adopted-badge">已采用</span>}
                      {topic.suggested_category && (
                        <span className="badge">{topic.suggested_category}</span>
                      )}
                    </div>
                    <div className="row-actions">
                      <button
                        type="button"
                        className="button small"
                        onClick={() => startEdit(topic)}
                      >
                        编辑
                      </button>
                      <button
                        type="button"
                        className={
                          topic.adopted_at ? 'button small' : 'button small primary'
                        }
                        onClick={() => handleAdopt(topic)}
                      >
                        {topic.adopted_at ? '取消采用' : '采用'}
                      </button>
                    </div>
                  </div>
                  <div className="topic-meta">
                    {topic.hook && <span>钩子：{topic.hook}</span>}
                    {topic.angle && <span>角度：{topic.angle}</span>}
                    {topic.material_hint && <span>素材建议：{topic.material_hint}</span>}
                    {topic.reason && <span>理由：{topic.reason}</span>}
                  </div>
                </>
              )}
            </div>
          ))}
        </div>
      )}
    </>
  )
}
