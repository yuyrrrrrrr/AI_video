# 14: 宣发 agent（半自动）

**What to build:** 宣发 agent（`backend/app/agents/distribution/`，五文件约定见 12）：同步 API `POST /api/v1/exports/{id}/distribution/generate`，针对导出成功的成片一次为 `douyin`（抖音）/ `xiaohongshu`（小红书）/ `shipinhao`（视频号）三个固定平台生成发布物料（`title` / `body` / `hashtags` / `cover_suggestion` / `schedule_suggestion`），写入 `distribution_posts`（每成片每平台一条，唯一约束 `(export_id, platform)`）；大模型能力 `distribution.copy`；可重复生成：按 `(export_id, platform)` 覆盖物料字段并将 `status` 重置为 `pending`、清空 `published_url` 与 `failure_reason`，记录行保留。API：`GET /api/v1/exports/{id}/distribution`、`PATCH /api/v1/distribution-posts/{id}`（标记 `published` 可填 `published_url` 并记录 `published_at`；标记 `failed` 可填 `failure_reason`；可回退重新标记）。前端导出列表每条成片新增「宣发生成」按钮与三平台物料卡片（复制文案、标记已发布 / 失败）。预留发布适配器端口（v2 真实自动发布），v1 不接平台 API。

**Blocked by:** 10, 12

**Status:** ready-for-agent

- [ ] `app/agents/distribution/` 五文件齐全且 graph 可编译；生成接口为三平台各产出一条记录，物料字段完整（`hashtags` 为列表）
- [ ] 唯一约束 `(export_id, platform)` 生效；仅导出成功的成片可生成（未成功返回明确业务错误）
- [ ] 重新生成覆盖物料并重置状态为 `pending`、清空 `published_url` / `failure_reason`，记录行保留
- [ ] `PATCH` 状态流转 `pending → published`（带 `published_url`、`published_at`）/ `failed`（带 `failure_reason`）与回退可用；非法状态值被拒绝
- [ ] HTTP API 集成测试（fake 大模型适配器）覆盖生成 / 重新生成 / 状态回填 / 非法输入；前端 `pnpm typecheck` 与 `pnpm build` 通过，宣发卡片可用
