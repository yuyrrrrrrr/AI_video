"""宣发 agent 图：StateGraph 组装 load_context → generate → save。"""

from langgraph.graph import END, START, StateGraph

from app.agents.distribution import nodes
from app.agents.distribution.state import DistributionState


def build_distribution_graph(*, llm_factory=None):
    def resolve_factory():
        return llm_factory if llm_factory is not None else nodes.get_llm_factory()

    builder = StateGraph(DistributionState)
    builder.add_node("load_context", nodes.load_context_node)
    builder.add_node(
        "generate", lambda state: nodes.generate_node(state, llm_factory=resolve_factory())
    )
    builder.add_node("save", nodes.save_node)

    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "generate")
    builder.add_edge("generate", "save")
    builder.add_edge("save", END)
    return builder.compile()


def run_distribution_agent(export_id, *, llm_factory=None) -> dict:
    graph = build_distribution_graph(llm_factory=llm_factory)
    return graph.invoke({"export_id": str(export_id)})
