import { useCallback, useEffect, useState } from 'react'

import {
  describeError,
  fetchProjectScripts,
  updateScript,
  type ScriptRecord,
} from '../../api/client'

export function ScriptsTab({ projectId }: { projectId: string }) {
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
      {error && <div className="banner error">{error}</div>}
      {notice && <div className="banner success">{notice}</div>}

      {scripts.length === 0 ? (
        <div className="card empty-state">
          <div className="empty-icon">✎</div>
          <div className="empty-title">暂无口播脚本</div>
          <div className="empty-desc">
            在「选题策划」中采用选题后生成草稿，编导会自动生成口播脚本；也可以直接带选题生成脚本后在这里查看和编辑。
          </div>
        </div>
      ) : (
        <div className="card script-card">
          <div className="section-head">
            <h3>口播脚本</h3>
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
          </div>
          <p className="muted small-text">
            有选题时由编导 agent 生成；在这里编辑后的脚本会在下一次生成草稿时被编排优先采用。
          </p>
          <textarea
            className="script-textarea"
            rows={12}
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
            {selected && (
              <span className="field-hint">
                最近更新：{new Date(selected.updated_at).toLocaleString('zh-CN')}
              </span>
            )}
          </div>
        </div>
      )}
    </>
  )
}
