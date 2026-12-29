# AI-Videos

面向非专业剪辑人员的视频宣发 Agent。v1 聚焦视频剪辑辅助：导入门店实拍的原始素材 → 人工标注是否肖像打码 → 自动打码与视频分析 → 生成剪辑草稿 → 人工微调 → 合规审查 → 导出 9:16 成片（支持批量 zip 导出）。

- 需求规格：[`research/v1-editing/spec.md`](research/v1-editing/spec.md)
- 领域术语：[`GLOSSARY.md`](GLOSSARY.md)
- 关键决策：[`docs/adr/`](docs/adr/)
- Agent 配置：[`AGENTS.md`](AGENTS.md) / [`docs/agents/`](docs/agents/)

## 技术栈

- 后端：Python 3.12 + FastAPI + pydantic-settings（PostgreSQL 存储，ffmpeg 处理视频）
- 前端：React + TypeScript + Vite
- 运行方式：本机分别启动后端（uvicorn）与前端（Vite），仅 PostgreSQL 由 Docker Compose 提供（`docker-compose.yml` 只保留 `db` 服务；前后端 Dockerfile 保留作后续可选容器化）

## 目录结构

```
backend/                FastAPI 后端
  app/
    main.py             应用工厂、请求 ID 中间件、路由注册
    config.py           pydantic-settings 环境变量配置（前缀 AI_VIDEOS_，自动定位仓库根目录 .env）
    api/                HTTP 接口
    core/               统一日志（JSON 结构化 + 密钥脱敏）、统一异常处理
      llmfactory/       大模型工厂（供应商适配器、主备路由、两层失败语义 + 三层兜底、调用记录）
    service/            应用服务层（业务用例编排）
    db/                 数据库访问层（引擎、会话、迁移）
    models/             数据模型（ORM 实体与数据结构）
    mcp/                MCP 集成入口（预留）
    scripts/            初始化脚本（sql/ 建表脚本、migrate.py 迁移器）
    tests/              pytest 测试
frontend/               React + TypeScript 前端（Vite）
research/               需求 spec、tickets 与技术调研
docs/                   领域文档与 ADR
docker-compose.yml      仅启动 PostgreSQL（ai_videos / ai_videos，宿主机端口 5444 → 容器 5432）
.env.example            环境变量示例
```

## 快速开始

### 1. 配置环境变量

```bash
cp .env.example .env
# 按需填写模型供应商 API key 等；.env 在仓库根目录，后端会自动读取
```

### 2. 启动 PostgreSQL（唯一需要 Docker 的服务）

```bash
docker compose up -d db
```

### 3. 启动后端

```bash
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"   # Windows Git Bash
.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m app.scripts.migrate        # 执行 sql/ 迁移（幂等）
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 7777
```

- 存活探针 liveness：http://127.0.0.1:7777/api/v1/health
- 就绪探针 readiness（检查 PostgreSQL + 迁移版本）：http://127.0.0.1:7777/api/v1/ready
- 接口文档：http://127.0.0.1:7777/docs

### 4. 启动前端

```bash
cd frontend
pnpm install
pnpm dev        # http://127.0.0.1:5173，/api 代理到 127.0.0.1:7777
pnpm typecheck
pnpm build
```

打开 http://127.0.0.1:5173 可看到框架 MVP：概览页显示后端进程（liveness）、数据库就绪（readiness）与 v1 处理链路；路由为 `/`、`/projects`、`/llm-console`（刷新保持当前页）；项目、模型控制台为占位页面。前端与后端均默认只绑定本机。

> Windows 控制台如遇中文日志编码问题，可设置 `PYTHONUTF8=1` 后再启动（代码里也会尝试把 stdout 切到 UTF-8）。

## 当前进度

- [x] ticket 01：项目骨架（FastAPI + pydantic-settings + 统一日志 / 异常 + 日志脱敏 + 迁移器 + React/TS 骨架 + 仅数据库的 Docker Compose）
- [ ] 项目与素材管理、肖像打码、视频分析、大模型工厂、剪辑草稿、合规审查、导出（见 `research/v1-editing/issues/`）
