"""Offline checks that our tools and hooks fit the real Strands API. No AWS calls."""

from __future__ import annotations

from common.case import Case
from tools.policy import PolicyHook
from tools.runtime import SessionContext
from tools.strands_tools import build_strands_tools
from tools.toolbox import ToolBox


class _Registry:
    def __init__(self):
        self.cbs = {}

    def add_callback(self, ev, cb):
        self.cbs[ev] = cb


def _ctx():
    ctx = SessionContext(patient_id="PAT-01")
    ctx.case = Case(case_id="c1", patient_id="PAT-01")
    return ctx


def test_strands_agent_accepts_our_tools_hooks_and_structured_output(rt, app):
    from strands import Agent
    from strands.models import BedrockModel

    from agents.booking_agent import BookingReply

    ctx = _ctx()
    tools = build_strands_tools(ToolBox(rt, ctx, "booking_agent"), ["get_appointments", "get_open_slots", "propose_booking"])
    agent = Agent(
        model=BedrockModel(model_id="us.anthropic.claude-haiku-5-5", region_name="us-west-2"),
        tools=tools,
        hooks=[PolicyHook(rt, ctx, "booking_agent")],
        structured_output_model=BookingReply,
        callback_handler=None,
    )
    names = set(agent.tool_names)
    assert names == {"get_appointments", "get_open_slots", "propose_booking"}
    for spec in agent.tool_registry.get_all_tools_config().values():
        assert "patient_id" not in spec["inputSchema"]["json"]["properties"]  # P6


def test_supervisor_tools_register_with_strands(app, rt):
    from strands import Agent
    from strands.models import BedrockModel

    _, agents = app
    ctx = _ctx()
    tools = agents.supervisor._tools(ctx, "x", "x")
    agent = Agent(model=BedrockModel(model_id="us.anthropic.claude-sonnet-5-5", region_name="us-west-2"), tools=tools, callback_handler=None)
    assert "start_care_pathway" in agent.tool_names and "profile_agent" in agent.tool_names
    assert not {"commit_proposal", "schedule_reminders"} & set(agent.tool_names)


def test_policy_hook_cancels_denied_model_tool_call(rt):
    ctx = _ctx()
    ctx.case.write("emergency_response", "emergency_lock", True)
    hook = PolicyHook(rt, ctx, "booking_agent")
    event = type("E", (), {"tool_use": {"name": "propose_booking", "input": {"type": "book"}}, "cancel_tool": False})()
    hook._before_tool(event)
    assert event.cancel_tool and "emergency_lock" in event.cancel_tool
    assert any(a.status == "cancelled" for a in rt.repo.audit)


def test_booking_tools_return_errors_instead_of_raising(rt):
    ctx = _ctx()
    tools = {t.tool_name: t for t in build_strands_tools(ToolBox(rt, ctx, "booking_agent"), ["propose_booking", "get_appointments"])}
    assert tools["get_appointments"]()["ok"] is True
    out = tools["propose_booking"](type="book", provider_id="PRV-01", slot_start="not-a-date")
    assert out["ok"] is False
    ctx.case.write("emergency_response", "emergency_lock", True)
    assert tools["propose_booking"](type="cancel", appointment_id="x")["error"].startswith("not allowed")


def test_audit_stores_hash_not_content(rt):
    ctx = _ctx()
    ToolBox(rt, ctx, "profile_agent").call("get_profile")
    entry = rt.repo.audit[-1]
    assert entry.tool == "get_profile" and len(entry.args_hash) == 16 and entry.case_id == "c1"
