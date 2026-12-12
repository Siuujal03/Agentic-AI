from __future__ import annotations

from typing import Literal

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph

from app.schemas.workflow import WorkflowState
from app.services.workflow_nodes import WorkflowNodes


def build_workflow_graph(
    nodes: WorkflowNodes,
    checkpointer: BaseCheckpointSaver,
):
    graph = StateGraph(WorkflowState)
    graph.add_node("requirement_parser", nodes.parse_requirements)
    graph.add_node("graph_validation", nodes.validate_graph)
    graph.add_node("parser_failure", nodes.handle_parser_failure)
    graph.add_node("reject_invalid_graph", nodes.reject_invalid_graph)
    graph.add_node("materialize_task_graph", nodes.materialize_graph)
    graph.add_node("skill_matching", nodes.match_skills)
    graph.add_node("scheduling_coordinator", nodes.schedule)
    graph.add_node("constraint_validation", nodes.validate_schedule)
    graph.add_node("policy_validation", nodes.validate_policy)
    graph.add_node("human_approval", nodes.request_human_approval)
    graph.add_node("commit_approved_schedule", nodes.commit_approval)
    graph.add_node("record_schedule_rejection", nodes.record_rejection)
    graph.add_node("monitoring_handoff", nodes.monitoring_handoff)
    graph.add_node("conflict_resolution", nodes.resolve_conflict)

    graph.add_conditional_edges(
        START,
        _start_node,
        {"requirements": "requirement_parser", "replanning": "skill_matching"},
    )
    graph.add_conditional_edges(
        "requirement_parser",
        _after_parser,
        {"parser_failure": "parser_failure", "graph_validation": "graph_validation"},
    )
    graph.add_edge("parser_failure", END)
    graph.add_conditional_edges(
        "graph_validation",
        _after_graph_validation,
        {
            "materialize": "materialize_task_graph",
            "clarification": END,
            "rejection": "reject_invalid_graph",
            "conflict": "conflict_resolution",
        },
    )
    graph.add_edge("reject_invalid_graph", END)
    graph.add_conditional_edges(
        "materialize_task_graph",
        _after_materialization,
        {"matching": "skill_matching", "conflict": "conflict_resolution"},
    )
    graph.add_conditional_edges(
        "skill_matching",
        _after_matching,
        {"schedule": "scheduling_coordinator", "conflict": "conflict_resolution"},
    )
    graph.add_conditional_edges(
        "scheduling_coordinator",
        _after_scheduling,
        {"validate": "constraint_validation", "conflict": "conflict_resolution"},
    )
    graph.add_conditional_edges(
        "constraint_validation",
        _after_constraint_validation,
        {"policy": "policy_validation", "conflict": "conflict_resolution"},
    )
    graph.add_conditional_edges(
        "policy_validation",
        _after_policy,
        {"approval": "human_approval", "conflict": "conflict_resolution"},
    )
    graph.add_conditional_edges(
        "human_approval",
        _after_approval,
        {
            "approve": "commit_approved_schedule",
            "reject": "record_schedule_rejection",
            "conflict": "conflict_resolution",
        },
    )
    graph.add_conditional_edges(
        "commit_approved_schedule",
        _after_approval_commit,
        {"monitoring": "monitoring_handoff", "conflict": "conflict_resolution"},
    )
    graph.add_edge("monitoring_handoff", END)
    graph.add_edge("record_schedule_rejection", END)
    graph.add_edge("conflict_resolution", END)
    return graph.compile(checkpointer=checkpointer)


def _after_parser(state: WorkflowState) -> Literal["parser_failure", "graph_validation"]:
    return "parser_failure" if state.get("error_code") else "graph_validation"


def _start_node(state: WorkflowState) -> Literal["requirements", "replanning"]:
    return "replanning" if state.get("workflow_mode") == "replanning" else "requirements"


def _after_graph_validation(
    state: WorkflowState,
) -> Literal["materialize", "clarification", "rejection", "conflict"]:
    if state.get("error_code"):
        return "conflict"
    if not state.get("graph_valid", False):
        return "rejection"
    if not state.get("graph_schedulable", False):
        return "clarification"
    return "materialize"


def _after_materialization(state: WorkflowState) -> Literal["matching", "conflict"]:
    return "conflict" if state.get("error_code") else "matching"


def _after_matching(state: WorkflowState) -> Literal["schedule", "conflict"]:
    if state.get("error_code") or state.get("ineligible_task_ids"):
        return "conflict"
    return "schedule"


def _after_scheduling(state: WorkflowState) -> Literal["validate", "conflict"]:
    if state.get("error_code"):
        return "conflict"
    schedule_result = state.get("schedule_result", {})
    return (
        "validate"
        if schedule_result.get("solver_status") in {"OPTIMAL", "FEASIBLE"}
        else "conflict"
    )


def _after_constraint_validation(state: WorkflowState) -> Literal["policy", "conflict"]:
    if state.get("error_code"):
        return "conflict"
    return "policy" if state.get("validation_result", {}).get("valid") else "conflict"


def _after_policy(state: WorkflowState) -> Literal["approval", "conflict"]:
    if state.get("error_code"):
        return "conflict"
    if "policy_result" not in state:
        return "conflict"
    return "approval"


def _after_approval(state: WorkflowState) -> Literal["approve", "reject", "conflict"]:
    if state.get("error_code"):
        return "conflict"
    decision = state.get("approval_decision")
    if decision == "approved":
        return "approve"
    if decision == "rejected":
        return "reject"
    return "conflict"


def _after_approval_commit(state: WorkflowState) -> Literal["monitoring", "conflict"]:
    if state.get("error_code"):
        return "conflict"
    return "monitoring" if state.get("status") == "approved" else "conflict"
