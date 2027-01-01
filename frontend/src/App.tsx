import { useCallback, useEffect, useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'

import {
  describeError,
  fetchHealth,
  fetchReady,
  type HealthResponse,
  type ReadyResponse,
} from './api/client'
import { DashboardPage } from './pages/DashboardPage'
import { LlmConsolePage } from './pages/LlmConsolePage'
import { ProjectDetailPage } from './pages/ProjectDetailPage'
import { ProjectsPage } from './pages/ProjectsPage'

const NAV_ITEMS = [
  { to: '/', label: '工作台', end: true, icon: '◈' },
  { to: '/projects', label: '项目', end: false, icon: '▤' },
  { to: '/llm-console', label: '模型控制台', end: false, icon: '⚙' },
]

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)
  const [ready, setReady] = useState<ReadyResponse | null>(null)
  const [readyError, setReadyError] = useState<string | null>(null)

  const checkStatus = useCallback(() => {
    fetchHealth()
      .then((data) => {
        setHealth(data)
        setHealthError(null)
      })
      .catch((error: unknown) => {
        setHealth(null)
        setHealthError(describeError(error))
      })
    fetchReady()
      .then((data) => {
        setReady(data)
        setReadyError(null)
      })
      .catch((error: unknown) => {
        setReady(null)
        setReadyError(describeError(error))
      })
  }, [])

  useEffect(() => {
    checkStatus()
    const timer = window.setInterval(checkStatus, 15000)
    return () => window.clearInterval(timer)
  }, [checkStatus])

  const dbOk = ready?.status === 'ok'

  return (
    <div className="app-shell">
      <aside className="sidebar">
        <div className="brand-block">
          <div className="brand-mark">AV</div>
          <div>
            <div className="brand-name">AI-Videos</div>
            <div className="brand-sub">门店视频宣发工作台</div>
          </div>
        </div>

        <div className="nav-section-label">工作区</div>
        <nav className="nav">
          {NAV_ITEMS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => (isActive ? 'nav-item active' : 'nav-item')}
            >
              <span className="nav-icon">{item.icon}</span>
              {item.label}
            </NavLink>
          ))}
        </nav>

        <div className="sidebar-status">
          <div className="sidebar-status-row">
            <span className={health ? 'status-dot ok' : 'status-dot bad'} />
            <span>后端服务</span>
            <span className="sidebar-status-value">{health ? '在线' : '离线'}</span>
          </div>
          <div className="sidebar-status-row">
            <span className={dbOk ? 'status-dot ok' : 'status-dot bad'} />
            <span>数据库</span>
            <span className="sidebar-status-value">{dbOk ? '就绪' : '未就绪'}</span>
          </div>
          {(!health || !dbOk) && (
            <div className="sidebar-status-hint">
              {!health
                ? healthError ?? '请启动后端 127.0.0.1:7777'
                : readyError ?? '请检查 PostgreSQL（5444）与迁移'}
            </div>
          )}
        </div>
      </aside>

      <main className="content">
        <Routes>
          <Route
            path="/"
            element={
              <DashboardPage
                health={health}
                healthError={healthError}
                ready={ready}
                readyError={readyError}
                onRefresh={checkStatus}
              />
            }
          />
          <Route path="/projects" element={<ProjectsPage />} />
          <Route path="/projects/:projectId" element={<ProjectDetailPage />} />
          <Route path="/llm-console" element={<LlmConsolePage />} />
          <Route
            path="*"
            element={
              <section className="empty-state card">
                <div className="empty-title">页面不存在</div>
                <div className="empty-desc">请从左侧导航进入。</div>
              </section>
            }
          />
        </Routes>
      </main>
    </div>
  )
}
