"""The LangGraph graph.

START -> collect --(no anomaly)--> END
              |
              v
   +--------> plan --(llm error)--------------------------+
   |           | \\--(finish)--> propose --(llm error)-----+--> fallback --> finalize --> END
   |           v                    |                      |                    ^
   |        run_tool                v                      |                    |
   |           |                  verify --(verified)-------+--------------------+
   +-----------+                    |
                                    +--(not verified, attempts left)--> revise --> plan
                                    +--(not verified, no attempts left)--> fallback
"""
from functools import lru_cache

from langgraph.graph import END, START, StateGraph

from . import nodes
from .state import AgentState


def build_graph(checkpointer=None):
    g = StateGraph(AgentState)

    g.add_node("collect", nodes.collect)
    g.add_node("plan", nodes.plan)
    g.add_node("run_tool", nodes.run_tool)
    g.add_node("propose", nodes.propose)
    g.add_node("verify", nodes.verify_hypothesis)
    g.add_node("revise", nodes.revise)
    g.add_node("fallback", nodes.fallback)
    g.add_node("finalize", nodes.finalize)

    g.add_edge(START, "collect")
    g.add_conditional_edges("collect", nodes.route_after_collect, {"plan": "plan", "end": END})
    g.add_conditional_edges(
        "plan", nodes.route_after_plan,
        {"run_tool": "run_tool", "propose": "propose", "fallback": "fallback"},
    )
    g.add_edge("run_tool", "plan")
    g.add_conditional_edges(
        "propose", nodes.route_after_propose, {"verify": "verify", "fallback": "fallback"},
    )
    g.add_conditional_edges(
        "verify", nodes.route_after_verify,
        {"finalize": "finalize", "revise": "revise", "fallback": "fallback"},
    )
    g.add_edge("revise", "plan")
    g.add_edge("fallback", "finalize")
    g.add_edge("finalize", END)

    return g.compile(checkpointer=checkpointer)


@lru_cache(maxsize=1)
def get_graph():
    return build_graph()

@lru_cache(maxsize=1)
def get_persistent_graph():
    """Same graph with a SQLite checkpointer: every step of every run is stored under its thread_id."""
    import sqlite3
    from pathlib import Path

    from langgraph.checkpoint.sqlite import SqliteSaver

    from ..config import AGENT_DB_PATH

    Path(AGENT_DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(AGENT_DB_PATH, check_same_thread=False)  # FastAPI serves requests from several threads
    return build_graph(SqliteSaver(conn))
