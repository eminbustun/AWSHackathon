"""DynamoDB-backed repository for local runs against the deployed tables and for the runtime.

Table and key layout follows AGENT_SPEC section 8. Not exercised by the unit tests (they use
`MemoryRepository`), so check it in the first spike against the real tables.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from boto3.dynamodb.conditions import Attr, Key

from common.case import Case
from common.config import Settings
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

CASE_TTL = timedelta(hours=24)
PROPOSAL_TTL_AFTER_EXPIRY = timedelta(minutes=15)


def _iso(dt: datetime) -> str:
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _to_ddb(value: Any) -> Any:
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: _to_ddb(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_to_ddb(v) for v in value]
    return value


def _from_ddb(value: Any) -> Any:
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: _from_ddb(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_from_ddb(v) for v in value]
    return value


class DynamoRepository:
    def __init__(self, settings: Settings, boto_session: Any | None = None):
        import boto3

        session = boto_session or boto3.Session(region_name=settings.region)
        ddb = session.resource("dynamodb", region_name=settings.region)
        t = settings.tables
        self._patients = ddb.Table(t.patients)
        self._providers = ddb.Table(t.providers)
        self._medications = ddb.Table(t.medications)
        self._slots = ddb.Table(t.slots)
        self._appointments = ddb.Table(t.appointments)
        self._summaries = ddb.Table(t.summaries)
        self._cases = ddb.Table(t.cases)
        self._proposals = ddb.Table(t.proposals)
        self._audit = ddb.Table(t.audit)

    # -- helpers ---------------------------------------------------------------------------

    @staticmethod
    def _query_all(table: Any, **kwargs: Any) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        while True:
            page = table.query(**kwargs)
            items.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                return [_from_ddb(i) for i in items]
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    # -- reads -----------------------------------------------------------------------------

    def get_profile(self, patient_id: str) -> Profile:
        item = self._patients.get_item(Key={"patient_id": patient_id}).get("Item")
        if not item:
            raise NotFound(patient_id)
        item = _from_ddb(item)
        return Profile(
            patient_id=patient_id,
            name=item.get("name", ""),
            language=item.get("language", "en"),
            conditions=parse_list(item.get("history")),
            allergies=parse_list(item.get("allergies")),
            insurance=item.get("insurance"),
            birth_year=item.get("birth_year"),
            sex=item.get("sex"),
            pregnant=item.get("pregnant"),
            home_lat=item.get("home_lat"),
            home_lon=item.get("home_lon"),
            tz=item.get("tz", "UTC"),
        )

    def list_medications(self, patient_id: str) -> list[Medication]:
        items = self._query_all(self._medications, KeyConditionExpression=Key("patient_id").eq(patient_id))
        if items:
            return [
                Medication(**{**{k: v for k, v in i.items() if k != "class"}, "drug_class": i.get("class")})
                for i in items
            ]
        # Legacy free-text field until medications are migrated (spec 8.2).
        legacy = self._patients.get_item(Key={"patient_id": patient_id}).get("Item", {})
        return [
            Medication(patient_id=patient_id, med_id=f"legacy-{i}", name_display=name, source="legacy")
            for i, name in enumerate(parse_list(legacy.get("medications")))
        ]

    def query_providers(self, specialty: str | None = None) -> list[Provider]:
        # The providers table has no secondary index, so this is a scan (fine for the MVP, spec 2.1).
        kwargs: dict[str, Any] = {}
        if specialty:
            kwargs["FilterExpression"] = Attr("specialty").eq(specialty)
        items: list[dict[str, Any]] = []
        while True:
            page = self._providers.scan(**kwargs)
            items.extend(page.get("Items", []))
            if "LastEvaluatedKey" not in page:
                break
            kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
        out = []
        for raw in map(_from_ddb, items):
            ins = raw.get("insurance", "")
            raw["insurance"] = parse_list(ins) if isinstance(ins, str) else list(ins)
            langs = raw.get("languages", [])
            raw["languages"] = parse_list(langs) if isinstance(langs, str) else list(langs)
            out.append(Provider(**raw))
        return out

    def list_open_slots(self, provider_id: str, start: datetime, end: datetime) -> list[Slot]:
        items = self._query_all(
            self._slots,
            KeyConditionExpression=Key("provider_id").eq(provider_id)
            & Key("slot_start").between(_iso(start), _iso(end)),
            FilterExpression=Attr("status").eq("open"),
        )
        return [Slot(**i) for i in items]

    def list_appointments(self, patient_id: str) -> list[Appointment]:
        items = self._query_all(self._appointments, KeyConditionExpression=Key("patient_id").eq(patient_id))
        return sorted((Appointment(**i) for i in items), key=lambda a: a.slot_start)

    def get_summary(self, patient_id: str, summary_id: str | None = None) -> SummaryRecord | None:
        if summary_id:
            item = self._summaries.get_item(Key={"patient_id": patient_id, "summary_id": summary_id}).get("Item")
            return SummaryRecord(**_from_ddb(item)) if item else None
        items = self._query_all(self._summaries, KeyConditionExpression=Key("patient_id").eq(patient_id))
        records = [SummaryRecord(**i) for i in items]
        return max(records, key=lambda s: (s.version, s.created_at), default=None)

    # -- runtime writes (non-LLM) ----------------------------------------------------------

    def put_summary(self, record: SummaryRecord) -> None:
        self._summaries.put_item(Item=_to_ddb(record.model_dump(mode="json")))

    def get_case(self, case_id: str) -> Case | None:
        item = self._cases.get_item(Key={"case_id": case_id}).get("Item")
        return Case.model_validate_json(item["data"]) if item else None

    def put_case(self, case: Case) -> None:
        self._cases.put_item(
            Item={
                "case_id": case.case_id,
                "patient_id": case.patient_id,
                "data": case.model_dump_json(),
                "graph_state": case.graph_state,
                "ttl": int((datetime.now(UTC) + CASE_TTL).timestamp()),
            }
        )

    def put_proposal(self, proposal: Proposal) -> None:
        self._proposals.put_item(
            Item={
                "proposal_id": proposal.proposal_id,
                "patient_id": proposal.patient_id,
                "data": proposal.model_dump_json(),
                "status": proposal.status,
                "ttl": int((proposal.expires_at + PROPOSAL_TTL_AFTER_EXPIRY).timestamp()),
            }
        )

    def get_proposal(self, proposal_id: str) -> Proposal | None:
        item = self._proposals.get_item(Key={"proposal_id": proposal_id}).get("Item")
        if not item:
            return None
        proposal = Proposal.model_validate(json.loads(item["data"]))
        return proposal.model_copy(update={"status": item.get("status", proposal.status)})

    def put_audit(self, entry: AuditEntry) -> None:
        self._audit.put_item(
            Item=_to_ddb(
                {
                    "patient_id": entry.patient_id,
                    "ts#event_id": f"{entry.ts.isoformat()}#{entry.event_id}",
                    **entry.model_dump(mode="json", exclude={"patient_id", "ts", "event_id"}),
                }
            )
        )

    def export_bundle(self, patient_id: str) -> dict[str, Any]:
        summaries = self._query_all(self._summaries, KeyConditionExpression=Key("patient_id").eq(patient_id))
        return {
            "profile": self.get_profile(patient_id).model_dump(mode="json"),
            "medications": [m.model_dump(mode="json") for m in self.list_medications(patient_id)],
            "appointments": [a.model_dump(mode="json") for a in self.list_appointments(patient_id)],
            "summaries": summaries,
        }
