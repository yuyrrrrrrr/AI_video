export interface ApiErrorPayload {
  code?: string
  message?: string
  details?: unknown
  request_id?: string
}

export interface ApiErrorBody {
  error?: ApiErrorPayload
}

export class ApiError extends Error {
  readonly status: number
  readonly code: string
  readonly requestId?: string
  readonly details?: unknown

  constructor(
    status: number,
    code: string,
    message: string,
    requestId?: string,
    details?: unknown,
  ) {
    super(message)
    this.name = 'ApiError'
    this.status = status
    this.code = code
    this.requestId = requestId
    this.details = details
  }
}

function newRequestId(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID()
  }
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`
}

/** 统一 API 客户端：透传 X-Request-ID，解析后端统一错误体 {error:{code,message,details,request_id}}。 */
export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers)
  if (!headers.has('X-Request-ID')) {
    headers.set('X-Request-ID', newRequestId())
  }
  if (init.body && !(init.body instanceof FormData) && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json')
  }

  const response = await fetch(path, { ...init, headers })
  if (!response.ok) {
    let body: ApiErrorBody | null = null
    try {
      body = (await response.json()) as ApiErrorBody
    } catch {
      // 非 JSON 错误体（如代理层错误）
    }
    const requestId =
      body?.error?.request_id ?? response.headers.get('X-Request-ID') ?? undefined
    throw new ApiError(
      response.status,
      body?.error?.code ?? 'http_error',
      body?.error?.message ?? `请求失败（${response.status}）`,
      requestId,
      body?.error?.details,
    )
  }
  if (response.status === 204) {
    return undefined as T
  }
  return (await response.json()) as T
}

export interface HealthResponse {
  status: string
  app: string
  environment: string
}

export interface ReadyResponse {
  status: string
  database: string
  migrations: string[]
  latest_migration: string | null
  detail?: string
}

export function fetchHealth(): Promise<HealthResponse> {
  return apiFetch<HealthResponse>('/api/v1/health')
}

/** readiness 探针在未就绪时返回 503，需要读取响应体展示状态而不是当作异常。 */
export async function fetchReady(): Promise<ReadyResponse> {
  const response = await fetch('/api/v1/ready', {
    headers: { 'X-Request-ID': newRequestId() },
  })
  return (await response.json()) as ReadyResponse
}

export function describeError(error: unknown): string {
  if (error instanceof ApiError) {
    return error.requestId
      ? `${error.message}（request_id: ${error.requestId}）`
      : error.message
  }
  return error instanceof Error ? error.message : '请求失败'
}

// ── 项目与原始素材（ticket 02） ──

export interface Project {
  id: string
  name: string
  content_category: string | null
  content_category_source: string | null
  created_at: string
  updated_at: string
}

export interface Clip {
  id: string
  project_id: string
  original_filename: string
  needs_masking: boolean
  status: 'uploaded' | 'processing' | 'ready' | 'failed'
  failure_reason: string | null
  duration_seconds: number | null
  width: number | null
  height: number | null
  rotation_degrees: number
  analysis_status: AnalysisStatus
  content_category: string | null
  content_category_source: string | null
  created_at: string
  updated_at: string
}

export interface ProjectDetail extends Project {
  clips: Clip[]
}

export const CLIP_STATUS_LABELS: Record<Clip['status'], string> = {
  uploaded: '上传完成（待转码）',
  processing: '处理中',
  ready: '就绪',
  failed: '失败',
}

export function fetchProjects(): Promise<Project[]> {
  return apiFetch<Project[]>('/api/v1/projects')
}

export function createProject(name: string): Promise<Project> {
  return apiFetch<Project>('/api/v1/projects', {
    method: 'POST',
    body: JSON.stringify({ name }),
  })
}

export function fetchProject(projectId: string): Promise<ProjectDetail> {
  return apiFetch<ProjectDetail>(`/api/v1/projects/${projectId}`)
}

export function renameProject(projectId: string, name: string): Promise<Project> {
  return apiFetch<Project>(`/api/v1/projects/${projectId}`, {
    method: 'PATCH',
    body: JSON.stringify({ name }),
  })
}

export function deleteProject(projectId: string): Promise<void> {
  return apiFetch<void>(`/api/v1/projects/${projectId}`, { method: 'DELETE' })
}

export interface ClipUploadItem {
  file: File
  needsMasking: boolean
}

export function uploadClips(
  projectId: string,
  items: ClipUploadItem[],
): Promise<Clip[]> {
  const form = new FormData()
  for (const item of items) {
    form.append('files', item.file, item.file.name)
    form.append('needs_masking', item.needsMasking ? 'true' : 'false')
  }
  return apiFetch<Clip[]>(`/api/v1/projects/${projectId}/clips`, {
    method: 'POST',
    body: form,
  })
}

export function updateClipMasking(clipId: string, needsMasking: boolean): Promise<Clip> {
  return apiFetch<Clip>(`/api/v1/clips/${clipId}`, {
    method: 'PATCH',
    body: JSON.stringify({ needs_masking: needsMasking }),
  })
}

export function retryClip(clipId: string): Promise<Clip> {
  return apiFetch<Clip>(`/api/v1/clips/${clipId}/retry`, { method: 'POST' })
}

export function deleteClip(clipId: string): Promise<void> {
  return apiFetch<void>(`/api/v1/clips/${clipId}`, { method: 'DELETE' })
}

export function clipMediaUrl(clipId: string): string {
  return `/api/v1/clips/${clipId}/media`
}

// ── 视频分析（ticket 06） ──

export const CONTENT_CATEGORIES = ['知识科普', '店面宣传', '日常活动展示', '顾客体验'] as const
export type ContentCategory = (typeof CONTENT_CATEGORIES)[number]

export type AnalysisStatus = 'idle' | 'pending' | 'running' | 'succeeded' | 'failed'

export interface TranscriptLine {
  line_index: number
  start_seconds: number
  end_seconds: number
  text: string
}

export interface ShotInfo {
  shot_index: number
  start_seconds: number
  end_seconds: number
}

export interface SilenceInfo {
  start_seconds: number
  end_seconds: number
}

export interface HighlightInfo {
  start_seconds: number
  end_seconds: number
  score: number
  reason: string | null
  source: 'llm' | 'heuristic'
}

export interface ClipAnalysis {
  clip_id: string
  analysis_status: AnalysisStatus
  content_category: ContentCategory | null
  content_category_source: 'llm' | 'fallback' | 'manual' | null
  degraded: boolean
  transcript_lines: TranscriptLine[]
  shots: ShotInfo[]
  silences: SilenceInfo[]
  highlights: HighlightInfo[]
}

export const ANALYSIS_STATUS_LABELS: Record<AnalysisStatus, string> = {
  idle: '未分析',
  pending: '排队中',
  running: '分析中',
  succeeded: '分析完成',
  failed: '分析失败',
}

export const CATEGORY_SOURCE_LABELS: Record<string, string> = {
  llm: '大模型',
  fallback: '兜底',
  manual: '手动',
}

export function fetchClipAnalysis(clipId: string): Promise<ClipAnalysis> {
  return apiFetch<ClipAnalysis>(`/api/v1/clips/${clipId}/analysis`)
}

export function analyzeClip(clipId: string): Promise<Clip> {
  return apiFetch<Clip>(`/api/v1/clips/${clipId}/analyze`, { method: 'POST' })
}

export function updateClipCategory(clipId: string, category: ContentCategory): Promise<Clip> {
  return apiFetch<Clip>(`/api/v1/clips/${clipId}/category`, {
    method: 'PATCH',
    body: JSON.stringify({ content_category: category }),
  })
}

// ── 编导 / 草稿 / 脚本（ticket 07，选题列表来自 ticket 13） ──

export interface Topic {
  id: string
  project_id: string
  title: string
  angle: string | null
  hook: string | null
  suggested_category: ContentCategory | null
  material_hint: string | null
  reason: string | null
  adopted_at: string | null
  created_at: string
}

export interface DraftSegment {
  id: number
  clip_id: string
  order_index: number
  source_start_seconds: number
  source_end_seconds: number
}

export interface DraftSubtitle {
  id: number
  order_index: number
  start_seconds: number
  end_seconds: number
  text: string
  clip_id?: string | null
  line_index?: number | null
  source_start_seconds?: number | null
  source_end_seconds?: number | null
}

export interface Draft {
  id: string
  project_id: string
  title: string | null
  target_duration_seconds: number
  content_category: ContentCategory | null
  category_source: 'llm' | 'fallback' | 'manual' | null
  includes_disclaimer: boolean
  compliance_acknowledged_at: string | null
  created_at: string
  updated_at: string
  total_duration_seconds: number
  segments: DraftSegment[]
  subtitles: DraftSubtitle[]
}

export interface JobRecord {
  id: string
  project_id: string | null
  kind: string
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  progress: number
  error_message: string | null
  result: Record<string, unknown> | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export function fetchProjectTopics(projectId: string): Promise<Topic[]> {
  return apiFetch<Topic[]>(`/api/v1/projects/${projectId}/topics`)
}

export function generateDrafts(
  projectId: string,
  payload: { target_duration_seconds: number; candidate_count: number; topic_id?: string | null },
): Promise<{ job_id: string; status: string }> {
  return apiFetch<{ job_id: string; status: string }>(
    `/api/v1/projects/${projectId}/drafts/generate`,
    { method: 'POST', body: JSON.stringify(payload) },
  )
}

export function fetchDrafts(projectId: string): Promise<Draft[]> {
  return apiFetch<Draft[]>(`/api/v1/projects/${projectId}/drafts`)
}

export function fetchProjectJobs(projectId: string, kind?: string): Promise<JobRecord[]> {
  const query = kind ? `?kind=${encodeURIComponent(kind)}` : ''
  return apiFetch<JobRecord[]>(`/api/v1/projects/${projectId}/jobs${query}`)
}

// ── 草稿编辑器与口播脚本（ticket 08） ──

export interface ScriptRecord {
  id: string
  project_id: string
  topic_id: string | null
  content: string
  created_at: string
  updated_at: string
}

export function addDraftSegment(
  draftId: string,
  payload: {
    clip_id: string
    source_start_seconds: number
    source_end_seconds: number
    position_index?: number | null
  },
): Promise<Draft> {
  return apiFetch<Draft>(`/api/v1/drafts/${draftId}/segments`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateDraftSegment(
  draftId: string,
  segmentId: number,
  payload: { source_start_seconds?: number; source_end_seconds?: number },
): Promise<Draft> {
  return apiFetch<Draft>(`/api/v1/drafts/${draftId}/segments/${segmentId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function deleteDraftSegment(draftId: string, segmentId: number): Promise<Draft> {
  return apiFetch<Draft>(`/api/v1/drafts/${draftId}/segments/${segmentId}`, {
    method: 'DELETE',
  })
}

export function reorderDraftSegments(draftId: string, segmentIds: number[]): Promise<Draft> {
  return apiFetch<Draft>(`/api/v1/drafts/${draftId}/segments/order`, {
    method: 'PATCH',
    body: JSON.stringify({ segment_ids: segmentIds }),
  })
}

export function updateDraftSubtitle(
  draftId: string,
  subtitleId: number,
  text: string,
): Promise<Draft> {
  return apiFetch<Draft>(`/api/v1/drafts/${draftId}/subtitles/${subtitleId}`, {
    method: 'PATCH',
    body: JSON.stringify({ text }),
  })
}

export function fetchProjectScripts(projectId: string): Promise<ScriptRecord[]> {
  return apiFetch<ScriptRecord[]>(`/api/v1/projects/${projectId}/scripts`)
}

export function updateScript(scriptId: string, content: string): Promise<ScriptRecord> {
  return apiFetch<ScriptRecord>(`/api/v1/scripts/${scriptId}`, {
    method: 'PATCH',
    body: JSON.stringify({ content }),
  })
}

// ── 大模型工厂与模型控制台（ticket 05） ──

export interface LlmProvider {
  name: string
  display_name: string
  model: string
  base_url: string
  configured: boolean
}

export interface LlmRouting {
  primary_provider: string
  backup_provider: string
  updated_at: string | null
}

export interface LlmAttemptTrace {
  attempt: number
  role: 'primary' | 'backup' | 'fallback'
  attempt_kind: 'initial' | 'transport_retry' | 'validation_repair' | 'backup' | 'fallback'
  provider: string
  model: string
  success: boolean
  error_type: string | null
  error_message: string | null
  latency_ms: number | null
  prompt_tokens: number | null
  completion_tokens: number | null
  total_tokens: number | null
}

export interface LlmTestResponse {
  result: unknown
  success: boolean
  degraded: boolean
  role: 'primary' | 'backup' | 'fallback'
  provider: string
  model: string
  elapsed_ms: number
  capability: string
  prompt_version: string
  raw_content: string | null
  chain: LlmAttemptTrace[]
}

export function fetchLlmProviders(): Promise<LlmProvider[]> {
  return apiFetch<LlmProvider[]>('/api/v1/llm/providers')
}

export function fetchLlmRouting(): Promise<LlmRouting> {
  return apiFetch<LlmRouting>('/api/v1/llm/routing')
}

export function updateLlmRouting(
  primaryProvider: string,
  backupProvider: string,
): Promise<LlmRouting> {
  return apiFetch<LlmRouting>('/api/v1/llm/routing', {
    method: 'PUT',
    body: JSON.stringify({
      primary_provider: primaryProvider,
      backup_provider: backupProvider,
    }),
  })
}

export function testLlm(prompt?: string): Promise<LlmTestResponse> {
  return apiFetch<LlmTestResponse>('/api/v1/llm/test', {
    method: 'POST',
    body: JSON.stringify(prompt && prompt.trim() ? { prompt: prompt.trim() } : {}),
  })
}


// ── 合规审查与科普提示语（ticket 09） ──

export interface ComplianceHit {
  term: string
  risk_level: 'forbidden' | 'warning'
  risk_label: string
  subtitle_index: number
  start_seconds: number
  end_seconds: number
  matched_text: string
}

export interface ComplianceResult {
  draft_id: string
  hits: ComplianceHit[]
  requires_ack: boolean
  acknowledged: boolean
  can_export: boolean
  includes_disclaimer: boolean
  disclaimer_text: string | null
}

export function fetchDraftCompliance(draftId: string): Promise<ComplianceResult> {
  return apiFetch<ComplianceResult>(`/api/v1/drafts/${draftId}/compliance`)
}

export function acknowledgeDraftCompliance(draftId: string): Promise<ComplianceResult> {
  return apiFetch<ComplianceResult>(`/api/v1/drafts/${draftId}/compliance/acknowledge`, {
    method: 'POST',
  })
}

export function updateDraftCategory(
  draftId: string,
  category: ContentCategory,
): Promise<Draft> {
  return apiFetch<Draft>(`/api/v1/drafts/${draftId}/category`, {
    method: 'PATCH',
    body: JSON.stringify({ content_category: category }),
  })
}


// ── 成片导出（ticket 10） ──

export interface ExportRecord {
  id: string
  project_id: string
  draft_id: string
  batch_id: string | null
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  progress: number
  output_path: string | null
  error_message: string | null
  created_at: string
  finished_at: string | null
}

export const EXPORT_STATUS_LABELS: Record<ExportRecord['status'], string> = {
  pending: '排队中',
  running: '导出中',
  succeeded: '导出完成',
  failed: '导出失败',
}

export function createExport(draftId: string): Promise<ExportRecord> {
  return apiFetch<ExportRecord>(`/api/v1/drafts/${draftId}/exports`, { method: 'POST' })
}

export function fetchDraftExports(draftId: string): Promise<ExportRecord[]> {
  return apiFetch<ExportRecord[]>(`/api/v1/drafts/${draftId}/exports`)
}

export function retryExport(exportId: string): Promise<ExportRecord> {
  return apiFetch<ExportRecord>(`/api/v1/exports/${exportId}/retry`, { method: 'POST' })
}

export function exportDownloadUrl(exportId: string): string {
  return `/api/v1/exports/${exportId}/download`
}


// ── 批量导出 zip（ticket 11） ──

export interface BatchItem extends ExportRecord {
  draft_title: string | null
}

export interface BatchRecord {
  id: string
  project_id: string
  status: 'pending' | 'running' | 'succeeded' | 'failed'
  zip_path: string | null
  error_message: string | null
  created_at: string
  finished_at: string | null
  progress: number
  zip_available: boolean
  summary: { total: number; succeeded: number; failed: number; pending: number; running: number }
  items: BatchItem[]
}

export function createExportBatch(projectId: string, draftIds: string[]): Promise<BatchRecord> {
  return apiFetch<BatchRecord>(`/api/v1/projects/${projectId}/export-batches`, {
    method: 'POST',
    body: JSON.stringify({ draft_ids: draftIds }),
  })
}

export function fetchProjectBatches(projectId: string): Promise<BatchRecord[]> {
  return apiFetch<BatchRecord[]>(`/api/v1/projects/${projectId}/export-batches`)
}

export function getExportBatch(batchId: string): Promise<BatchRecord> {
  return apiFetch<BatchRecord>(`/api/v1/export-batches/${batchId}`)
}

export function retryExportBatch(batchId: string): Promise<BatchRecord> {
  return apiFetch<BatchRecord>(`/api/v1/export-batches/${batchId}/retry`, { method: 'POST' })
}

export function batchZipUrl(batchId: string): string {
  return `/api/v1/export-batches/${batchId}/download`
}


// ── 点子王选题（ticket 13） ──

export interface TopicGeneratePayload {
  store_or_product?: string | null
  target_audience?: string | null
  focus?: string | null
  extra_notes?: string | null
  count?: number | null
}

export interface TopicUpdatePayload {
  title?: string | null
  angle?: string | null
  hook?: string | null
  suggested_category?: string | null
  material_hint?: string | null
  reason?: string | null
}

export function generateTopics(
  projectId: string,
  payload: TopicGeneratePayload,
): Promise<{ topics: Topic[] }> {
  return apiFetch<{ topics: Topic[] }>(`/api/v1/projects/${projectId}/topics/generate`, {
    method: 'POST',
    body: JSON.stringify(payload),
  })
}

export function updateTopic(topicId: string, payload: TopicUpdatePayload): Promise<Topic> {
  return apiFetch<Topic>(`/api/v1/topics/${topicId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}

export function adoptTopic(topicId: string): Promise<Topic> {
  return apiFetch<Topic>(`/api/v1/topics/${topicId}/adopt`, { method: 'POST' })
}

export function unadoptTopic(topicId: string): Promise<Topic> {
  return apiFetch<Topic>(`/api/v1/topics/${topicId}/adopt`, { method: 'DELETE' })
}


// ── 宣发（半自动，ticket 14） ──

export type DistributionPlatform = 'douyin' | 'xiaohongshu' | 'shipinhao'

export interface DistributionPost {
  id: string
  export_id: string
  platform: DistributionPlatform
  title: string
  body: string
  hashtags: string[]
  cover_suggestion: string | null
  schedule_suggestion: string | null
  status: 'pending' | 'published' | 'failed'
  published_url: string | null
  failure_reason: string | null
  generated_at: string
  published_at: string | null
  updated_at: string
}

export const PLATFORM_LABELS: Record<string, string> = {
  douyin: '抖音',
  xiaohongshu: '小红书',
  shipinhao: '视频号',
}

export const DISTRIBUTION_STATUS_LABELS: Record<string, string> = {
  pending: '待发布',
  published: '已发布',
  failed: '失败',
}

export function generateDistribution(exportId: string): Promise<{ posts: DistributionPost[] }> {
  return apiFetch<{ posts: DistributionPost[] }>(
    `/api/v1/exports/${exportId}/distribution/generate`,
    { method: 'POST' },
  )
}

export function fetchDistribution(exportId: string): Promise<DistributionPost[]> {
  return apiFetch<DistributionPost[]>(`/api/v1/exports/${exportId}/distribution`)
}

export function updateDistributionPost(
  postId: string,
  payload: { status: string; published_url?: string | null; failure_reason?: string | null },
): Promise<DistributionPost> {
  return apiFetch<DistributionPost>(`/api/v1/distribution-posts/${postId}`, {
    method: 'PATCH',
    body: JSON.stringify(payload),
  })
}
