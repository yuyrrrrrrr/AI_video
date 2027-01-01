import { useCallback, useEffect, useState } from 'react'

import {
  describeError,
  fetchLlmProviders,
  fetchLlmRouting,
  testLlm,
  updateLlmRouting,
  type LlmProvider,
  type LlmRouting,
  type LlmTestResponse,
} from '../api/client'

const ROLE_LABELS: Record<string, string> = {
  primary: '主力',
  backup: '备份',
  fallback: '兜底',
}

const ATTEMPT_KIND_LABELS: Record<string, string> = {
  initial: '首次',
  transport_retry: '传输重试',
  validation_repair: '校验修复',
  backup: '备份执行',
  fallback: '兜底',
}

export function LlmConsolePage() {
  const [providers, setProviders] = useState<LlmProvider[]>([])
  const [routing, setRouting] = useState<LlmRouting | null>(null)
  const [primary, setPrimary] = useState('')
  const [backup, setBackup] = useState('')
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const [prompt, setPrompt] = useState('')
  const [testing, setTesting] = useState(false)
  const [testResult, setTestResult] = useState<LlmTestResponse | null>(null)
  const [testError, setTestError] = useState<string | null>(null)

  const load = useCallback(async () => {
    setLoading(true)
    try {
      const [providerList, currentRouting] = await Promise.all([
        fetchLlmProviders(),
        fetchLlmRouting(),
      ])
      setProviders(providerList)
      setRouting(currentRouting)
      setPrimary(currentRouting.primary_provider)
      setBackup(currentRouting.backup_provider)
      setError(null)
    } catch (err) {
      setError(describeError(err))
    } finally {
      setLoading(false)
    }
  }, [])

  useEffect(() => {
    load()
  }, [load])

  const providerName = (name: string) =>
    providers.find((item) => item.name === name)?.display_name ?? name

  const routingChanged =
    routing != null && (primary !== routing.primary_provider || backup !== routing.backup_provider)
  const routingValid = Boolean(primary && backup && primary !== backup)

  const handleSwitch = async () => {
    if (!routingValid) return
    setSaving(true)
    setNotice(null)
    try {
      const updated = await updateLlmRouting(primary, backup)
      setRouting(updated)
      setError(null)
      setNotice('路由已切换并持久化，立即生效（无需重启）。')
    } catch (err) {
      setError(describeError(err))
    } finally {
      setSaving(false)
    }
  }

  const handleTest = async () => {
    setTesting(true)
    setTestError(null)
    setTestResult(null)
    try {
      const result = await testLlm(prompt)
      setTestResult(result)
    } catch (err) {
      setTestError(describeError(err))
    } finally {
      setTesting(false)
    }
  }

  return (
    <section>
      <header className="page-header">
        <div>
          <h2>模型控制台</h2>
          <p className="muted">
            查看与动态切换主备模型；用当前路由发起测试生成，查看耗时与实际降级链路（主力 → 重试 → 校验修复 → 备份 → 兜底）。
          </p>
        </div>
        <button type="button" className="button" onClick={load} disabled={loading}>
          {loading ? '加载中…' : '刷新'}
        </button>
      </header>

      {error && <div className="error-banner">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}

      {routing && (
        <div className="card-grid two">
          <div className="card">
            <div className="card-label">当前主力模型</div>
            <div className="card-value">{providerName(routing.primary_provider)}</div>
            <div className="card-meta">
              {providers.find((p) => p.name === routing.primary_provider)?.model ?? '—'}
              <span className="badge">primary</span>
            </div>
          </div>
          <div className="card">
            <div className="card-label">当前备份模型</div>
            <div className="card-value">{providerName(routing.backup_provider)}</div>
            <div className="card-meta">
              {providers.find((p) => p.name === routing.backup_provider)?.model ?? '—'}
              <span className="badge">backup</span>
            </div>
          </div>
        </div>
      )}

      <h3 className="section-title">模型供应商</h3>
      <div className="provider-list">
        {providers.map((item) => (
          <div className="provider-row" key={item.name}>
            <div>
              <div className="provider-name">
                {item.display_name}
                <span className="badge">{item.name}</span>
                {item.name === routing?.primary_provider && <span className="badge role-primary">主力</span>}
                {item.name === routing?.backup_provider && <span className="badge role-backup">备份</span>}
              </div>
              <div className="provider-meta">
                模型：{item.model} · 接口：{item.base_url}
              </div>
            </div>
            <span className={item.configured ? 'status-badge status-ready' : 'status-badge status-failed'}>
              {item.configured ? '已配置密钥' : '未配置密钥'}
            </span>
          </div>
        ))}
      </div>

      <h3 className="section-title">切换主备路由</h3>
      <div className="card routing-card">
        <div className="form-field">
          <label className="field-label" htmlFor="primary-select">
            主力模型
          </label>
          <select
            id="primary-select"
            className="input select"
            value={primary}
            onChange={(event) => setPrimary(event.target.value)}
          >
            {providers.map((item) => (
              <option key={item.name} value={item.name}>
                {item.display_name}（{item.model}）
              </option>
            ))}
          </select>
        </div>
        <div className="form-field">
          <label className="field-label" htmlFor="backup-select">
            备份模型
          </label>
          <select
            id="backup-select"
            className="input select"
            value={backup}
            onChange={(event) => setBackup(event.target.value)}
          >
            {providers.map((item) => (
              <option key={item.name} value={item.name}>
                {item.display_name}（{item.model}）
              </option>
            ))}
          </select>
        </div>
        <div className="row-actions">
          <button
            type="button"
            className="button primary"
            onClick={handleSwitch}
            disabled={saving || !routingChanged || !routingValid}
          >
            {saving ? '切换中…' : '切换路由'}
          </button>
          {!routingValid && <span className="field-hint danger-text">主力与备份不能是同一个供应商</span>}
          {routingValid && !routingChanged && <span className="field-hint">当前即为已生效路由</span>}
        </div>
      </div>

      <h3 className="section-title">测试生成</h3>
      <div className="card routing-card">
        <div className="form-field grow">
          <label className="field-label" htmlFor="test-prompt">
            自定义提示（可选；留空使用默认连通性测试）
          </label>
          <input
            id="test-prompt"
            className="input"
            value={prompt}
            maxLength={2000}
            placeholder="例如：用一句话介绍艾灸的好处"
            onChange={(event) => setPrompt(event.target.value)}
          />
        </div>
        <div className="row-actions">
          <button type="button" className="button primary" onClick={handleTest} disabled={testing}>
            {testing ? '请求中…' : '发起测试生成'}
          </button>
        </div>
      </div>

      {testError && <div className="error-banner">{testError}</div>}
      {testResult && <TestResultCard result={testResult} />}
    </section>
  )
}

