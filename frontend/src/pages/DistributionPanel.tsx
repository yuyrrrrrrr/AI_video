import { useCallback, useEffect, useState } from 'react'

import {
  DISTRIBUTION_STATUS_LABELS,
  PLATFORM_LABELS,
  describeError,
  fetchDistribution,
  generateDistribution,
  updateDistributionPost,
  type DistributionPost,
} from '../api/client'

export function DistributionPanel({ exportId }: { exportId: string }) {
  const [posts, setPosts] = useState<DistributionPost[]>([])
  const [generating, setGenerating] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [notice, setNotice] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setPosts(await fetchDistribution(exportId))
      setError(null)
    } catch (err) {
      setError(describeError(err))
    }
  }, [exportId])

  useEffect(() => {
    load()
  }, [load])

  const handleGenerate = async () => {
    setGenerating(true)
    setError(null)
    setNotice(null)
    try {
      const result = await generateDistribution(exportId)
      setPosts(result.posts)
      setNotice('已生成抖音 / 小红书 / 视频号三平台宣发物料。')
    } catch (err) {
      setError(describeError(err))
    } finally {
      setGenerating(false)
    }
  }

  const handlePostUpdated = (updated: DistributionPost) => {
    setPosts((prev) => prev.map((item) => (item.id === updated.id ? updated : item)))
    setError(null)
  }

  return (
    <div className="distribution-panel">
      <div className="analysis-title">宣发物料（半自动：生成三平台发布物料，人工发布后回填状态）</div>
      {error && <div className="error-banner small">{error}</div>}
      {notice && <div className="notice-banner">{notice}</div>}
      <div className="row-actions">
        <button
          type="button"
          className="button primary small"
          onClick={handleGenerate}
          disabled={generating}
        >
          {generating ? '生成中…' : posts.length > 0 ? '重新生成宣发物料' : '生成宣发物料'}
        </button>
      </div>

      {posts.length > 0 && (
        <div className="distribution-grid">
          {posts.map((post) => (
            <DistributionCard key={post.id} post={post} onUpdated={handlePostUpdated} />
          ))}
        </div>
      )}
    </div>
  )
}

function DistributionCard({
  post,
  onUpdated,
}: {
  post: DistributionPost
  onUpdated: (post: DistributionPost) => void
}) {
  const [urlInput, setUrlInput] = useState('')
  const [reasonInput, setReasonInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [localError, setLocalError] = useState<string | null>(null)
  const [copied, setCopied] = useState(false)

  const copyText = `${post.title}\n${post.body}\n${post.hashtags.join(' ')}`

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(copyText)
      setCopied(true)
      window.setTimeout(() => setCopied(false), 1500)
    } catch {
      setLocalError('复制失败，请手动选中复制')
    }
  }

  const patchStatus = async (payload: {
    status: string
    published_url?: string | null
    failure_reason?: string | null
  }) => {
    setBusy(true)
    setLocalError(null)
    try {
      onUpdated(await updateDistributionPost(post.id, payload))
    } catch (err) {
      setLocalError(describeError(err))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="dist-card">
      <div className="dist-card-header">
        <span className="dist-platform">{PLATFORM_LABELS[post.platform] ?? post.platform}</span>
        <span className={`status-badge dist-status-${post.status}`}>
          {DISTRIBUTION_STATUS_LABELS[post.status] ?? post.status}
        </span>
      </div>

      <div className="dist-title">{post.title}</div>
      <div className="dist-body">{post.body}</div>
      {post.hashtags.length > 0 && (
        <div className="dist-hashtags">
          {post.hashtags.map((tag, index) => (
            <span className="hashtag-chip" key={`${tag}-${index}`}>
              {tag}
            </span>
          ))}
        </div>
      )}
      {post.cover_suggestion && (
        <div className="dist-extra">封面建议：{post.cover_suggestion}</div>
      )}
      {post.schedule_suggestion && (
        <div className="dist-extra">发布时机建议：{post.schedule_suggestion}</div>
      )}
      {post.published_url && (
        <div className="dist-extra">
          成片链接：
          <a href={post.published_url} target="_blank" rel="noreferrer">
            {post.published_url}
          </a>
        </div>
      )}
      {post.failure_reason && (
        <div className="dist-extra danger-text">失败原因：{post.failure_reason}</div>
      )}
      {localError && <div className="error-banner small">{localError}</div>}

      <div className="row-actions">
        <button type="button" className="button small" onClick={handleCopy}>
          {copied ? '已复制' : '复制文案'}
        </button>
      </div>

      <div className="dist-actions">
        <input
          className="input tiny-wide"
          placeholder="成片链接（可选）"
          value={urlInput}
          onChange={(event) => setUrlInput(event.target.value)}
        />
        <button
          type="button"
          className="button small primary"
          disabled={busy}
          onClick={() =>
            patchStatus({ status: 'published', published_url: urlInput || null })
          }
        >
          标记已发布
        </button>
      </div>
      <div className="dist-actions">
        <input
          className="input tiny-wide"
          placeholder="失败原因（可选）"
          value={reasonInput}
          onChange={(event) => setReasonInput(event.target.value)}
        />
        <button
          type="button"
          className="button small"
          disabled={busy}
          onClick={() =>
            patchStatus({ status: 'failed', failure_reason: reasonInput || null })
          }
        >
          标记失败
        </button>
        {post.status !== 'pending' && (
          <button
            type="button"
            className="button small"
            disabled={busy}
            onClick={() => patchStatus({ status: 'pending' })}
          >
            回退待发布
          </button>
        )}
      </div>
    </div>
  )
}
