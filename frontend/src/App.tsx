import { useEffect, useState } from 'react'

import { fetchHealth, type HealthResponse } from './api/client'

type Tab = 'projects' | 'llm-console'

const TABS: { id: Tab; label: string }[] = [
  { id: 'projects', label: '项目' },
  { id: 'llm-console', label: '模型控制台' },
]

export default function App() {
  const [tab, setTab] = useState<Tab>('projects')
  const [health, setHealth] = useState<HealthResponse | null>(null)
  const [healthError, setHealthError] = useState<string | null>(null)

  useEffect(() => {
    fetchHealth()
      .then(setHealth)
      .catch((error: unknown) => {
        setHealthError(error instanceof Error ? error.message : '后端连接失败')
      })
  }, [])

  return (
    <div className="app">
      <aside className="sidebar">
        <h1 className="brand">AI-Videos</h1>
        <nav className="nav">
          {TABS.map((item) => (
            <button
              key={item.id}
              type="button"
              className={item.id === tab ? 'nav-item active' : 'nav-item'}
              onClick={() => setTab(item.id)}
            >
              {item.label}
            </button>
          ))}
        </nav>
        <div className="health">
          {health ? (
            <span className="ok">后端正常 · {health.environment}</span>
          ) : (
            <span className="bad">{healthError ?? '连接后端中…'}</span>
          )}
        </div>
      </aside>
      <main className="content">
        {tab === 'projects' ? <ProjectsPlaceholder /> : <LlmConsolePlaceholder />}
      </main>
    </div>
  )
}

function ProjectsPlaceholder() {
  return (
    <section>
      <h2>项目</h2>
      <p className="muted">项目列表、素材上传与剪辑草稿将在后续迭代中实现。</p>
      <div className="card">暂无项目</div>
    </section>
  )
}

function LlmConsolePlaceholder() {
  return (
    <section>
      <h2>模型控制台</h2>
      <p className="muted">查看与切换主力 / 备份模型、测试生成将在后续迭代中实现。</p>
      <div className="card">大模型工厂尚未接入</div>
    </section>
  )
}
