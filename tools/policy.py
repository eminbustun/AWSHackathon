"""Tool permissions and the policy checks that run before every tool call (AGENT_SPEC section 7).

The matrix is fixed in code: an agent that is not listed cannot call a tool. `commit_proposal` and
`schedule_reminders` are intentionally absent from every row (P3). The same checks back the Strands
`BeforeToolCallEvent` hook, so a tool call made by a model and a call made by agent code take one path.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from common.contracts import Level

from .runtime import Runtime, SessionContext
from .storage import upload_prefix

_ALL_CASE_AGENTS = frozenset(
    {
        "triage_agent",
        "clarifier",
        "risk_adjuster",
        "interaction_agent",
        "specialty_router",
        "provider_search_agent",
        "booking_agent",
        "visit_summary_agent",
    }
)

# tool -> agent ids allowed to call it
ALLOWED: dict[str, frozenset[str]] = {
    "search_kb": frozenset({"knowledge_agent"}),
    "ask_knowledge": frozenset(
        {
            "triage_agent",
            "risk_adjuster",
            "interaction_agent",
            "specialty_router",
            "provider_search_agent",
            "visit_summary_agent",
            "supervisor",  # listed in spec section 7. The supervisor's tool list (3.3) does not wire it.
        }
    ),
    "get_profile": frozenset(
        {"risk_adjuster", "interaction_agent", "visit_summary_agent", "reminder_agent", "profile_agent"}
    ),
    "get_medications": frozenset(
        {"risk_adjuster", "interaction_agent", "visit_summary_agent", "reminder_agent", "profile_agent"}
    ),
    "get_case": _ALL_CASE_AGENTS,
    "update_case": _ALL_CASE_AGENTS,
    "lookup_drug": frozenset({"interaction_agent", "med_photo_agent", "med_chat_agent"}),
    "query_providers": frozenset({"provider_search_agent", "booking_agent"}),
    "get_open_slots": frozenset({"provider_search_agent", "booking_agent"}),
    "get_appointments": frozenset({"booking_agent", "reminder_agent", "visit_summary_agent"}),
    "get_summary": frozenset({"booking_agent", "reminder_agent", "visit_summary_agent"}),
    "read_uploaded_image": frozenset({"med_photo_agent"}),
    "detect_language": frozenset({"language_agent"}),
    # Spec lists four agents. The others below insert reviewed catalog text from code (read-only, static).
    "get_safety_text": frozenset(
        {
            "boundary_guardian",
            "language_agent",
            "interaction_agent",
            "emergency_response",
            "triage_agent",
            "clarifier",
            "provider_search_agent",
            "visit_summary_agent",
            "reminder_agent",
            "med_chat_agent",
            "med_photo_agent",
        }
    ),
    "render_pdf": frozenset({"visit_summary_agent"}),
    "propose_medication": frozenset({"med_photo_agent", "med_chat_agent"}),
    "propose_booking": frozenset({"booking_agent"}),
    "propose_profile_change": frozenset({"profile_agent"}),
    "propose_data_deletion": frozenset({"profile_agent"}),
    "export_data": frozenset({"profile_agent"}),
}

# Never available to any agent. Called by the BFF and the commit service after a signed user confirmation.
FORBIDDEN_FOR_AGENTS = frozenset({"commit_proposal", "schedule_reminders"})

# Tools blocked while the emergency lock is set or the case is at the emergency level.
BOOKING_TOOLS = frozenset({"propose_booking", "get_open_slots", "query_providers"})
# Supervisor tools: specialist agents invoked as tools, plus the hand-off to the care pathway.
SUPERVISOR_TOOLS = frozenset(
    {
        "profile_agent",
        "med_photo_agent",
        "med_chat_agent",
        "interaction_agent",
        "booking_agent",
        "provider_search_agent",
        "visit_summary_agent",
        "start_care_pathway",
    }
)
# Supervisor tools blocked while the emergency lock is set.
BOOKING_AGENTS = frozenset({"booking_agent", "provider_search_agent", "start_care_pathway"})
# Nodes in the care pathway that must never run once an emergency is established.
BOOKING_NODES = frozenset({"specialty_router", "provider_search", "choose_option", "booking", "summary", "reminders"})


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str = ""

    @classmethod
    def deny(cls, reason: str) -> Decision:
        return cls(False, reason)


ALLOW = Decision(True)


def in_emergency(ctx: SessionContext) -> bool:
    case = ctx.case
    return bool(case and (case.emergency_lock or case.final_level == Level.EMERGENCY))


def check_tool_call(
    rt: Runtime, ctx: SessionContext, agent_id: str, tool: str, args: dict[str, Any]
) -> Decision:
    if tool in FORBIDDEN_FOR_AGENTS:
        return Decision.deny("tool_not_available_to_agents")
    if tool in SUPERVISOR_TOOLS:
        if agent_id != "supervisor":
            return Decision.deny("agent_not_permitted")
        return Decision.deny("emergency_lock") if tool in BOOKING_AGENTS and in_emergency(ctx) else ALLOW
    allowed = ALLOWED.get(tool)
    if allowed is None:
        return Decision.deny("unknown_tool")
    if agent_id not in allowed:
        return Decision.deny("agent_not_permitted")
    # P6: identity is bound by the runtime. A model-supplied patient_id is never accepted.
    if "patient_id" in args:
        return Decision.deny("patient_id_not_accepted")
    if tool in BOOKING_TOOLS and in_emergency(ctx):
        return Decision.deny("emergency_lock")
    if tool == "read_uploaded_image":
        key = str(args.get("s3_key", ""))
        if not key.startswith(upload_prefix(ctx.patient_id)) or ".." in key:
            return Decision.deny("key_outside_patient_prefix")
        if key not in ctx.attachments:
            return Decision.deny("key_not_attached_to_this_turn")
    if tool in {"get_case", "update_case"} and ctx.case is None:
        return Decision.deny("no_case")
    return ALLOW


def check_node(ctx: SessionContext, node_id: str) -> Decision:
    """Precondition for entering a care-pathway node. A False result cancels the node with a reason."""
    if node_id in BOOKING_NODES and in_emergency(ctx):
        return Decision.deny("emergency_lock")
    return ALLOW


class PolicyHook:
    """Strands `HookProvider` that cancels a model-issued tool call when policy denies it."""

    def __init__(self, rt: Runtime, ctx: SessionContext, agent_id: str):
        self._rt, self._ctx, self._agent_id = rt, ctx, agent_id

    def register_hooks(self, registry: Any, **kwargs: Any) -> None:
        from strands.hooks import BeforeToolCallEvent

        registry.add_callback(BeforeToolCallEvent, self._before_tool)

    def _before_tool(self, event: Any) -> None:
        from .runtime import record_audit

        name = event.tool_use["name"]
        args = dict(event.tool_use.get("input") or {})
        decision = check_tool_call(self._rt, self._ctx, self._agent_id, name, args)
        if not decision.allowed:
            record_audit(self._rt, self._ctx, self._agent_id, name, args, "cancelled", decision.reason)
            event.cancel_tool = f"policy: {decision.reason}"
