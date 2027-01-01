"""后端四个 Agent（见 ADR-0002）：analysis / director / ideation / distribution。

每个 agent 是一个子包，恰好五个文件：
- state.py    TypedDict 状态 + Pydantic 结构化输出模型
- nodes.py    异步/同步节点函数
- prompts.py  系统提示与节点提示词（声明 prompt_version）
- utils.py    本地工具、确定性算法、兜底与落库
- graph.py    StateGraph 组装并 compile
公共约定在 common.py；大模型调用统一经 app.core.llmfactory。
"""
