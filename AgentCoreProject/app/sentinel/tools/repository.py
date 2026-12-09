"""Data access used by the agent tools. Agents never touch this directly: they go through `ToolBox`.

Writes here are limited to what the runtime (not an LLM) may persist: cases, proposals, audit and
summaries. Final state (appointments, medications, profile changes, deletions) is written only by the
commit service, which is not part of this package (P3).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol

from common.case import Case
from common.contracts import Proposal
from common.records import (
    Appointment,
    AuditEntry,
    Medication,
    Profile,
    Provider,
    Slot,
    SummaryRecord,
)


class NotFound(LookupError):
    pass


class Repository(Protocol):
    def get_profile(self, patient_id: str) -> Profile: ...

    def list_medications(self, patient_id: str) -> list[Medication]: ...

    def query_providers(self, specialty: str | None = None) -> list[Provider]: ...

    def list_open_slots(self, provider_id: str, start: datetime, end: datetime) -> list[Slot]: ...

    def list_appointments(self, patient_id: str) -> list[Appointment]: ...

    def get_summary(self, patient_id: str, summary_id: str | None = None) -> SummaryRecord | None: ...

    def put_summary(self, record: SummaryRecord) -> None: ...

    def get_case(self, case_id: str) -> Case | None: ...

    def put_case(self, case: Case) -> None: ...

    def put_proposal(self, proposal: Proposal) -> None: ...

    def get_proposal(self, proposal_id: str) -> Proposal | None: ...

    def put_audit(self, entry: AuditEntry) -> None: ...

    def export_bundle(self, patient_id: str) -> dict[str, Any]: ...


def parse_list(value: str | None) -> list[str]:
    """Legacy patient attributes are free-text strings. 'none' and empty mean no entries."""
    if not value:
        return []
    items = [part.strip() for part in value.replace(";", ",").split(",")]
    return [i for i in items if i and i.lower() not in {"none", "n/a", "-", "no"}]
