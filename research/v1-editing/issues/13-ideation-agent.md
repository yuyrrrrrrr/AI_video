# 13: 点子王 agent（选题）

**What to build:** 点子王 agent（`backend/app/agents/ideation/`，五文件约定见 12）：同步 API `POST /api/v1/projects/{id}/topics/generate`，请求体字段均可选：`store_or_product`（门店 / 产品）、`target_audience`（目标人群）、`focus`（想推的方向）、`extra_notes`（补充说明）、`count`（默认 5，可配置）。项目已有素材分析结果时自动拼入上下文；尚未上传素材也可生成。大模型工厂能力 `ideation.topics`，产出写入 `topics` 表：`title`（选题标题）、`angle`（切入角度）、`hook`（开头钩子句）、`suggested_category`（建议内容分类，四类之一）、`material_hint`（匹配的素材 / 选段建议，可为空）、`reason`（为什么适合这家店）；兜底占位内容不落库并返回明确失败可重试。API：`GET /api/v1/projects/{id}/topics`、`PATCH /api/v1/topics/{id}`（编辑字段）、`POST /api/v1/topics/{id}/adopt`（采用新选题时自动清空同项目旧采用的 `adopted_at`）、`DELETE /api/v1/topics/{id}/adopt`（取消采用）。前端项目详情页选题面板：输入表单 → 生成 → 列表 → 编辑 / 采用（采用只标记选中状态，不自动触发编导）。v1 不联网抓热点、不接 RAG。

**Blocked by:** 12

**Status:** ready-for-agent

- [ ] `app/agents/ideation/` 五文件齐全且 graph 可编译；同步生成接口按请求字段与项目素材上下文产出选题并写入 `topics`
- [ ] 无素材项目也可生成；`suggested_category` 仅四类之一或为空；列表与编辑接口可用
- [ ] 采用互斥：采用新选题后同项目其余选题 `adopted_at` 清空；取消采用可用；重复采用幂等
- [ ] 大模型兜底占位内容不落库，接口返回明确失败且可重试
- [ ] HTTP API 集成测试（fake 大模型适配器）覆盖生成 / 编辑 / 采用 / 取消采用 / 兜底；前端 `pnpm typecheck` 与 `pnpm build` 通过，选题面板可用
