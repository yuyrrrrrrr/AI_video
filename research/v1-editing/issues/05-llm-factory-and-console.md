# 05: 大模型工厂与模型控制台

**What to build:** core 下的大模型工厂：统一调用端口（能力名、提示词、prompt_version、输入摘要、期望 JSON 结构、超时与重试配置），能力名采用 `<agent>.<node>` 命名空间（`analysis.highlight` / `analysis.classify` / `director.script` / `ideation.topics` / `distribution.copy`，测试能力保持 `test`），结构化输出用 `response_format: {"type": "json_object"}` + 提示词内嵌 JSON schema；通义千问 VL（主力）与豆包视觉大模型（备选）的 OpenAI 兼容适配器，base_url / api_key / model 可配置；两层失败语义 + 三层兜底：传输层错误（超时 / 连接 / 429 / 5xx）指数退避 + jitter 重试最多 2 次，校验层错误（非法 JSON / schema 不符）回喂校验错误修复 1 次，主力仍失败 → 备模型执行 1 次 → 默认兜底固定内容；模型路由持久化（默认通义千问主力、豆包备选）并支持动态切换、热生效（表结构不写死供应商白名单）；模型控制台 4 个 API 与前端页面；`llm_call_logs` 记录每次尝试（含 prompt_version、token、request 摘要 / 关键帧引用与哈希、response 原文）；提供 agent 节点可用的调用形态（结构化输出 + 兜底，见 12）；统一日志调用链与密钥脱敏。

**Blocked by:** 01

**Status:** done

- [x] 适配器按 OpenAI 兼容 Chat Completions 协议解析响应，记录 prompt / completion / total tokens 与 prompt_version
- [x] 传输层错误重试最多 2 次（指数退避 + jitter）；非法 JSON / schema 不符回喂修复 1 次；再失败切备模型 1 次；再失败兜底固定内容；每次尝试各写一行调用记录，并用 `attempt_kind`（initial / transport_retry / validation_repair / backup / fallback）区分尝试类型
- [x] `PUT routing` 在应用层校验供应商属于模型注册表且 `primary != backup`，非法请求返回明确业务错误
- [x] request_payload 只存提示摘要与关键帧引用 / 哈希，不存 base64 原图；response_payload 存模型原始输出
- [x] 路由默认 qwen → doubao；`GET providers`、`GET routing`、`PUT routing`、`POST test` 可用；`PUT` 持久化且无需重启即生效；不返回 API key 明文；`llm_call_logs.prompt_version` 有值
- [x] `llm_call_logs.capability` 支持 `<agent>.<node>` 命名空间（`analysis.highlight` / `analysis.classify` / `director.script` / `ideation.topics` / `distribution.copy`），测试能力为 `test`
- [x] 前端模型控制台可查看主备模型、切换路由、发起测试生成并展示结果、耗时与实际降级链路
- [x] 使用 mock HTTP 的适配器契约测试与 API 集成测试通过；日志脱敏测试通过；统一日志包含调用链路信息
