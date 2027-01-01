"""编导 agent 图：StateGraph 组装 load_context → script → arrange → save。"""

from langgraph.graph import END, START, StateGraph

from app.agents.director import nodes
from app.agents.director.state import DirectorState


def build_director_graph(*, llm_factory=None):
    def resolve_factory():
        return llm_factory if llm_factory is not None else nodes.get_llm_factory()

    builder = StateGraph(DirectorState)
    builder.add_node("load_context", nodes.load_context_node)
    builder.add_node(
        "script", lambda state: nodes.script_node(state, llm_factory=resolve_factory())
    )
    builder.add_node("arrange", nodes.arrange_node)
    builder.add_node("save", nodes.save_node)

    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "script")
    builder.add_edge("script", "arrange")
    builder.add_edge("arrange", "save")
    builder.add_edge("save", END)
    return builder.compile()


def run_director_agent(
    project_id,
    *,
    target_duration_seconds: int = 30,
    candidate_count: int = 3,
    topic_id: str | None = None,
    llm_factory=None,
) -> dict:
    graph = build_director_graph(llm_factory=llm_factory)
    return graph.invoke(
        {
            "project_id": str(project_id),
            "target_duration_seconds": int(target_duration_seconds),
            "candidate_count": int(candidate_count),
            "topic_id": str(topic_id) if topic_id else None,
        }
    )
