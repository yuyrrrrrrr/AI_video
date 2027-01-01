# 12: Agent 公共约定与 agent 业务表

**What to build:** 引入 `langgraph` 依赖；建立 `backend/app/agents/` 包与五文件约定（每个 agent 恰好 `state.py` / `nodes.py` / `prompts.py` / `utils.py` / `graph.py`，见 ADR-0002）；`app/agents/common.py` 放 `AgentType` 枚举（`ANALYSIS` / `DIRECTOR` / `IDEATION` / `DISTRIBUTION`，值为 slug `analysis` / `director` / `ideation` / `distribution`）与能力名常量（`<agent>.<node>`：`analysis.highlight` / `analysis.classify` / `director.script` / `ideation.topics` / `distribution.copy`）；约定 agent 节点经大模型工厂发起调用（结构化输出 + 兜底、写 `llm_call_logs` 含命名空间能力名与 `prompt_version`，不引入 LangChain 的 LLM 封装）；约定 `prompts.py` 的 prompt_version 声明方式；新增迁移 `003_agent_tables.sql`（不改 001 / 002）建立三张业务表（结构见 spec「点子王与选题」「剪辑草稿与微调」「宣发」）：
- `topics`：`id` / `project_id`（FK→projects CASCADE）/ `title` / `angle` / `hook` / `suggested_category`（CHECK 四类）/ `material_hint` / `reason` / `adopted_at`（NULL=未采用）/ `created_at`
- `scripts`：`id` / `project_id`（FK→projects CASCADE）/ `topic_id`（FK→topics SET NULL，可空）/ `content` / `created_at` / `updated_at`
- `distribution_posts`：`id` / `export_id`（FK→exports CASCADE）/ `platform`（CHECK `douyin` / `xiaohongshu` / `shipinhao`）/ `title` / `body` / `hashtags`（jsonb）/ `cover_suggestion` / `schedule_suggestion` / `status`（默认 `pending`，CHECK `pending` / `published` / `failed`）/ `published_url` / `failure_reason` / `generated_at` / `published_at` / `updated_at` / UNIQUE `(export_id, platform)`

**Blocked by:** 05

**Status:** ready-for-agent

- [ ] `langgraph` 依赖加入 `pyproject.toml`；`backend/app/agents/` 包与 `common.py`（`AgentType` 与能力名常量）存在
- [ ] 大模型工厂提供 agent 节点可用的调用形态：结构化输出、`capability` 写入命名空间能力名、`prompt_version` 有值、三层兜底与调用记录保持生效
- [ ] 迁移 `003_agent_tables.sql` 幂等可执行并被迁移器记录到 `schema_migrations`：`topics` / `scripts` / `distribution_posts` 三张表含外键、CHECK 与唯一约束 `(export_id, platform)`
- [ ] 四个 agent 子包的五文件约定写入仓库文档（ADR-0002 已记录），后续 agent 按此落地
- [ ] 测试：迁移测试覆盖 003 表结构与约束；`llm_call_logs` 中能力命名空间与 `prompt_version` 的断言通过
