-- AI-Videos v1 初始表结构（PostgreSQL 16+）
-- 用法：psql "$AI_VIDEOS_DATABASE_URL" -f app/scripts/sql/001_init_schema.sql
-- 幂等：可重复执行。

CREATE TABLE IF NOT EXISTS projects (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    content_category text
        CHECK (content_category IN ('知识科普', '店面宣传', '日常活动展示', '顾客体验')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS source_clips (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    original_filename text NOT NULL,
    file_path text,                       -- 下游统一使用的文件（打码版，或标注不打码的原件）
    original_path text,                   -- 需要打码的素材在打码成功前暂存未打码副本；成功后置空并删除
    duration_seconds numeric(10, 3),
    width integer,
    height integer,
    needs_masking boolean NOT NULL DEFAULT true,
    status text NOT NULL DEFAULT 'uploaded'
        CHECK (status IN ('uploaded', 'masking_pending', 'masking', 'ready', 'masking_failed')),
    failure_reason text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_source_clips_project_id ON source_clips(project_id);

-- 后台任务队列（PostgreSQL 任务表 + worker）
CREATE TABLE IF NOT EXISTS jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('mask', 'analyze', 'generate_drafts', 'export', 'batch_export')),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    progress smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    attempts integer NOT NULL DEFAULT 0,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    result jsonb,
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_project_id ON jobs(project_id);

-- 视频分析：字幕行（ASR 带时间戳）
CREATE TABLE IF NOT EXISTS transcript_lines (
    id bigserial PRIMARY KEY,
    clip_id uuid NOT NULL REFERENCES source_clips(id) ON DELETE CASCADE,
    line_index integer NOT NULL,
    start_seconds numeric(10, 3) NOT NULL,
    end_seconds numeric(10, 3) NOT NULL,
    text text NOT NULL,
    UNIQUE (clip_id, line_index)
);

-- 视频分析：镜头切分
CREATE TABLE IF NOT EXISTS clip_shots (
    id bigserial PRIMARY KEY,
    clip_id uuid NOT NULL REFERENCES source_clips(id) ON DELETE CASCADE,
    shot_index integer NOT NULL,
    start_seconds numeric(10, 3) NOT NULL,
    end_seconds numeric(10, 3) NOT NULL,
    UNIQUE (clip_id, shot_index)
);

-- 视频分析：静音 / 气口区间
CREATE TABLE IF NOT EXISTS clip_silences (
    id bigserial PRIMARY KEY,
    clip_id uuid NOT NULL REFERENCES source_clips(id) ON DELETE CASCADE,
    start_seconds numeric(10, 3) NOT NULL,
    end_seconds numeric(10, 3) NOT NULL
);

-- 视频分析：高光评分结果
CREATE TABLE IF NOT EXISTS clip_highlights (
    id bigserial PRIMARY KEY,
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    clip_id uuid NOT NULL REFERENCES source_clips(id) ON DELETE CASCADE,
    start_seconds numeric(10, 3) NOT NULL,
    end_seconds numeric(10, 3) NOT NULL,
    score numeric(6, 3) NOT NULL DEFAULT 0,
    reason text,
    source text NOT NULL DEFAULT 'llm' CHECK (source IN ('llm', 'heuristic')),
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_clip_highlights_clip_id ON clip_highlights(clip_id);

-- 剪辑草稿
CREATE TABLE IF NOT EXISTS drafts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title text,
    target_duration_seconds integer NOT NULL CHECK (target_duration_seconds IN (15, 30, 60)),
    content_category text
        CHECK (content_category IN ('知识科普', '店面宣传', '日常活动展示', '顾客体验')),
    category_source text NOT NULL DEFAULT 'llm' CHECK (category_source IN ('llm', 'manual', 'fallback')),
    includes_disclaimer boolean NOT NULL DEFAULT false,
    compliance_acknowledged_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_drafts_project_id ON drafts(project_id);

CREATE TABLE IF NOT EXISTS draft_segments (
    id bigserial PRIMARY KEY,
    draft_id uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    clip_id uuid NOT NULL REFERENCES source_clips(id),
    order_index integer NOT NULL,
    source_start_seconds numeric(10, 3) NOT NULL,
    source_end_seconds numeric(10, 3) NOT NULL,
    UNIQUE (draft_id, order_index)
);

CREATE TABLE IF NOT EXISTS draft_subtitles (
    id bigserial PRIMARY KEY,
    draft_id uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    order_index integer NOT NULL,
    start_seconds numeric(10, 3) NOT NULL,
    end_seconds numeric(10, 3) NOT NULL,
    text text NOT NULL,
    UNIQUE (draft_id, order_index)
);

-- 导出
CREATE TABLE IF NOT EXISTS export_batches (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    zip_path text,
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

CREATE TABLE IF NOT EXISTS exports (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    draft_id uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    batch_id uuid REFERENCES export_batches(id) ON DELETE SET NULL,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    progress smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    output_path text,
    error_message text,
    created_at timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);
CREATE INDEX IF NOT EXISTS idx_exports_draft_id ON exports(draft_id);

-- 大模型路由（单行表，id 固定为 1；默认：通义千问主力 / 豆包备选）
CREATE TABLE IF NOT EXISTS llm_routing (
    id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    primary_provider text NOT NULL CHECK (primary_provider IN ('qwen', 'doubao')),
    backup_provider text NOT NULL CHECK (backup_provider IN ('qwen', 'doubao')),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (primary_provider <> backup_provider)
);

-- 模型调用记录（数据飞轮原料）：每次尝试（含失败、重试、切备、兜底）一行
CREATE TABLE IF NOT EXISTS llm_call_logs (
    id bigserial PRIMARY KEY,
    request_id text,
    project_id uuid REFERENCES projects(id) ON DELETE SET NULL,
    capability text NOT NULL,                -- highlight / classify / test / ...
    provider text NOT NULL,                  -- qwen / doubao / heuristic / ...
    model text NOT NULL,
    role text NOT NULL CHECK (role IN ('primary', 'backup', 'fallback')),
    attempt integer NOT NULL DEFAULT 1,
    success boolean NOT NULL,
    error_type text,
    error_message text,
    prompt_tokens integer,
    completion_tokens integer,
    total_tokens integer,
    latency_ms integer,
    timeout_ms integer,
    request_payload jsonb,
    response_payload jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_llm_call_logs_created_at ON llm_call_logs(created_at);
CREATE INDEX IF NOT EXISTS idx_llm_call_logs_capability ON llm_call_logs(capability);
CREATE INDEX IF NOT EXISTS idx_llm_call_logs_provider ON llm_call_logs(provider);
CREATE INDEX IF NOT EXISTS idx_llm_call_logs_success ON llm_call_logs(success);
