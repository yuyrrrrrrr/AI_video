import { useCallback, useEffect, useState } from 'react'
import { NavLink, Route, Routes } from 'react-router-dom'

import {
  describeError,
  fetchHealth,
  fetchReady,
  type HealthResponse,
  type ReadyResponse,
} from './api/client'

const TABS = [
  { to: '/', label: '概览', end: true },
  { to: '/projects', label: '项目', end: false },
  { to: '/llm-console', label: '模型控制台', end: false },
]

const PIPELINE = [
  { step: '02', name: '上传原始素材', desc: 'mp4 / mov · 15 秒–3 分钟 · 单项目 ≤ 20 条' },
  { step: '03', name: '肖像打码', desc: '逐条标注，默认打码；本地人脸检测生成打码版' },
  { step: '04 / 06', name: '视频分析', desc: '中文转写字幕 · 镜头切分 · 静音检测 · 高光与分类' },
  { step: '07', name: '剪辑草稿', desc: '15 / 30 / 60 秒，默认 3 条候选' },
  { step: '08', name: '人工微调', desc: '选段排序裁剪 · 字幕编辑 · 9:16 预览' },
  { step: '09', name: '合规审查', desc: '违禁词标红定位 · 科普提示语自动叠加' },
  { step: '10 / 11', name: '成片导出', desc: '1080×1920 H.264 · 单条下载 / 批量 zip' },
]

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)
  const [ready, setReady] = useState<ReadyResponse | null>(null)
  const [readyError, setReadyError] = useState<string | null>(null)
  const [checking, setChecking] = useState(false)

  const checkStatus = useCallback(() => {
    setChecking(true)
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
      .finally(() => setChecking(false))
  }, [])

  useEffect(() => {
    checkStatus()
  }, [checkStatus])

  return (
    <div className="app">
      <aside className="sidebar">
        <div>
          <h1 className="brand">AI-Videos</h1>
          <p className="brand-sub">v1 剪辑辅助 · 框架 MVP</p>
        </div>
        <nav className="nav">
          {TABS.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              className={({ isActive }) => (isActive ? 'nav-item active' : 'nav-item')}
            >
              {item.label}
            </NavLink>
          ))}
        </nav>
        <div className="health">
          <span className={health ? 'dot ok' : 'dot bad'} />
          {health ? (
            <span>后端已连接 · {health.environment}</span>
          ) : (
            <span>{checking ? '连接后端中…' : healthError ?? '后端未连接'}</span>
          )}
        </div>
      </aside>

      <main className="content">
        <Routes>
          <Route
            path="/"
            element={
              <Overview
                health={health}
                healthError={healthError}
                ready={ready}
                readyError={readyError}
                checking={checking}
                onRefresh={checkStatus}
              />
            }
          />
          <Route path="/projects" element={<ProjectsPlaceholder />} />
          <Route path="/llm-console" element={<LlmConsolePlaceholder />} />
          <Route
            path="*"
            element={
              <section>
                <h2>页面不存在</h2>
                <p className="muted">请从左侧导航进入。</p>
              </section>
            }
          />
        </Routes>
      </main>
    </div>
  )
}

interface OverviewProps {
  health: HealthResponse | null
  healthError: string | null
  ready: ReadyResponse | null
  readyError: string | null
  checking: boolean
  onRefresh: () => void
}

