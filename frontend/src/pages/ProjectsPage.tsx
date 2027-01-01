import { useCallback, useEffect, useMemo, useState } from 'react'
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
  const [keyword, setKeyword] = useState('')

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

  const filtered = useMemo(() => {
    const q = keyword.trim().toLowerCase()
    if (!q) return projects
    return projects.filter((project) => project.name.toLowerCase().includes(q))
  }, [projects, keyword])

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
    if (!window.confirm(`删除项目「${project.name}」？其素材、草稿、成片与宣发记录会一并删除。`)) {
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
          <p className="muted">一个项目是一次成片制作的工作单元，包含素材、草稿、成片与宣发记录。</p>
        </div>
      </header>

      <div className="card create-bar">
        <input
          className="input"
          placeholder="输入新项目名称，例如：秋季艾灸体验"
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

      {error && <div className="banner error">{error}</div>}

      <div className="list-toolbar">
        <div className="list-toolbar-title">
          全部项目 <span className="count-pill">{projects.length}</span>
        </div>
        {projects.length > 0 && (
          <input
            className="input search-input"
            placeholder="筛选项目名称…"
            value={keyword}
            onChange={(event) => setKeyword(event.target.value)}
          />
        )}
      </div>

      {loading ? (
        <div className="card empty-state">
          <div className="empty-desc">加载中…</div>
        </div>
      ) : projects.length === 0 ? (
        <div className="card empty-state">
          <div className="empty-icon">▤</div>
          <div className="empty-title">还没有项目</div>
          <div className="empty-desc">
            在上方输入项目名称并点击「新建项目」，然后上传门店实拍的原始素材开始制作。
          </div>
        </div>
      ) : filtered.length === 0 ? (
        <div className="card empty-state">
          <div className="empty-title">没有匹配的项目</div>
          <div className="empty-desc">换个关键词再试试。</div>
        </div>
      ) : (
        <div className="project-list">
          {filtered.map((project) => (
            <div className="project-row" key={project.id}>
              <div className="project-avatar">{project.name.slice(0, 1).toUpperCase()}</div>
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
                    {project.content_category && (
                      <span className="badge">{project.content_category}</span>
                    )}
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
                    <Link className="button small primary" to={`/projects/${project.id}`}>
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
