# scripts

运维与初始化脚本。

## 数据库迁移

SQL 脚本按编号放在 `sql/`：

- `sql/001_init_schema.sql`：v1 全部表结构
- `sql/002_seed_defaults.sql`：默认大模型路由（通义千问主力 → 豆包备选）

推荐用迁移器按顺序执行（自动记录到 `schema_migrations`，可重复运行）：

```bash
cd backend
.venv/Scripts/python.exe -m app.scripts.migrate
# 或指定 DSN：
.venv/Scripts/python.exe -m app.scripts.migrate --database-url postgresql+psycopg://ai_videos:ai_videos@localhost:5444/ai_videos
```

默认读取环境变量 `AI_VIDEOS_DATABASE_URL`（先启动数据库：`docker compose up -d db`）。

也可以直接用 psql：

```bash
psql "postgresql://ai_videos:ai_videos@localhost:5444/ai_videos" \
  -f app/scripts/sql/001_init_schema.sql \
  -f app/scripts/sql/002_seed_defaults.sql
```
