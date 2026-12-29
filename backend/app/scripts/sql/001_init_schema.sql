-- AI-Videos v1 初始表结构（PostgreSQL 16+）
-- 由 app/scripts/migrate.py 按编号顺序执行并记录到 schema_migrations；也可手工 psql 执行。

CREATE TABLE IF NOT EXISTS projects (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    name text NOT NULL,
    content_category text
        CHECK (content_category IN ('知识科普', '店面宣传', '日常活动展示', '顾客体验')),
    -- 未聚合分类前为 NULL；有分类时必填来源
    content_category_source text
        CHECK (content_category_source IN ('llm', 'fallback', 'manual')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (content_category IS NULL OR content_category_source IS NOT NULL)
);

CREATE TABLE IF NOT EXISTS source_clips (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    original_filename text NOT NULL,
    file_path text,                       -- 下游统一使用的文件（H.264 工作副本 / 打码版）
    original_path text,                   -- 仅不需要打码时保留的上传原件；需要打码的临时原件成功后删除
    duration_seconds numeric(10, 3),
    width integer,                        -- 已按旋转元数据归一化后的显示宽高
    height integer,
    rotation_degrees integer NOT NULL DEFAULT 0,
    needs_masking boolean NOT NULL DEFAULT true,
    -- uploaded → processing（transcode / mask 任务）→ ready；失败为 failed（failure_reason 写明阶段）
    status text NOT NULL DEFAULT 'uploaded'
        CHECK (status IN ('uploaded', 'processing', 'ready', 'failed')),
    failure_reason text,
    -- 视频分析逐条素材产出：内容分类与来源；未分析为 NULL
    content_category text
        CHECK (content_category IN ('知识科普', '店面宣传', '日常活动展示', '顾客体验')),
    content_category_source text
        CHECK (content_category_source IN ('llm', 'fallback', 'manual')),
    -- 分析状态落点（也可结合 jobs(project_id, kind, status) 查询）
    analysis_status text NOT NULL DEFAULT 'idle'
        CHECK (analysis_status IN ('idle', 'pending', 'running', 'succeeded', 'failed')),
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (content_category IS NULL OR content_category_source IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_source_clips_project_id ON source_clips(project_id);

-- 后台任务的业务进度记录（pending / running / succeeded / failed）
CREATE TABLE IF NOT EXISTS jobs (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid REFERENCES projects(id) ON DELETE CASCADE,
    kind text NOT NULL CHECK (kind IN ('transcode', 'mask', 'analyze', 'generate_drafts', 'export', 'batch_export')),
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'succeeded', 'failed')),
    priority smallint NOT NULL DEFAULT 0,
    dedupe_key text,                      -- 幂等键：同素材重复分析 / 同草稿重复导出
    progress smallint NOT NULL DEFAULT 0 CHECK (progress BETWEEN 0 AND 100),
    attempts integer NOT NULL DEFAULT 0,
    payload jsonb NOT NULL DEFAULT '{}'::jsonb,
    result jsonb,
    error_message text,
    heartbeat_at timestamptz,
    lease_expires_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    started_at timestamptz,
    finished_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status);
CREATE INDEX IF NOT EXISTS idx_jobs_project_id ON jobs(project_id);
CREATE INDEX IF NOT EXISTS idx_jobs_project_kind_status ON jobs(project_id, kind, status);
CREATE UNIQUE INDEX IF NOT EXISTS uq_jobs_active_dedupe
    ON jobs(dedupe_key)
    WHERE dedupe_key IS NOT NULL AND status IN ('pending', 'running');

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

-- 视频分析：静音 / 气口区间（动态响度阈值检测结果）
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
    category_source text CHECK (category_source IN ('llm', 'manual', 'fallback')),
    includes_disclaimer boolean NOT NULL DEFAULT false,
    compliance_acknowledged_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now(),
    CHECK (content_category IS NULL OR category_source IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS idx_drafts_project_id ON drafts(project_id);

-- 选段排序调整在事务内可能暂时撞唯一键：约束设为可延迟到提交时检查
-- 注意：删除被草稿引用的素材由业务层拦截；数据库层保留 CASCADE 保证项目级联删除可靠
CREATE TABLE IF NOT EXISTS draft_segments (
    id bigserial PRIMARY KEY,
    draft_id uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    clip_id uuid NOT NULL REFERENCES source_clips(id) ON DELETE CASCADE,
    order_index integer NOT NULL,
    source_start_seconds numeric(10, 3) NOT NULL,
    source_end_seconds numeric(10, 3) NOT NULL,
    CONSTRAINT uq_draft_segments_order UNIQUE (draft_id, order_index) DEFERRABLE INITIALLY DEFERRED
);

CREATE TABLE IF NOT EXISTS draft_subtitles (
    id bigserial PRIMARY KEY,
    draft_id uuid NOT NULL REFERENCES drafts(id) ON DELETE CASCADE,
    order_index integer NOT NULL,
    start_seconds numeric(10, 3) NOT NULL,
    end_seconds numeric(10, 3) NOT NULL,
    text text NOT NULL,
    CONSTRAINT uq_draft_subtitles_order UNIQUE (draft_id, order_index) DEFERRABLE INITIALLY DEFERRED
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

-- 大模型路由（单行表，id 固定为 1）；供应商合法性由应用层模型注册表校验，且应用层保证 primary <> backup
CREATE TABLE IF NOT EXISTS llm_routing (
    id smallint PRIMARY KEY DEFAULT 1 CHECK (id = 1),
    primary_provider text NOT NULL,
    backup_provider text NOT NULL,
    updated_at timestamptz NOT NULL DEFAULT now()
);

-- 模型调用记录（数据飞轮原料）：每次尝试（含失败、重试、修复、切备、兜底）一行
-- request_payload 只存提示词摘要 + 关键帧引用 / 哈希，不存 base64 原图
CREATE TABLE IF NOT EXISTS llm_call_logs (
    id bigserial PRIMARY KEY,
    request_id text,
    project_id uuid REFERENCES projects(id) ON DELETE SET NULL,
    capability text NOT NULL,                -- highlight / classify / test / ...
    prompt_version text NOT NULL DEFAULT 'v1',
    provider text NOT NULL,                  -- qwen / doubao / heuristic / ...
    model text NOT NULL,
    role text NOT NULL CHECK (role IN ('primary', 'backup', 'fallback')),
    attempt integer NOT NULL DEFAULT 1,
    -- 区分传输重试与校验修复（两者不共用计数语义）
    attempt_kind text NOT NULL DEFAULT 'initial'
        CHECK (attempt_kind IN ('initial', 'transport_retry', 'validation_repair', 'backup', 'fallback')),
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
