# 05: 大模型工厂与模型控制台

**What to build:** core 下的大模型工厂：统一调用端口（能力名、提示词、输入摘要、期望 JSON 结构、超时与重试配置）；通义千问 VL（主力）与豆包视觉大模型（备选）的 OpenAI 兼容适配器，base_url / api_key / model 可配置；三层兜底（主力超时或异常重试 2 次 → 备模型 1 次 → 默认兜底固定内容）；模型路由持久化（默认通义千问主力、豆包备选）并支持动态切换、热生效；模型控制台 4 个 API（查询模型列表、查询路由、切换路由、测试生成）与前端模型控制台页面；`llm_call_logs` 表记录每次尝试的完整信息（含 request/response 原文）；统一日志记录模型调用链路。

**Blocked by:** 01

**Status:** ready-for-agent

- [ ] 适配器按 OpenAI 兼容 Chat Completions 协议解析响应，记录 prompt / completion / total tokens
- [ ] 三层兜底：主力失败（超时 / 5xx / 429 / 非法 JSON / 结构校验失败）重试 2 次 → 备模型执行 1 次 → 默认兜底固定内容；每次尝试各写一行调用记录（role、attempt、success、错误、tokens、耗时、超时配置、请求 / 响应原文）
- [ ] 路由默认 qwen → doubao；`GET providers`、`GET routing`、`PUT routing`、`POST test` 可用；`PUT` 持久化且无需重启即生效；不返回 API key 明文
- [ ] 前端模型控制台可查看主备模型、切换路由、发起测试生成并展示结果、耗时与实际降级链路
- [ ] 使用 mock HTTP 的适配器契约测试与 API 集成测试通过；统一日志包含调用链路信息
