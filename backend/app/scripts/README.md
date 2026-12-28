# scripts

运维与初始化脚本。

## 数据库初始化

SQL 脚本位于 `sql/`：

- `sql/001_init_schema.sql`：v1 全部表结构（项目、素材、任务、分析结果、草稿、导出、模型路由、模型调用记录）
- `sql/002_seed_defaults.sql`：默认大模型路由（通义千问主力 → 豆包备选）

在宿主机执行（需要 psql）：

```bash
psql "postgresql://ai_videos:ai_videos@localhost:5432/ai_videos" \
  -f app/scripts/sql/001_init_schema.sql \
  -f app/scripts/sql/002_seed_defaults.sql
```

或通过 Docker Compose 的 db 容器执行：

```bash
docker compose exec -T db psql -U ai_videos -d ai_videos < backend/app/scripts/sql/001_init_schema.sql
docker compose exec -T db psql -U ai_videos -d ai_videos < backend/app/scripts/sql/002_seed_defaults.sql
```
