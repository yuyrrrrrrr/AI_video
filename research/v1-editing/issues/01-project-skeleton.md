# 01: 项目基础框架与运行基建

**What to build:** 可一键启动的前后端项目骨架：Docker Compose 启动 PostgreSQL + 后端 + 前端；后端基于 pydantic-settings 的环境变量配置、统一 JSON 结构化日志与请求 ID、统一异常响应格式；React + TypeScript 前端骨架（项目 / 模型控制台占位页，显示后端健康状态）；健康检查接口；后端目录细分（api / core / service / db / models / mcp / scripts / tests，大模型工厂位于 core 下）；数据库建表脚本。

**Blocked by:** None (can start immediately)

**Status:** done

- [x] `docker compose config` 通过，db / backend / frontend 可启动
- [x] 后端配置全部来自 `AI_VIDEOS_` 前缀环境变量 / `.env`，默认模型路由：通义千问（主力）→ 豆包（备选），默认 base_url 与模型名已填
- [x] `GET /api/v1/health` 返回 `status / app / environment`，响应带 `X-Request-ID`
- [x] 统一错误响应 `{ error: { code, message, details, request_id } }`；未捕获异常返回 `internal_error` 且不泄露内部细节
- [x] 前端 `pnpm typecheck` 与 `pnpm build` 通过，页面显示后端健康状态
- [x] 后端测试通过（health / 请求 ID / 配置 / 异常处理）
- [x] 目录细分完成：api、core（含 llmfactory）、service、db、models、mcp、scripts（含 sql 建表脚本）、tests