function Overview({
  health,
  healthError,
  ready,
  readyError,
  checking,
  onRefresh,
}: OverviewProps) {
  const dbOk = ready?.status === 'ok'
  return (
    <section>
      <header className="page-header">
        <div>
          <h2>框架概览</h2>
          <p className="muted">
            前后端联调已打通：前端通过 Vite 代理访问后端 liveness / readiness 探针。
          </p>
        </div>
        <button type="button" className="button" onClick={onRefresh} disabled={checking}>
          {checking ? '检测中…' : '刷新状态'}
        </button>
      </header>

      <div className="card-grid">
        <div className="card">
          <div className="card-label">后端进程（liveness）</div>
          {health ? (
            <>
              <div className="card-value success">正常</div>
              <div className="card-meta">
                {health.app} · {health.environment} · /api/v1/health
              </div>
            </>
          ) : (
            <>
              <div className="card-value danger">未连接</div>
              <div className="card-meta">
                {healthError ?? '请确认后端已在 127.0.0.1:7777 启动'}
              </div>
            </>
          )}
        </div>
        <div className="card">
          <div className="card-label">数据库就绪（readiness）</div>
          {dbOk ? (
            <>
              <div className="card-value success">已就绪</div>
              <div className="card-meta">
                迁移版本：{ready?.latest_migration ?? '—'}（共 {ready?.migrations.length ?? 0} 个）
              </div>
            </>
          ) : (
            <>
              <div className="card-value danger">未就绪</div>
              <div className="card-meta">
                {ready
                  ? `detail: ${ready.detail ?? 'not_ready'}`
                  : readyError ?? '请确认 PostgreSQL 已启动并已执行迁移'}
              </div>
            </>
          )}
        </div>
        <div className="card">
          <div className="card-label">默认模型路由（配置占位，待 ticket 05 接入）</div>
          <div className="card-value">通义千问 → 豆包</div>
          <div className="card-meta">
            主力 qwen3-vl-plus · 备选 doubao-seed-2-2-turbo-261215
          </div>
        </div>
      </div>
      <div className="card-grid" style={{ marginTop: 16 }}>
        <div className="card">
          <div className="card-label">运行方式</div>
          <div className="card-value">本地前后端 + Docker Postgres</div>
          <div className="card-meta">
            后端 uvicorn :7777 · 前端 Vite :5173 · 数据库仅由 Compose 提供（127.0.0.1:5444）
          </div>
        </div>
      </div>

      <h3 className="section-title">v1 处理链路（规划）</h3>
      <ol className="pipeline">
        {PIPELINE.map((item) => (
          <li key={item.name} className="pipeline-item">
            <span className="pipeline-step">{item.step}</span>
            <div>
              <div className="pipeline-name">
                {item.name}
                <span className="badge">待实现</span>
              </div>
              <div className="pipeline-desc">{item.desc}</div>
            </div>
          </li>
        ))}
      </ol>

      <p className="footnote">
        当前为 ticket 01 基础框架；功能按 <code>research/v1-editing/issues/</code> 的阻塞顺序推进。
      </p>
    </section>
  )
}

function ProjectsPlaceholder() {
  return (
    <section>
      <header className="page-header">
        <div>
          <h2>项目</h2>
          <p className="muted">一个项目包含一组原始素材、剪辑草稿与成片。</p>
        </div>
        <button type="button" className="button" disabled>
          新建项目（ticket 02）
        </button>
      </header>
      <div className="empty-state">
        <div className="empty-title">暂无项目</div>
        <div className="empty-desc">
          ticket 02 将实现：项目列表 / 上传原始素材 / 打码标注 / 处理状态与预览。
        </div>
      </div>
    </section>
  )
}

function LlmConsolePlaceholder() {
  return (
    <section>
      <header className="page-header">
        <div>
          <h2>模型控制台</h2>
          <p className="muted">查看与动态切换主备模型、测试生成与降级链路（ticket 05）。</p>
        </div>
      </header>
      <div className="card-grid two">
        <div className="card">
          <div className="card-label">主力模型（配置占位）</div>
          <div className="card-value">通义千问 VL</div>
          <div className="card-meta">qwen3-vl-plus · DashScope OpenAI 兼容接口</div>
          <span className="badge">primary</span>
        </div>
        <div className="card">
          <div className="card-label">备份模型（配置占位）</div>
          <div className="card-value">豆包视觉大模型</div>
          <div className="card-meta">doubao-seed-2-2-turbo-261215 · 火山方舟 /api/v3</div>
          <span className="badge">backup</span>
        </div>
      </div>
      <div className="empty-state">
        <div className="empty-title">模型控制台待接入</div>
        <div className="empty-desc">
          ticket 05 将实现模型列表、路由切换、测试生成（含重试 / 备份 / 兜底链路）与调用记录；
          届时概览页与模型控制台的模型信息改由 GET /api/v1/llm/routing 与 /providers 返回。
        </div>
      </div>
    </section>
  )
}
