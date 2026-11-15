"""Graph state is request-local; the chat service alone persists completed turns."""

from langgraph.graph import StateGraph, START, END
from backend.agent.state import AgentState
from backend.agent.nodes import Nodes


def build_graph(model, tools, runtime):
    nodes = Nodes(model, tools, runtime)
    graph = StateGraph(AgentState)
    for name in ("understand", "retrieve", "assess", "generate", "validate"):
        graph.add_node(name, getattr(nodes, name))
    graph.add_edge(START, "understand")
    graph.add_conditional_edges("understand", lambda s: s["next_action"], {"retrieve": "retrieve", "end": END})
    graph.add_conditional_edges("retrieve", lambda s: s["next_action"], {"assess": "assess", "end": END})
    graph.add_conditional_edges("assess", lambda s: s["next_action"],
        {"generate": "generate", "retrieve": "retrieve", "end": END})
    graph.add_edge("generate", "validate")
    graph.add_conditional_edges("validate", lambda s: s["next_action"], {"generate": "generate", "end": END})
    return graph.compile()
