"""视频分析 agent 图：StateGraph 组装 8 个线性节点并 compile（ADR-0002）。"""

from langgraph.graph import END, START, StateGraph

from app.agents.analysis import nodes
from app.agents.analysis.state import AnalysisState


def build_analysis_graph(*, asr_adapter=None, llm_factory=None):
    """组装视频分析 agent 图；可注入 fake ASR / fake 大模型工厂（测试用）。"""

    def resolve_asr():
        return asr_adapter if asr_adapter is not None else nodes.get_asr_adapter()

    def resolve_factory():
        return llm_factory if llm_factory is not None else nodes.get_llm_factory()

    builder = StateGraph(AnalysisState)
    builder.add_node("load_context", nodes.load_context_node)
    builder.add_node(
        "transcribe", lambda state: nodes.transcribe_node(state, asr_adapter=resolve_asr())
    )
    builder.add_node("detect_shots", nodes.detect_shots_node)
    builder.add_node("detect_silences", nodes.detect_silences_node)
    builder.add_node("build_candidates", nodes.build_candidates_node)
    builder.add_node(
        "score_highlights",
        lambda state: nodes.score_highlights_node(state, llm_factory=resolve_factory()),
    )
    builder.add_node(
        "classify", lambda state: nodes.classify_node(state, llm_factory=resolve_factory())
    )
    builder.add_node("save", nodes.save_node)

    builder.add_edge(START, "load_context")
    builder.add_edge("load_context", "transcribe")
    builder.add_edge("transcribe", "detect_shots")
    builder.add_edge("detect_shots", "detect_silences")
    builder.add_edge("detect_silences", "build_candidates")
    builder.add_edge("build_candidates", "score_highlights")
    builder.add_edge("score_highlights", "classify")
    builder.add_edge("classify", "save")
    builder.add_edge("save", END)
    return builder.compile()


def run_analysis_agent(clip_id, *, asr_adapter=None, llm_factory=None) -> dict:
    """运行一次视频分析 agent（一次 graph run 对应一条素材）。"""
    graph = build_analysis_graph(asr_adapter=asr_adapter, llm_factory=llm_factory)
    return graph.invoke({"clip_id": str(clip_id)})
