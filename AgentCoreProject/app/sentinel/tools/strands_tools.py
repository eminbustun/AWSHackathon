"""Strands `@tool` wrappers for the agents whose model decides which tool to call.

Only `booking_agent` and `profile_agent` use these. Every wrapper goes through `ToolBox.call`, so the
permission matrix, patient binding, policy and audit apply. None takes `patient_id` (P6). A denied or
failed call returns an error object instead of raising, so the model can explain it to the user.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from strands import tool

from .toolbox import PermissionDenied, ToolBox, ToolError


def _json(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump(mode="json")
    if isinstance(value, list):
        return [_json(v) for v in value]
    return value


def _safe(box: ToolBox, name: str, **kwargs: Any) -> dict[str, Any]:
    try:
        return {"ok": True, "result": _json(box.call(name, **kwargs))}
    except PermissionDenied as exc:
        return {"ok": False, "error": f"not allowed: {exc.reason}"}
    except (ToolError, ValueError) as exc:
        return {"ok": False, "error": str(exc)}


def build_strands_tools(box: ToolBox, names: Sequence[str]) -> list[Any]:
    """Return decorated tools for `names`, bound to `box`. Unknown names raise at build time."""
    factories: dict[str, Callable[[], Any]] = {
        "get_open_slots": lambda: _get_open_slots(box),
        "get_appointments": lambda: _get_appointments(box),
        "propose_booking": lambda: _propose_booking(box),
        "get_profile": lambda: _get_profile(box),
        "get_medications": lambda: _get_medications(box),
        "propose_profile_change": lambda: _propose_profile_change(box),
        "propose_data_deletion": lambda: _propose_data_deletion(box),
        "export_data": lambda: _export_data(box),
    }
    return [factories[n]() for n in names]


def _get_open_slots(box: ToolBox) -> Any:
    @tool
    def get_open_slots(provider_id: str, start: str, end: str) -> dict[str, Any]:
        """List open appointment slots for one provider between two ISO-8601 UTC timestamps.

        Args:
            provider_id: The provider id, for example PRV-01.
            start: Window start, ISO-8601, for example 2026-01-05T08:00:00Z.
            end: Window end, ISO-8601.
        """
        try:
            s, e = datetime.fromisoformat(start), datetime.fromisoformat(end)
        except ValueError:
            return {"ok": False, "error": "start and end must be ISO-8601"}
        return _safe(box, "get_open_slots", provider_id=provider_id, start=s, end=e)

    return get_open_slots


def _get_appointments(box: ToolBox) -> Any:
    @tool
    def get_appointments() -> dict[str, Any]:
        """List the patient's appointments."""
        return _safe(box, "get_appointments")

    return get_appointments


def _propose_booking(box: ToolBox) -> Any:
    @tool
    def propose_booking(
        type: str,
        provider_id: str = "",
        slot_start: str = "",
        appointment_id: str = "",
        reason_text: str = "",
    ) -> dict[str, Any]:
        """Create a booking proposal. Nothing is booked until the user confirms in the app.

        Args:
            type: One of book, reschedule, cancel.
            provider_id: Provider id. Required for book and reschedule.
            slot_start: ISO-8601 UTC start of an open slot. Required for book and reschedule.
            appointment_id: Existing appointment id. Required for reschedule and cancel.
            reason_text: Short reason for the visit, in the patient's words.
        """
        if type not in {"book", "reschedule", "cancel"}:
            return {"ok": False, "error": "type must be book, reschedule or cancel"}
        try:
            start = datetime.fromisoformat(slot_start) if slot_start else None
        except ValueError:
            return {"ok": False, "error": "slot_start must be ISO-8601"}
        return _safe(
            box,
            "propose_booking",
            type=type,
            provider_id=provider_id or None,
            slot_start=start,
            appointment_id=appointment_id or None,
            reason_text=reason_text,
        )

    return propose_booking


def _get_profile(box: ToolBox) -> Any:
    @tool
    def get_profile() -> dict[str, Any]:
        """Read the patient's profile."""
        return _safe(box, "get_profile")

    return get_profile


def _get_medications(box: ToolBox) -> Any:
    @tool
    def get_medications() -> dict[str, Any]:
        """Read the patient's medication list."""
        return _safe(box, "get_medications")

    return get_medications


def _propose_profile_change(box: ToolBox) -> Any:
    @tool
    def propose_profile_change(field: str, value: str) -> dict[str, Any]:
        """Create a proposal to change one profile field. Nothing changes until the user confirms in the app.

        Args:
            field: One of name, language, history, allergies, insurance, birth_year, sex, pregnant, home_lat, home_lon, tz.
            value: The new value as text.
        """
        return _safe(box, "propose_profile_change", field=field, value=value)

    return propose_profile_change


def _propose_data_deletion(box: ToolBox) -> Any:
    @tool
    def propose_data_deletion(scope: str) -> dict[str, Any]:
        """Create a proposal to delete data. Nothing is deleted until the user confirms in the app.

        Args:
            scope: One of all, medications, appointments, summaries.
        """
        return _safe(box, "propose_data_deletion", scope=scope)

    return propose_data_deletion


def _export_data(box: ToolBox) -> Any:
    @tool
    def export_data() -> dict[str, Any]:
        """Export all of the patient's data. Returns a download link that is valid for 15 minutes."""
        return _safe(box, "export_data")

    return export_data
