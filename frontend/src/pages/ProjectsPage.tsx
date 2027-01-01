import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  createProject,
  deleteProject,
  describeError,
  fetchProjects,
  renameProject,
  type Project,
} from '../api/client'

export function ProjectsPage() {
  const [projects, setProjects] = useState<Project[]>([])
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)
  const [newName, setNewName] = useState('')
  const [creating, setCreating] = useState(false)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [editingName, setEditingName] = useState('')

  const reload = useCallback(() => {
    setLoading(true)
    fetchProjects()
      .then((data) => {
        setProjects(data)
        setError(null)
      })
      .catch((err: unknown) => setError(describeError(err)))
      .finally(() => setLoading(false))
  }, [])

  useEffect(() => {
    reload()
  }, [reload])

  const handleCreate = async () => {
    const name = newName.trim()
    if (!name) return
    setCreating(true)
    try {
      await createProject(name)
      setNewName('')
      setError(null)
      reload()
    } catch (err) {
      setError(describeError(err))
    } finally {
      setCreating(false)
    }
  }

  const handleRename = async (projectId: string) => {
    const name = editingName.trim()
    if (!name) return
    try {
      await renameProject(projectId, name)
      setEditingId(null)
      setEditingName('')
      setError(null)
      reload()
    } catch (err) {
      setError(describeError(err))
    }
  }

  const handleDelete = async (project: Project) => {
    if (!window.confirm(`确定删除项目「${project.name}」？其素材、草稿和导出文件会一并删除。`)) {
      return
    }
    try {
      await deleteProject(project.id)
      setError(null)
      reload()
    } catch (err) {
      setError(describeError(err))
    }
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <h2>项目</h2>
          <p className="muted">一个项目包含一组原始素材、剪辑草稿与成片。</p>
        </div>
      </header>

      <div className="toolbar">
        <input
          className="input"
          placeholder="新项目名称，例如：秋季艾灸体验"
          value={newName}
          maxLength={100}
          onChange={(event) => setNewName(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === 'Enter') handleCreate()
          }}
        />
        <button
          type="button"
          className="button primary"
          disabled={creating || !newName.trim()}
          onClick={handleCreate}
        >
          {creating ? '创建中…' : '新建项目'}
        </button>
      </div>

      {error && <div className="error-banner">{error}</div>}

      {loading ? (
        <div className="empty-state">
          <div className="empty-desc">加载中…</div>
        </div>
      ) : projects.length === 0 ? (
        <div className="empty-state">
          <div className="empty-title">暂无项目</div>
          <div className="empty-desc">先新建一个项目，再上传门店实拍的原始素材。</div>
        </div>
      ) : (
        <div className="project-list">
          {projects.map((project) => (
            <div className="project-row" key={project.id}>
              {editingId === project.id ? (
                <div className="project-row-main">
                  <input
                    className="input"
                    value={editingName}
                    maxLength={100}
                    autoFocus
                    onChange={(event) => setEditingName(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === 'Enter') handleRename(project.id)
                      if (event.key === 'Escape') setEditingId(null)
                    }}
                  />
                </div>
              ) : (
                <div className="project-row-main">
                  <Link className="project-name" to={`/projects/${project.id}`}>
                    {project.name}
                  </Link>
                  <div className="project-meta">
                    创建于 {new Date(project.created_at).toLocaleString('zh-CN')}
                  </div>
                </div>
              )}
              <div className="row-actions">
                {editingId === project.id ? (
                  <>
                    <button
                      type="button"
                      className="button small primary"
                      onClick={() => handleRename(project.id)}
                      disabled={!editingName.trim()}
                    >
                      保存
                    </button>
                    <button
                      type="button"
                      className="button small"
                      onClick={() => setEditingId(null)}
                    >
                      取消
                    </button>
                  </>
                ) : (
                  <>
                    <Link className="button small" to={`/projects/${project.id}`}>
                      打开
                    </Link>
                    <button
                      type="button"
                      className="button small"
                      onClick={() => {
                        setEditingId(project.id)
                        setEditingName(project.name)
                      }}
                    >
                      重命名
                    </button>
                    <button
                      type="button"
                      className="button small danger"
                      onClick={() => handleDelete(project)}
                    >
                      删除
                    </button>
                  </>
                )}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  )
}
