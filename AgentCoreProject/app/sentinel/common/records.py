"""Records read by the agents from the data tables (AGENT_SPEC section 8)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from .contracts import Lang


class Record(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Profile(Record):
    patient_id: str
    name: str = ""
    language: Lang = "en"
    conditions: list[str] = Field(default_factory=list)
    allergies: list[str] = Field(default_factory=list)
    insurance: str | None = None
    birth_year: int | None = None
    sex: str | None = None
    pregnant: bool | None = None
    home_lat: float | None = None
    home_lon: float | None = None
    tz: str = "UTC"

    def age(self, today: date | None = None) -> int | None:
        if self.birth_year is None:
            return None
        return (today or datetime.now(UTC).date()).year - self.birth_year


class Medication(Record):
    patient_id: str
    med_id: str
    name_display: str
    generic: str | None = None
    drug_class: str | None = None
    strength: str | None = None
    form: str | None = None
    frequency: str | None = None
    source: Literal["photo", "chat", "form", "label", "legacy"] = "chat"
    status: Literal["active", "stopped", "unverified"] = "active"
    confirmed_at: datetime | None = None


class Provider(Record):
    provider_id: str
    name: str
    specialty: str
    location: str = ""
    insurance: list[str] = Field(default_factory=list)
    lat: float | None = None
    lon: float | None = None
    address: str | None = None
    languages: list[str] = Field(default_factory=list)
    tz: str = "UTC"


class Slot(Record):
    provider_id: str
    slot_start: datetime
    status: Literal["open", "booked"] = "open"
    appointment_id: str | None = None


class Appointment(Record):
    patient_id: str
    appointment_id: str
    provider_id: str
    slot_start: datetime
    tz: str = "UTC"
    status: Literal["booked", "cancelled", "completed"] = "booked"
    reason_text: str = ""
    summary_id: str | None = None
    schedule_arns: list[str] = Field(default_factory=list)


class SummaryRecord(Record):
    patient_id: str
    summary_id: str
    version: int = 1
    lang: Lang = "en"
    content: dict[str, Any] = Field(default_factory=dict)
    pdf_s3_key: str | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class AuditEntry(Record):
    patient_id: str
    event_id: str
    ts: datetime
    agent: str
    tool: str
    args_hash: str
    status: str  # ok | denied | error | handoff | cancelled
    case_id: str | None = None
    trace_id: str | None = None
    detail: str = ""  # structured reason codes only, never message text or photos


class DrugInfo(Record):
    generic: str
    classes: list[str]
    matched_name: str
    brands: list[str] = Field(default_factory=list)

    @property
    def primary_class(self) -> str:
        return self.classes[0] if self.classes else ""
