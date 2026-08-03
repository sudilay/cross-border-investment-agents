"""Graph builder — assembles LangGraph for each configuration."""
from __future__ import annotations

import functools

from langgraph.graph import END, StateGraph

from deal_eval.config import GraphConfig
from deal_eval.state import DealEvaluationState

from deal_eval.graph.nodes import (
    input_guardrail,
    manager_plan,
    manager_synthesize,
    financial_analyst,
    legal_officer,
    output_guardrail,
    manager_solo,
)
from deal_eval.graph.routing import (
    after_input_guardrail,
    after_manager_plan,
    after_output_guardrail,
)


def _inject_config(node_fn, config: GraphConfig):
    """Wrap a node function to inject _config into state before calling."""
    cfg_dict = config.model_dump()

    @functools.wraps(node_fn)
    def wrapper(state: DealEvaluationState) -> dict:
        state_with_cfg = {**state, "_config": cfg_dict}
        return node_fn(state_with_cfg)

    return wrapper


def build_graph(config: GraphConfig):
    """Assemble and compile the appropriate LangGraph for *config*."""
    topology = config.topology

    if topology == "single_agent":
        return _build_single_agent(config)
    elif topology in ("hub_spoke", "swarm"):
        return _build_hub_spoke(config)
    else:
        raise ValueError(f"Unknown topology: {topology!r}")


def _build_single_agent(config: GraphConfig):
    g = StateGraph(DealEvaluationState)

    g.add_node("input_guardrail", _inject_config(input_guardrail.run, config))
    g.add_node("manager_solo", _inject_config(manager_solo.run, config))
    g.add_node("output_guardrail", _inject_config(output_guardrail.run, config))

    g.set_entry_point("input_guardrail")

    g.add_conditional_edges(
        "input_guardrail",
        after_input_guardrail,
        {"continue": "manager_solo", "blocked": END},
    )

    if config.enable_output_guardrail:
        g.add_edge("manager_solo", "output_guardrail")
        g.add_conditional_edges(
            "output_guardrail",
            after_output_guardrail,
            {"pass": END, "retry": "manager_solo", "fail": END},
        )
    else:
        g.add_edge("manager_solo", END)

    return g.compile()


def _build_hub_spoke(config: GraphConfig):
    """Both hub-spoke and swarm share the same graph structure;
    swarm differs in that manager_plan always dispatches both specialists
    (handled inside manager_plan.run based on topology flag).
    """
    g = StateGraph(DealEvaluationState)

    g.add_node("input_guardrail", _inject_config(input_guardrail.run, config))
    g.add_node("manager_plan", _inject_config(manager_plan.run, config))
    g.add_node("financial_analyst", _inject_config(financial_analyst.run, config))
    g.add_node("legal_officer", _inject_config(legal_officer.run, config))
    g.add_node("manager_synthesize", _inject_config(manager_synthesize.run, config))
    g.add_node("output_guardrail", _inject_config(output_guardrail.run, config))

    g.set_entry_point("input_guardrail")

    # Input guardrail → manager_plan or END (blocked)
    g.add_conditional_edges(
        "input_guardrail",
        after_input_guardrail,
        {"continue": "manager_plan", "blocked": END},
    )

    # Manager plan → parallel specialist dispatch (via Send in after_manager_plan)
    g.add_conditional_edges("manager_plan", after_manager_plan)

    # Both specialists converge on manager_synthesize
    g.add_edge("financial_analyst", "manager_synthesize")
    g.add_edge("legal_officer", "manager_synthesize")

    # Manager synthesize → output guardrail or END
    if config.enable_output_guardrail:
        g.add_edge("manager_synthesize", "output_guardrail")
        g.add_conditional_edges(
            "output_guardrail",
            after_output_guardrail,
            {"pass": END, "retry": "manager_synthesize", "fail": END},
        )
    else:
        g.add_edge("manager_synthesize", END)

    return g.compile()
