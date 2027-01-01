# AI-Videos

面向非专业剪辑人员的视频宣发 Agent。v1 包含视频剪辑辅助（导入门店实拍的原始素材 → 人工标注是否肖像打码 → 自动打码与视频分析 → 生成剪辑草稿 → 人工微调 → 合规审查 → 导出 9:16 成片，支持批量 zip 导出）、点子王选题策划与半自动宣发物料生成。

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
    agents/             后端四个 agent（analysis 视频分析 / director 编导 / ideation 点子王 / distribution 宣发），每个 agent 五文件：state / nodes / prompts / utils / graph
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
.venv/Scripts/python.exe -m app.worker                 # 另开终端：独立后台任务执行器（transcode / mask）
.venv/Scripts/python.exe -m uvicorn app.main:app --reload --host 127.0.0.1 --port 7777
```

- 需要本机可用的 `ffmpeg` / `ffprobe`（默认从 PATH 查找；可在 `.env` 用 `AI_VIDEOS_FFMPEG_PATH` / `AI_VIDEOS_FFPROBE_PATH` 指定绝对路径）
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

打开 http://127.0.0.1:5173 可看到页面：概览页显示后端进程（liveness）、数据库就绪（readiness）与 v1 处理链路；`/projects` 项目列表与新建 / 重命名 / 删除，`/projects/:id` 项目详情（多文件上传、逐条打码标注、转码 / 打码状态、就绪素材预览、删除 / 失败重试）；`/llm-console` 模型控制台（主备模型查看、动态切换、测试生成与降级链路）。前端与后端均默认只绑定本机。

> Windows 控制台如遇中文日志编码问题，可设置 `PYTHONUTF8=1` 后再启动（代码里也会尝试把 stdout 切到 UTF-8）。

## 当前进度

- [x] ticket 01：项目骨架（FastAPI + pydantic-settings + 统一日志 / 异常 + 日志脱敏 + 迁移器 + React/TS 骨架 + 仅数据库的 Docker Compose）
- [x] ticket 02：项目与原始素材管理（项目 CRUD；批量流式上传与格式 / 时长 / 数量 / 大小校验；rotation 归一化；导入临时目录与归档；transcode 任务与 `app.worker` 转码生成 H.264/AAC 工作副本；打码标注修改；失败重试；Range 预览；删除保护；前端项目列表与详情页）
- [x] ticket 03：肖像打码与后台任务（任务框架：SKIP LOCKED 领取 / lease + 心跳过期重领 / 进度 / 去重 / 优先级；YuNet ONNX 人脸检测 + 跨帧跟踪 + 框外扩 1.3 倍马赛克 + 覆盖率不足回退逐帧 / 失败；打码成功后删除未打码原件；独立 worker 支持并发 1–2）
- [x] ticket 04：本地视频分析能力（ASR 端口 FunASR / faster-whisper 适配器 + 降噪抽音；字幕断句规则；PySceneDetect 镜头切分；自适应响度阈值静音检测；按镜头分布关键帧抽取 ≤12 帧 / ≤512px JPEG / sha256）
- [x] ticket 05：大模型工厂与模型控制台（OpenAI 兼容适配器；传输层指数退避重试 ≤2 + 校验修复 1 次 + 备份 1 次 + 固定兜底；`llm_call_logs` 每次尝试一行；主备路由持久化热切换；`/llm/providers` `/llm/routing` `/llm/test`；前端模型控制台查看主备 / 切换 / 测试生成与降级链路）
- [x] ticket 12：Agent 公共约定与 agent 业务表（AgentType、能力命名空间、迁移 003：topics / scripts / distribution_posts）
- [x] ticket 06：视频分析 agent（8 节点 LangGraph 链、自动排队 analyze 任务、高光 / 分类兜底、内容分类手动修改、分析结果 API 与前端展示）
- [x] ticket 07：编导 agent（load_context→script→arrange→save；字幕校对 / 口播脚本生成与复用；确定性编排生成 3 候选草稿、±1 秒、字幕裁剪对齐；草稿 / 脚本 API 与前端草稿列表）
- [x] ticket 08：草稿编辑器与人工微调（选段增删 / 排序 / 起止点 / 字幕编辑自动保存，时间轴重算并保留人工字幕，迁移 004 字幕血缘；9:16 预览叠加字幕；口播脚本编辑区）
- [x] ticket 09：合规审查与科普提示语（可编辑种子词库、NFKC/去标点/繁转简/同音/跳字匹配、禁止类/提示类风险等级、命中定位与确认持久化、草稿分类手动切换同步提示语）
- [x] ticket 10：成片导出渲染（合规强制校验、失败重试、ffmpeg 多选段拼接 1080×1920/30fps H.264+AAC、横屏居中裁切、ASS/libass 字幕与片尾 3 秒科普提示语、Range 下载、前端导出面板）
- [x] ticket 11：批量导出 zip（多选草稿创建批次、逐条渲染打包 zip、进度与部分失败报告、失败项重试、前端多选与批次面板）
- [x] ticket 13：点子王 agent（同步生成选题 ideation.topics、素材上下文、兜底失败不落库、编辑 / 采用互斥 / 取消采用 API、前端选题面板并接入草稿选题选择）
- [x] ticket 14：宣发 agent（半自动；三平台发布物料生成 distribution.copy / 重新生成覆盖并重置状态 / 发布状态回填与回退 / 预留发布端口；前端成片宣发卡片）