function TestResultCard({ result }: { result: LlmTestResponse }) {
  const chain = result.chain
  return (
    <div className="card test-result">
      <div className="test-summary">
        <span className={result.degraded ? 'status-badge status-failed' : 'status-badge status-ready'}>
          {result.degraded ? '已降级' : result.success ? '成功' : '失败'}
        </span>
        <span className="test-meta">
          实际走：{ROLE_LABELS[result.role] ?? result.role}（{result.provider} / {result.model}）
        </span>
        <span className="test-meta">耗时 {result.elapsed_ms} ms</span>
        <span className="test-meta">
          {result.capability} · {result.prompt_version}
        </span>
      </div>
      <div className="code-block">
        <pre>{JSON.stringify(result.result, null, 2)}</pre>
      </div>
      <h4 className="subsection-title">实际降级链路（{chain.length} 次尝试）</h4>
      <div className="chain-table-wrap">
        <table className="chain-table">
          <thead>
            <tr>
              <th>#</th>
              <th>角色</th>
              <th>尝试类型</th>
              <th>供应商 / 模型</th>
              <th>结果</th>
              <th>耗时</th>
              <th>Tokens（输入 / 输出 / 合计）</th>
            </tr>
          </thead>
          <tbody>
            {chain.map((trace) => (
              <tr key={trace.attempt}>
                <td>{trace.attempt}</td>
                <td>{ROLE_LABELS[trace.role] ?? trace.role}</td>
                <td>{ATTEMPT_KIND_LABELS[trace.attempt_kind] ?? trace.attempt_kind}</td>
                <td>
                  {trace.provider}
                  <div className="provider-meta">{trace.model}</div>
                </td>
                <td>
                  {trace.success ? (
                    <span className="status-badge status-ready">成功</span>
                  ) : (
                    <span className="status-badge status-failed">
                      {trace.error_type ?? '失败'}
                    </span>
                  )}
                  {trace.error_message && (
                    <div className="provider-meta error-text">{trace.error_message}</div>
                  )}
                </td>
                <td>{trace.latency_ms != null ? `${trace.latency_ms} ms` : '—'}</td>
                <td>
                  {trace.prompt_tokens ?? '—'} / {trace.completion_tokens ?? '—'} /{' '}
                  {trace.total_tokens ?? '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}
