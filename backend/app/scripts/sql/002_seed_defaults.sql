-- 默认大模型路由：通义千问（主力）→ 豆包（备选）
-- 幂等：仅在路由表为空时插入默认行。

INSERT INTO llm_routing (id, primary_provider, backup_provider)
VALUES (1, 'qwen', 'doubao')
ON CONFLICT (id) DO NOTHING;
