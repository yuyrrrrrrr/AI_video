# 四个 agent 用 LangGraph 编排，大模型调用统一走大模型工厂

后端按职责划分为四个独立 agent，目录格式沿用参考实现（每个 agent 一个子包：`state.py` / `nodes.py` / `prompts.py` / `utils.py` / `graph.py`）：

- **视频分析 agent**（`analysis`）：一次 graph run 对应一条 ready 素材，线性 8 节点链覆盖本地分析（转写、镜头、静音）与大模型节点（高光评分、内容分类）。
- **编导 agent**（`director`）：文案节点（无选题只校对字幕；有选题生成并落库**口播脚本**）+ 编排节点（确定性算法生成**剪辑草稿**）。
- **点子王 agent**（`ideation`）：基于用户输入与项目素材分析结果生成**选题**，同步 API 触发。
- **宣发 agent**（`distribution`）：为导出成功的**成片**生成抖音 / 小红书 / 视频号三平台**发布物料**并管理**宣发记录**（半自动：人工发布后回填状态）。

## 决策

- **LangGraph 只做编排，不用 LangChain 的 LLM 封装**：状态流转与节点组合用 `StateGraph`；节点里的大模型调用必须经项目自己的大模型工厂端口，保留主备路由、两层失败语义 + 三层兜底、`llm_call_logs` 调用记录。
- **能力名按 `<agent>.<node>` 命名空间**：`analysis.highlight`、`analysis.classify`、`director.script`、`ideation.topics`、`distribution.copy`；测试能力保持 `test`；`prompt_version` 由各 agent 的 `prompts.py` 声明。
- **编排计算不进大模型**：选段拼接等受硬约束的组合问题由 `utils.py` 中的确定性算法完成，可复现、可断言；大模型只做创作与判断（高光、分类、文案与脚本、选题、宣发物料）。
- **触发方式**：批处理型由 `jobs` 驱动（`analyze` → 视频分析，`generate_drafts` → 编导），失败重试为整个 graph 重跑；交互型走同步 API（点子王、脚本单独生成、宣发物料）。v1 不设总控 agent，agent 间通过持久化业务数据（选题 → 草稿 / 脚本 → 成片 → 宣发记录）松耦合衔接。
- **结果写业务表**：各 agent 的 `save` 节点写各自业务表（分析结果表、草稿表、`topics`、`scripts`、`distribution_posts`），不设通用 agent 运行表；运行状态由 `jobs` 跟踪。新增一个迁移 `003_agent_tables.sql` 建立 `topics` / `scripts` / `distribution_posts`。

## Considered Options

- **照搬参考实现用 LangChain 的结构化 LLM 封装**：会绕过已定的三层兜底、主备路由与 `llm_call_logs`，与 ticket 05 的契约冲突，不可接受。
- **不用 LangGraph，手写 service 函数编排**：状态流转、节点复用与失败定位都更笨重，且与参考实现的目录约定不一致。
- **总控 agent 把四个 agent 串成自动流水线**：v1 的核心是人在环里微调（选题、脚本、选段、字幕都需要人工介入），总控 agent 留待 v2 在现有 agent 之上追加 `orchestrator`。
- **视频分析只让大模型节点进 graph、本地分析留在 graph 外**：一次分析的中间结果与失败定位会被拆到两处；本地能力仍以端口 / 工具函数形式存在于节点内，测试仍可替换 fake 适配器。

## Consequences

- 后端新增 `langgraph` 依赖；`app/agents/` 成为与 `core/llmfactory` 并列的一层，依赖方向为 agents → llmfactory / 端口适配器。
- 大模型工厂需要提供 agent 节点可用的调用形态（结构化输出、兜底值由节点/工厂约定），并统一写 `llm_call_logs`（含命名空间能力名与 `prompt_version`）。
- 参考实现 `edu_agent_learn/backend/agents/resume` 中把领域数据直接塞进 State 的写法不照搬：State 只承载本次 graph run 的上下文与中间结果，最终结果落业务表。
- v1 范围因点子王与半自动宣发扩展；真实平台自动发布、视频生成 API、RAG、联网热点仍属 v2，分别以发布适配器端口、文案来源扩展位、点子王工具节点预留。
