"""Runtime configuration (AGENT_SPEC section 14).

Defaults match the spec. Everything can be overridden from environment variables
(`HC_*`) or from SSM parameters under `/app/workshop/health-companion/`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from typing import Any

SSM_PREFIX = "/app/workshop/health-companion/"

# Placeholder until the "which emergency numbers apply" open decision is resolved (spec section 16).
# 112 is the Turkish number and is routed to local emergency services by mobile networks in most
# countries. Override per deployment with HC_EMERGENCY_NUMBER_<LANG> or SSM `emergency-number-<lang>`.
_DEFAULT_EMERGENCY_NUMBERS = {"en": "112", "tr": "112", "ar": "112"}


@dataclass(frozen=True)
class Tables:
    """DynamoDB table names. The first two exist today, the rest follow spec section 8.3."""

    patients: str = "workshop-health-patients"
    providers: str = "workshop-health-providers"
    medications: str = "workshop-health-medications"
    slots: str = "workshop-health-slots"
    appointments: str = "workshop-health-appointments"
    summaries: str = "workshop-health-summaries"
    cases: str = "workshop-health-cases"
    proposals: str = "workshop-health-proposals"
    audit: str = "workshop-health-audit"


@dataclass(frozen=True)
class Settings:
    region: str = "us-west-2"
    model_light: str = "us.anthropic.claude-haiku-5-5"
    model_standard: str = "us.anthropic.claude-sonnet-5-5"

    knowledge_base_id: str = "DPUVGN9HCD"
    kb_data_version: str = "v1"  # bump on re-ingestion to invalidate the knowledge cache
    guardrail_id: str | None = None
    guardrail_version: str = "DRAFT"

    # Care windows (clinical decision pending for urgent_hours, see spec section 16)
    routine_days: int = 7
    urgent_hours: int = 48
    distance_km: float = 15.0
    min_slot_lead_minutes: int = 60
    max_provider_options: int = 3

    # Supervision
    guard_timeout_s: float = 8.0
    node_timeout_s: float = 30.0
    turn_timeout_s: float = 90.0
    max_clarifier_rounds: int = 3
    pathway_resume_minutes: int = 30
    proposal_ttl_minutes: int = 15
    model_max_attempts: int = 3
    # The Claude 5.x profiles reject `temperature` (ValidationException: deprecated). Set true for models that accept it.
    send_temperature: bool = False

    # Knowledge agent budgets
    kb_top_k: int = 6
    kb_max_subquestions: int = 4
    kb_max_rewrite_rounds: int = 2
    kb_max_calls: int = 8

    uploads_bucket: str | None = None
    export_link_ttl_s: int = 900
    tables: Tables = field(default_factory=Tables)

    emergency_numbers: Mapping[str, str] = field(default_factory=lambda: dict(_DEFAULT_EMERGENCY_NUMBERS))

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Settings:
        env = os.environ if env is None else env
        base = cls()
        overrides: dict[str, Any] = {}
        simple = {
            "HC_REGION": ("region", str),
            "HC_MODEL_LIGHT": ("model_light", str),
            "HC_MODEL_STANDARD": ("model_standard", str),
            "HC_KNOWLEDGE_BASE_ID": ("knowledge_base_id", str),
            "HC_KB_DATA_VERSION": ("kb_data_version", str),
            "HC_GUARDRAIL_ID": ("guardrail_id", str),
            "HC_GUARDRAIL_VERSION": ("guardrail_version", str),
            "HC_ROUTINE_DAYS": ("routine_days", int),
            "HC_URGENT_HOURS": ("urgent_hours", int),
            "HC_DISTANCE_KM": ("distance_km", float),
            "HC_UPLOADS_BUCKET": ("uploads_bucket", str),
            "HC_SEND_TEMPERATURE": ("send_temperature", lambda v: v.lower() in {"1", "true", "yes"}),
        }
        for key, (attr, cast) in simple.items():
            if key in env and env[key] != "":
                overrides[attr] = cast(env[key])
        numbers = dict(base.emergency_numbers)
        for lang in numbers:
            val = env.get(f"HC_EMERGENCY_NUMBER_{lang.upper()}")
            if val:
                numbers[lang] = val
        overrides["emergency_numbers"] = numbers
        return replace(base, **overrides)

    @classmethod
    def from_ssm(cls, ssm_client: Any, prefix: str = SSM_PREFIX) -> Settings:
        """Read overrides from SSM. Missing parameters keep their defaults."""
        params: dict[str, str] = {}
        token: str | None = None
        while True:
            kwargs: dict[str, Any] = {"Path": prefix, "Recursive": True, "WithDecryption": True}
            if token:
                kwargs["NextToken"] = token
            page = ssm_client.get_parameters_by_path(**kwargs)
            for p in page.get("Parameters", []):
                params[p["Name"].removeprefix(prefix)] = p["Value"]
            token = page.get("NextToken")
            if not token:
                break
        mapping = {
            "knowledge-base-id": ("knowledge_base_id", str),
            "guardrail-id": ("guardrail_id", str),
            "guardrail-version": ("guardrail_version", str),
            "model-light": ("model_light", str),
            "model-standard": ("model_standard", str),
            "routine-days": ("routine_days", int),
            "urgent-hours": ("urgent_hours", int),
            "distance-km": ("distance_km", float),
            "uploads-bucket": ("uploads_bucket", str),
            "kb-data-version": ("kb_data_version", str),
        }
        base = cls()
        overrides = {attr: cast(params[k]) for k, (attr, cast) in mapping.items() if k in params}
        table_names = {
            name: params[f"{name}-table"]
            for name in Tables.__dataclass_fields__
            if f"{name}-table" in params
        }
        if table_names:
            overrides["tables"] = replace(base.tables, **table_names)
        numbers = dict(base.emergency_numbers)
        for lang in numbers:
            if f"emergency-number-{lang}" in params:
                numbers[lang] = params[f"emergency-number-{lang}"]
        overrides["emergency_numbers"] = numbers
        return replace(base, **overrides)

    def emergency_number(self, lang: str) -> str:
        return self.emergency_numbers.get(lang) or self.emergency_numbers["en"]
