"""Agent 12: `provider_search_agent`. Filtering and ordering are code. The model only writes `why`.

Filter: specialty, insurance, distance (haversine from patient coordinates), earliest open slot inside the
window (routine up to 7 days, urgent up to 48 h, from config). Order: insurance covered, then earliest slot,
then distance. Top 3. On no match it returns `relaxed` suggestions in priority order (distance, window,
insurance) and never relaxes a filter by itself.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

from pydantic import Field

from common.config import Settings
from common.contracts import (
    Level,
    ProviderOption,
    ProviderSearchResult,
    Relaxation,
    SearchFilters,
    Strict,
)
from common.records import Profile, Provider, Slot
from tools.runtime import SessionContext

from .base import BaseAgent


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dphi, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def default_window_hours(level: Level, s: Settings) -> int:
    return s.urgent_hours if level == Level.URGENT else s.routine_days * 24


@dataclass
class Candidate:
    provider: Provider
    slot: Slot
    distance_km: float | None
    insurance_ok: bool


def select(
    providers: list[Provider],
    slots_for: dict[str, list[Slot]],
    profile: Profile,
    *,
    distance_km: float | None,
    insurance_filter: bool,
) -> list[Candidate]:
    """Deterministic reference implementation. Distance filter applies only where both sides have coordinates."""
    out: list[Candidate] = []
    for p in providers:
        ins_ok = profile.insurance is not None and profile.insurance in p.insurance
        if insurance_filter and not ins_ok:
            continue
        dist: float | None = None
        if None not in (profile.home_lat, profile.home_lon, p.lat, p.lon):
            dist = round(haversine_km(profile.home_lat, profile.home_lon, p.lat, p.lon), 1)  # type: ignore[arg-type]
            if distance_km is not None and dist > distance_km:
                continue
        slots = slots_for.get(p.provider_id, [])
        if not slots:
            continue
        out.append(Candidate(p, min(slots, key=lambda s: s.slot_start), dist, ins_ok))
    out.sort(key=lambda c: (not c.insurance_ok, c.slot.slot_start, c.distance_km if c.distance_km is not None else math.inf))
    return out


class WhyItem(Strict):
    provider_id: str
    why: str = Field(max_length=200)


class WhyOutput(Strict):
    items: list[WhyItem]


class ProviderSearchAgent(BaseAgent):
    agent_id = "provider_search_agent"
    tier = "light"
    temperature = 0.3  # writes one sentence per option

    def search(self, ctx: SessionContext, profile: Profile, filters: SearchFilters | None = None) -> ProviderSearchResult:
        case = ctx.case
        assert case is not None and case.specialty and case.final_level
        s = self.rt.settings
        box = self.toolbox(ctx)
        f = filters or case.filters
        now = self.rt.now()
        start = now + timedelta(minutes=s.min_slot_lead_minutes)
        window = f.window_hours or default_window_hours(case.final_level, s)
        distance = f.distance_km if f.distance_km is not None else s.distance_km
        providers = box.call("query_providers", specialty=case.specialty)

        def candidates(dist: float | None, hours: int, insurance: bool) -> list[Candidate]:
            end = now + timedelta(hours=hours)
            slots = {p.provider_id: box.call("get_open_slots", provider_id=p.provider_id, start=start, end=end) for p in providers}
            return select(providers, slots, profile, distance_km=dist, insurance_filter=insurance)

        found = candidates(distance, window, not f.any_insurance)
        relaxed: list[Relaxation] = []
        if not found:
            # Suggestions in priority order, each evaluated alone against the other current filters. The smallest
            # change that produces a match is suggested, so the user is asked for as little as possible.
            ins = not f.any_insurance
            far = candidates(None, window, ins)
            if far and any(c.distance_km is not None for c in far):
                need = min(c.distance_km for c in far if c.distance_km is not None)
                to = min(math.ceil(need / 5) * 5, 100)
                relaxed.append(
                    Relaxation(filter="distance_km", from_value=f"{distance:g}", to_value=f"{to:g}", would_match=len(candidates(float(to), window, ins)))
                )
            max_hours = 30 * 24
            later = candidates(distance, max_hours, ins)
            if later:
                need_h = min(math.ceil((c.slot.slot_start - now).total_seconds() / 3600) for c in later)
                to_h = min(math.ceil(need_h / 12) * 12, max_hours)
                relaxed.append(
                    Relaxation(filter="window", from_value=f"{window}h", to_value=f"{to_h}h", would_match=len(candidates(distance, to_h, ins)))
                )
            if ins:
                n = len(candidates(distance, window, False))
                if n:
                    relaxed.append(Relaxation(filter="insurance", from_value=profile.insurance or "plan", to_value="any", would_match=n))
            return ProviderSearchResult(options=[], relaxed=relaxed)

        top = found[: s.max_provider_options]
        whys = self._whys(ctx, top, case.lang)
        options = [
            ProviderOption(
                provider_id=c.provider.provider_id,
                name=c.provider.name,
                location=c.provider.location,
                distance_km=c.distance_km,
                slot_start=c.slot.slot_start,
                insurance_ok=c.insurance_ok,
                why=whys.get(c.provider.provider_id, ""),
            )
            for c in top
        ]
        box.call("update_case", field="options", value=options)
        box.call("update_case", field="filters", value=f)
        return ProviderSearchResult(options=options, relaxed=[])

    def _whys(self, ctx: SessionContext, top: list[Candidate], lang: str) -> dict[str, str]:
        from common.llm import LLMError

        try:
            out = self.call_llm(
                ctx,
                WhyOutput,
                lang=lang,
                options=[
                    {
                        "provider_id": c.provider.provider_id,
                        "insurance_covered": c.insurance_ok,
                        "slot_start_utc": c.slot.slot_start.isoformat(),
                        "timezone": c.provider.tz,
                        "distance_km": c.distance_km,
                        "specialty": c.provider.specialty,
                    }
                    for c in top
                ],
            )
        except (LLMError, TimeoutError):
            return {}  # options are still valid. The UI shows the data fields without the sentence.
        return {i.provider_id: i.why.strip() for i in out.items}
