import { useCallback, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  describeError,
  fetchLlmProviders,
  fetchLlmRouting,
  fetchProjects,
  type HealthResponse,
  type LlmProvider,
  type LlmRouting,
  type Project,
  type ReadyResponse,
} from '../api/client'

interface DashboardProps {
  health: HealthResponse | null
  healthError: string | null
  ready: ReadyResponse | null
  readyError: string | null
  onRefresh: () => void
}

const WORKFLOW = [
  { step: '01', name: '选题策划', desc: '点子王按门店 / 人群 / 方向生成选题，也可以跳过' },
  { step: '02', name: '上传素材', desc: '批量上传 mp4 / mov，逐条标注是否需要肖像打码' },
  { step: '03', name: '自动处理', desc: '后台任务执行器完成转码、打码与视频分析' },
  { step: '04', name: '生成草稿', desc: '编导按目标时长生成多条候选剪辑草稿' },
  { step: '05', name: '微调与合规', desc: '调整选段 / 字幕，合规审查命中需修改或确认' },
  { step: '06', name: '导出与宣发', desc: '导出 9:16 成片，生成三平台宣发物料并回填状态' },
]

export function DashboardPage({
  health,
  healthError,
  ready,
  readyError,
  onRefresh,
}: DashboardProps) {
  const [projects, setProjects] = useState<Project[]>([])
  const [routing, setRouting] = useState<LlmRouting | null>(null)
  const [providers, setProviders] = useState<LlmProvider[]>([])
  const [loadError, setLoadError] = useState<string | null>(null)
  const [loading, setLoading] = useState(false)

  const load = useCallback(() => {
    setLoading(true)
    onRefresh()
    Promise.all([
      fetchProjects().then(setProjects),
      fetchLlmRouting().then(setRouting),
      fetchLlmProviders().then(setProviders),
    ])
      .then(() => setLoadError(null))
      .catch((err: unknown) => setLoadError(describeError(err)))
      .finally(() => setLoading(false))
  }, [onRefresh])

  useEffect(() => {
    load()
  }, [load])

  const dbOk = ready?.status === 'ok'
  const configuredCount = providers.filter((item) => item.configured).length
  const providerName = (name: string) =>
    providers.find((item) => item.name === name)?.display_name ?? name
  const backendDown = !health
  const dbDown = Boolean(health) && !dbOk

  return (
    <section>
      <header className="page-header">
        <div>
          <h2>工作台</h2>
          <p className="muted">
            从选题、上传素材到剪辑导出与宣发，一站式完成门店短视频制作。
          </p>
        </div>
        <button type="button" className="button" onClick={load} disabled={loading}>
          {loading ? '刷新中…' : '刷新状态'}
        </button>
      </header>

      {backendDown && (
        <div className="banner error">
          <strong>后端服务未连接。</strong>
          {healthError ?? '请确认后端已在 127.0.0.1:7777 启动'}。
          <code>cd backend &amp;&amp; python -m uvicorn app.main:app --host 127.0.0.1 --port 7777</code>
        </div>
      )}
      {dbDown && (
        <div className="banner warn">
          <strong>数据库未就绪。</strong>
          {readyError ?? ready?.detail ?? '请确认 PostgreSQL 已启动并执行迁移'}。
          <code>docker compose up -d db</code>
          <code>cd backend &amp;&amp; python -m app.scripts.migrate</code>
        </div>
      )}
      {loadError && !backendDown && <div className="banner error">{loadError}</div>}

      <div className="stat-grid">
        <div className="stat-card">
          <div className="stat-label">后端服务</div>
          <div className={health ? 'stat-value ok' : 'stat-value bad'}>
            {health ? '运行正常' : '未连接'}
          </div>
          <div className="stat-meta">
            {health ? `${health.app} · ${health.environment}` : '127.0.0.1:7777'}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">数据库</div>
          <div className={dbOk ? 'stat-value ok' : 'stat-value bad'}>
            {dbOk ? '已就绪' : '未就绪'}
          </div>
          <div className="stat-meta">
            {dbOk
              ? `最新迁移：${ready?.latest_migration ?? '—'}`
              : readyError ?? 'PostgreSQL · 5444'}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">模型路由</div>
          <div className="stat-value">
            {routing
              ? `${providerName(routing.primary_provider)} → ${providerName(routing.backup_provider)}`
              : '—'}
          </div>
          <div className="stat-meta">
            {providers.length > 0
              ? `${configuredCount} / ${providers.length} 个供应商已配置密钥`
              : '前往模型控制台查看'}
            {providers.length > 0 && configuredCount === 0 && (
              <span className="stat-hint warn">未配置密钥时大模型调用会走兜底</span>
            )}
          </div>
        </div>
        <div className="stat-card">
          <div className="stat-label">项目</div>
          <div className="stat-value">{projects.length} 个</div>
          <div className="stat-meta">
            <Link to="/projects">进入项目列表 →</Link>
          </div>
        </div>
      </div>

      <div className="dashboard-columns">
        <div className="card">
          <div className="section-head">
            <h3>v1 制作流程</h3>
            <span className="muted small-text">一个项目对应一条完整流水线</span>
          </div>
          <ol className="workflow-list">
            {WORKFLOW.map((item) => (
              <li key={item.step} className="workflow-step">
                <span className="workflow-step-index">{item.step}</span>
                <div>
                  <div className="workflow-step-name">{item.name}</div>
                  <div className="workflow-step-desc">{item.desc}</div>
                </div>
              </li>
            ))}
          </ol>
        </div>

        <div className="card quick-card">
          <div className="section-head">
            <h3>快捷入口</h3>
          </div>
          <Link to="/projects" className="quick-action">
            <span className="quick-action-title">新建或打开项目</span>
            <span className="quick-action-desc">一个项目包含素材、草稿、成片与宣发记录</span>
          </Link>
          <Link to="/llm-console" className="quick-action">
            <span className="quick-action-title">模型控制台</span>
            <span className="quick-action-desc">查看主备模型、切换路由、测试生成与降级链路</span>
          </Link>
          <div className="tips">
            <div className="tips-title">使用提示</div>
            <ul>
              <li>
                上传素材后需要后台任务执行器在线：
                <code>cd backend &amp;&amp; python -m app.worker</code>
              </li>
              <li>没有配置大模型密钥时，选题 / 分析 / 宣发会走兜底或提示失败。</li>
              <li>页面中的任务状态每 2 秒自动刷新，无需手动刷新页面。</li>
            </ul>
          </div>
        </div>
      </div>
    </section>
  )
}
