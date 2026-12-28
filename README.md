# AI-Videos

面向非专业剪辑人员的视频宣发 Agent。v1 聚焦视频剪辑辅助：导入门店实拍的原始素材 → 人工标注是否肖像打码 → 自动打码与视频分析 → 生成剪辑草稿 → 人工微调 → 合规审查 → 导出 9:16 成片（支持批量 zip 导出）。

- 需求规格：[`research/v1-editing/spec.md`](research/v1-editing/spec.md)
- 领域术语：[`GLOSSARY.md`](GLOSSARY.md)
- 关键决策：[`docs/adr/`](docs/adr/)
- Agent 配置：[`AGENTS.md`](AGENTS.md) / [`docs/agents/`](docs/agents/)

## 技术栈

- 后端：Python 3.12 + FastAPI + pydantic-settings（PostgreSQL 存储，ffmpeg 处理视频）
- 前端：React + TypeScript + Vite
- 部署：Docker Compose（PostgreSQL + 后端 + 前端）

## 目录结构

```
backend/                FastAPI 后端
  app/
    main.py             应用工厂、请求 ID 中间件、路由注册
    config.py           pydantic-settings 环境变量配置（前缀 AI_VIDEOS_）
    api/                HTTP 接口
    core/               统一日志（JSON 结构化）、统一异常处理
      llmfactory/       大模型工厂（供应商适配器、主备路由、三层兜底、调用记录）
    service/            应用服务层（业务用例编排）
    db/                 数据库访问层（引擎、会话、迁移）
    models/             数据模型（ORM 实体与数据结构）
    mcp/                MCP 集成入口（预留）
    scripts/            初始化脚本（sql/001_init_schema.sql 等建表脚本）
    tests/              pytest 测试
frontend/               React + TypeScript 前端（Vite）
research/               需求 spec、tickets 与技术调研
docs/                   领域文档与 ADR
docker-compose.yml      一键启动 PostgreSQL + 后端 + 前端
.env.example            环境变量示例
```

## 快速开始

### 1. 配置环境变量

```bash
cp .env.example .env
# 按需填写数据库、模型供应商 API key 等
```

### 2. Docker Compose 一键启动

```bash
docker compose up --build
```

- 前端：http://localhost:8080
- 后端健康检查：http://localhost:8000/api/v1/health
- 接口文档：http://localhost:8000/docs
- PostgreSQL：localhost:5432（ai_videos / ai_videos）

### 3. 本地开发

后端：

```bash
cd backend
python -m venv .venv
.venv/Scripts/python.exe -m pip install -e ".[dev]"   # Windows Git Bash
.venv/Scripts/python.exe -m pytest
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --port 8000
```

前端：

```bash
cd frontend
pnpm install
pnpm dev        # http://localhost:5173，/api 代理到 localhost:8000
pnpm typecheck
pnpm build
```

## 当前进度

- [x] 项目骨架：FastAPI + pydantic-settings + 统一日志 / 异常 + React/TS 骨架 + Docker Compose
- [ ] 项目与素材管理、肖像打码、视频分析、大模型工厂、剪辑草稿、合规审查、导出

完整任务拆分见 `research/v1-editing/issues/`。
