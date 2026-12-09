"""In-memory repository seeded from `data/*.json`, for local development and tests.

Also contains `LocalCommitStub`, the stand-in for the real commit service (spec section 14, "a stub for
the commit service"). It is not reachable from any agent tool.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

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

from .repository import NotFound, parse_list

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

# Synthetic coordinates for the demo (spec section 16: "seed more providers and relative slots").
_PATIENT_GEO = {"PAT-01": (25.2048, 55.2708, "Asia/Dubai"), "PAT-02": (25.2000, 55.2800, "Asia/Dubai"), "PAT-03": (25.2100, 55.2600, "Asia/Dubai")}
_PROVIDER_GEO = {
    "PRV-01": (25.2100, 55.2750),  # about 1 km
    "PRV-02": (25.4500, 55.5000),  # about 30 km, outside the default 15 km
    "PRV-03": (25.2300, 55.3000),  # about 4 km
    "PRV-04": (25.1900, 55.2600),  # about 2 km
}
_PATIENT_EXTRA = {
    "PAT-01": {"birth_year": 1971, "sex": "female"},
    "PAT-02": {"birth_year": 1968, "sex": "male"},
    "PAT-03": {"birth_year": 1990, "sex": "male"},
}


def _unmarshal(item: dict[str, Any]) -> dict[str, Any]:
    return {k: next(iter(v.values())) for k, v in item.items()}


class MemoryRepository:
    def __init__(self, now: datetime | None = None):
        self.profiles: dict[str, Profile] = {}
        self.legacy_medications: dict[str, str] = {}
        self.medications: dict[str, dict[str, Medication]] = {}
        self.providers: dict[str, Provider] = {}
        self.slots: dict[tuple[str, datetime], Slot] = {}
        self.appointments: dict[tuple[str, str], Appointment] = {}
        self.summaries: dict[tuple[str, str], SummaryRecord] = {}
        self.cases: dict[str, Case] = {}
        self.proposals: dict[str, Proposal] = {}
        self.audit: list[AuditEntry] = []

    # -- seeding ---------------------------------------------------------------------------

    @classmethod
    def seeded(cls, now: datetime | None = None, days: int = 10) -> MemoryRepository:
        repo = cls()
        now = now or datetime.now(UTC)
        patients = json.loads((DATA_DIR / "patients.json").read_text())["Items"]
        for raw in map(_unmarshal, patients):
            pid = raw["patient_id"]
            lat, lon, tz = _PATIENT_GEO.get(pid, (None, None, "UTC"))
            repo.profiles[pid] = Profile(
                patient_id=pid,
                name=raw.get("name", ""),
                language=raw.get("language", "en"),
                conditions=parse_list(raw.get("history")),
                allergies=parse_list(raw.get("allergies")),
                insurance=raw.get("insurance"),
                home_lat=lat,
                home_lon=lon,
                tz=tz,
                **_PATIENT_EXTRA.get(pid, {}),
            )
            repo.legacy_medications[pid] = raw.get("medications", "")
        providers = json.loads((DATA_DIR / "providers.json").read_text())["Items"]
        for idx, raw in enumerate(map(_unmarshal, providers)):
            pid = raw["provider_id"]
            lat, lon = _PROVIDER_GEO.get(pid, (None, None))
            repo.providers[pid] = Provider(
                provider_id=pid,
                name=raw["name"],
                specialty=raw["specialty"],
                location=raw.get("location", ""),
                insurance=[s.strip() for s in raw.get("insurance", "").split(",") if s.strip()],
                lat=lat,
                lon=lon,
                languages=["en", "ar"],
                tz="Asia/Dubai",
            )
            repo.seed_slots(pid, now, days, offset=idx)
        return repo

    def seed_slots(self, provider_id: str, now: datetime, days: int = 10, offset: int = 0) -> None:
        """Hourly UTC slots from 06:00 to 14:00 for the next `days` days, thinned per provider."""
        day0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        for d in range(days + 1):
            for hour in range(6, 15):
                if (hour + offset) % 2:
                    continue
                start = day0 + timedelta(days=d, hours=hour)
                if start > now:
                    self.slots[(provider_id, start)] = Slot(provider_id=provider_id, slot_start=start)

    # -- reads -----------------------------------------------------------------------------

    def get_profile(self, patient_id: str) -> Profile:
        try:
            return self.profiles[patient_id]
        except KeyError as exc:
            raise NotFound(patient_id) from exc

    def list_medications(self, patient_id: str) -> list[Medication]:
        meds = list(self.medications.get(patient_id, {}).values())
        if meds:
            return meds
        # Legacy free-text field until medications are migrated (spec 8.2).
        return [
            Medication(patient_id=patient_id, med_id=f"legacy-{i}", name_display=name, source="legacy")
            for i, name in enumerate(parse_list(self.legacy_medications.get(patient_id)))
        ]

    def query_providers(self, specialty: str | None = None) -> list[Provider]:
        return [p for p in self.providers.values() if specialty in (None, p.specialty)]

    def list_open_slots(self, provider_id: str, start: datetime, end: datetime) -> list[Slot]:
        slots = [
            s
            for (pid, ts), s in self.slots.items()
            if pid == provider_id and s.status == "open" and start <= ts <= end
        ]
        return sorted(slots, key=lambda s: s.slot_start)

    def list_appointments(self, patient_id: str) -> list[Appointment]:
        return sorted(
            (a for (pid, _), a in self.appointments.items() if pid == patient_id),
            key=lambda a: a.slot_start,
        )

    def get_summary(self, patient_id: str, summary_id: str | None = None) -> SummaryRecord | None:
        mine = [s for (pid, _), s in self.summaries.items() if pid == patient_id]
        if summary_id:
            return next((s for s in mine if s.summary_id == summary_id), None)
        return max(mine, key=lambda s: (s.version, s.created_at), default=None)

    # -- runtime writes (non-LLM) ----------------------------------------------------------

    def put_summary(self, record: SummaryRecord) -> None:
        self.summaries[(record.patient_id, record.summary_id)] = record

    def get_case(self, case_id: str) -> Case | None:
        case = self.cases.get(case_id)
        return case.model_copy(deep=True) if case else None

    def put_case(self, case: Case) -> None:
        self.cases[case.case_id] = case.model_copy(deep=True)

    def put_proposal(self, proposal: Proposal) -> None:
        self.proposals[proposal.proposal_id] = proposal

    def get_proposal(self, proposal_id: str) -> Proposal | None:
        return self.proposals.get(proposal_id)

    def put_audit(self, entry: AuditEntry) -> None:
        self.audit.append(entry)

    def export_bundle(self, patient_id: str) -> dict[str, Any]:
        return {
            "profile": self.get_profile(patient_id).model_dump(mode="json"),
            "medications": [m.model_dump(mode="json") for m in self.list_medications(patient_id)],
            "appointments": [a.model_dump(mode="json") for a in self.list_appointments(patient_id)],
            "summaries": [
                s.model_dump(mode="json") for (pid, _), s in self.summaries.items() if pid == patient_id
            ],
        }


class LocalCommitStub:
    """Stand-in for the commit service in local runs and tests. Not a tool, not reachable by agents.

    The real service is a non-LLM Lambda with conditional DynamoDB transactions (spec 5.2 #13).
    """

    def __init__(self, repo: MemoryRepository, now: datetime | None = None):
        self.repo = repo
        self._now = now

    def commit(self, proposal_id: str) -> dict[str, Any]:
        p = self.repo.proposals[proposal_id]
        now = self._now or datetime.now(UTC)
        if p.status == "confirmed":  # idempotent on proposal_id
            return {"status": "confirmed", "appointment_id": p.payload.get("appointment_id")}
        if p.status != "pending" or p.expires_at < now:
            p.status = "expired"
            return {"status": "expired"}
        if p.type == "book":
            provider_id = p.payload["provider_id"]
            slot_start = datetime.fromisoformat(p.payload["slot_start"])
            slot = self.repo.slots.get((provider_id, slot_start))
            if slot is None or slot.status != "open":
                return {"status": "slot_taken"}
            appt_id = f"APT-{uuid.uuid4().hex[:8]}"
            slot.status = "booked"
            slot.appointment_id = appt_id
            self.repo.appointments[(p.patient_id, appt_id)] = Appointment(
                patient_id=p.patient_id,
                appointment_id=appt_id,
                provider_id=provider_id,
                slot_start=slot_start,
                tz=p.payload.get("tz", "UTC"),
                reason_text=p.payload.get("reason_text", ""),
            )
            p.payload["appointment_id"] = appt_id
            p.status = "confirmed"
            return {"status": "confirmed", "appointment_id": appt_id}
        if p.type == "medication":
            med_id = f"MED-{uuid.uuid4().hex[:8]}"
            self.repo.medications.setdefault(p.patient_id, {})[med_id] = Medication(
                patient_id=p.patient_id,
                med_id=med_id,
                confirmed_at=now,
                **{k: v for k, v in p.payload.items() if k in Medication.model_fields and k != "med_id"},
            )
            p.status = "confirmed"
            return {"status": "confirmed", "med_id": med_id}
        if p.type == "cancel":
            key = (p.patient_id, p.payload["appointment_id"])
            appt = self.repo.appointments[key]
            appt.status = "cancelled"
            slot = self.repo.slots.get((appt.provider_id, appt.slot_start))
            if slot:
                slot.status, slot.appointment_id = "open", None
            p.status = "confirmed"
            return {"status": "confirmed"}
        raise NotImplementedError(f"stub does not commit {p.type!r}")
