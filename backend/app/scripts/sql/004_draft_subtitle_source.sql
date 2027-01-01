-- 草稿字幕来源血缘（ticket 08）
-- 选段增删 / 排序 / 调整起止点后重建字幕时间轴时，按 (source_clip_id, source_line_index)
-- 保留人工编辑过的字幕文本，并记录字幕在源素材时间轴上的裁剪区间。
ALTER TABLE draft_subtitles
    ADD COLUMN IF NOT EXISTS source_clip_id uuid REFERENCES source_clips(id) ON DELETE SET NULL,
    ADD COLUMN IF NOT EXISTS source_line_index integer,
    ADD COLUMN IF NOT EXISTS source_start_seconds numeric(10, 3),
    ADD COLUMN IF NOT EXISTS source_end_seconds numeric(10, 3);
