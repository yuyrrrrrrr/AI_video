-- AI-Videos agent 业务表（ticket 12）：选题 / 口播脚本 / 宣发记录
-- 幂等：全部使用 IF NOT EXISTS；不改动 001 / 002。

-- 点子王产出选题：挂在项目下；adopted_at 非空表示被采用（同一项目同一时间只采用一条）
CREATE TABLE IF NOT EXISTS topics (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title text NOT NULL,
    angle text,
    hook text,
    suggested_category text
        CHECK (suggested_category IN ('知识科普', '店面宣传', '日常活动展示', '顾客体验')),
    material_hint text,
    reason text,
    adopted_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_topics_project_id ON topics(project_id);

-- 编导口播脚本：content 全文可编辑；topic_id 关联选题（选题删除时置空）
CREATE TABLE IF NOT EXISTS scripts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    project_id uuid NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    topic_id uuid REFERENCES topics(id) ON DELETE SET NULL,
    content text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS idx_scripts_project_id ON scripts(project_id);

-- 宣发记录：每条成片每个平台一条（唯一约束），承载发布物料与发布状态
CREATE TABLE IF NOT EXISTS distribution_posts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    export_id uuid NOT NULL REFERENCES exports(id) ON DELETE CASCADE,
    platform text NOT NULL CHECK (platform IN ('douyin', 'xiaohongshu', 'shipinhao')),
    title text,
    body text,
    hashtags jsonb NOT NULL DEFAULT '[]'::jsonb,
    cover_suggestion text,
    schedule_suggestion text,
    status text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'published', 'failed')),
    published_url text,
    failure_reason text,
    generated_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (export_id, platform)
);
CREATE INDEX IF NOT EXISTS idx_distribution_posts_export_id ON distribution_posts(export_id);
