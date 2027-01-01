import { useCallback, useEffect, useState } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'

import {
  describeError,
  fetchDrafts,
  fetchProject,
  fetchProjectScripts,
  fetchProjectTopics,
  type ProjectDetail,
} from '../api/client'
import { TopicsPanel } from './TopicsPanel'
import { ClipsTab } from './project/ClipsTab'
import { DraftsTab } from './project/DraftsTab'
import { ScriptsTab } from './project/ScriptsTab'

type TabKey = 'clips' | 'topics' | 'drafts' | 'scripts'

const TABS: { key: TabKey; label: string }[] = [
  { key: 'clips', label: '素材与分析' },
  { key: 'topics', label: '选题策划' },
  { key: 'drafts', label: '剪辑草稿' },
  { key: 'scripts', label: '口播脚本' },
]

interface TabCounts {
  clips: number
  topics: number
  drafts: number
  scripts: number
}

export function ProjectDetailPage() {
  const { projectId } = useParams<{ projectId: string }>()
  const [searchParams, setSearchParams] = useSearchParams()
  const tabParam = searchParams.get('tab')
  const activeTab: TabKey = TABS.some((tab) => tab.key === tabParam)
    ? (tabParam as TabKey)
    : 'clips'

  const [project, setProject] = useState<ProjectDetail | null>(null)
  const [counts, setCounts] = useState<TabCounts>({ clips: 0, topics: 0, drafts: 0, scripts: 0 })
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(
    async (silent = false) => {
      if (!projectId) return
      if (!silent) setLoading(true)
      try {
        const data = await fetchProject(projectId)
        setProject(data)
        if (!silent) setError(null)
        const [drafts, topics, scripts] = await Promise.all([
          fetchDrafts(projectId).catch(() => []),
          fetchProjectTopics(projectId).catch(() => []),
          fetchProjectScripts(projectId).catch(() => []),
        ])
        setCounts({
          clips: data.clips.length,
          topics: topics.filter((topic) => topic.adopted_at).length,
          drafts: drafts.length,
          scripts: scripts.length,
        })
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

  const setTab = (key: TabKey) => {
    const next = new URLSearchParams(searchParams)
    next.set('tab', key)
    setSearchParams(next, { replace: true })
  }

  if (loading && !project) {
    return (
      <section className="card empty-state">
        <div className="empty-desc">加载项目中…</div>
      </section>
    )
  }

  if (!project) {
    return (
      <section className="card empty-state">
        <div className="empty-icon">!</div>
        <div className="empty-title">项目不存在</div>
        <div className="empty-desc">{error ?? '该项目可能已被删除。'}</div>
        <Link className="button primary" to="/projects">
          返回项目列表
        </Link>
      </section>
    )
  }

  return (
    <section>
      <div className="workspace-header">
        <div>
          <div className="breadcrumb">
            <Link to="/projects">项目</Link>
            <span className="breadcrumb-sep">/</span>
            <span>{project.name}</span>
          </div>
          <h2>{project.name}</h2>
          <p className="muted small-text">
            创建于 {new Date(project.created_at).toLocaleString('zh-CN')} ·
            按「素材 → 选题 → 草稿 → 口播脚本」推进
          </p>
        </div>
        <Link className="button" to="/projects">
          返回列表
        </Link>
      </div>

      <div className="tabs" role="tablist">
        {TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.key}
            className={activeTab === tab.key ? 'tab active' : 'tab'}
            onClick={() => setTab(tab.key)}
          >
            {tab.label}
            {counts[tab.key] > 0 && <span className="tab-count">{counts[tab.key]}</span>}
          </button>
        ))}
      </div>

      <div className="tab-content">
        {activeTab === 'clips' && <ClipsTab project={project} reload={load} />}
        {activeTab === 'topics' && (
          <TopicsPanel projectId={project.id} onChanged={() => load(true)} />
        )}
        {activeTab === 'drafts' && <DraftsTab projectId={project.id} clips={project.clips} />}
        {activeTab === 'scripts' && <ScriptsTab projectId={project.id} />}
      </div>
    </section>
  )
}
