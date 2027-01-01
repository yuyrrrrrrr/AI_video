"""点子王 agent 图：StateGraph 组装 load_context → generate → save。"""

from langgraph.graph import END, START, StateGraph

from app.agents.ideation import nodes
from app.agents.ideation.state import IdeationState


def build_ideation_graph(*, llm_factory=None):
    def resolve_factory():
        return llm_factory if llm_factory is not None else nodes.get_llm_factory()

    builder = StateGraph(IdeationState)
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


def run_ideation_agent(
    project_id,
    *,
    store_or_product: str | None = None,
    target_audience: str | None = None,
    focus: str | None = None,
    extra_notes: str | None = None,
    count: int = 5,
    llm_factory=None,
) -> dict:
    graph = build_ideation_graph(llm_factory=llm_factory)
    return graph.invoke(
        {
            "project_id": str(project_id),
            "store_or_product": store_or_product,
            "target_audience": target_audience,
            "focus": focus,
            "extra_notes": extra_notes,
            "count": int(count),
        }
    )
