"""Agent 16: `med_photo_agent`. Reads a medication photo with a vision model.

The model call has no tools. Code reads the image (`read_uploaded_image`), resolves names with the lexicon,
and creates proposals. So text printed inside the image is only data and cannot trigger any tool call.
Records what the label prints (`source: label`). Confidence below 0.8 or any unreadable field is not
proposed: it goes to the clarifier. The image is not stored by this agent (24 h lifecycle on the bucket).
"""

from __future__ import annotations

from pydantic import Field

from common.contracts import MedItem, MedPhotoResult, Missing, Strict
from common.llm import LLMError
from tools.runtime import SessionContext
from tools.toolbox import PermissionDenied, ToolError

from .base import BaseAgent

MIN_CONFIDENCE = 0.8


class LabelItem(Strict):
    name_as_printed: str = Field(max_length=120)
    strength: str | None = Field(default=None, max_length=40)
    form: str | None = Field(default=None, max_length=40)
    directions_on_label: str | None = Field(default=None, max_length=200)
    confidence: float = Field(ge=0, le=1)
    unreadable_fields: list[str] = Field(default_factory=list, max_length=6)


class LabelRead(Strict):
    items: list[LabelItem] = Field(default_factory=list, max_length=6)


class MedPhotoAgent(BaseAgent):
    agent_id = "med_photo_agent"
    tier = "standard"
    temperature = 0.0

    def extract(self, ctx: SessionContext, s3_key: str) -> MedPhotoResult | None:
        """Returns None when the photo cannot be read at all. The caller shows `photo_unreadable` and offers chat."""
        box = self.toolbox(ctx)
        try:
            image = box.call("read_uploaded_image", s3_key=s3_key)
        except (ToolError, PermissionDenied):
            return None
        try:
            read = self.call_llm(ctx, LabelRead, images=[image], note="Read the medication label in the attached image.")
        except (LLMError, TimeoutError):
            return None
        if not read.items:
            return None

        items: list[MedItem] = []
        missing: list[Missing] = []
        proposal_ids: list[str] = []
        for it in read.items:
            info = box.call("lookup_drug", name=it.name_as_printed)
            item = MedItem(
                name_as_printed=it.name_as_printed,
                name=it.name_as_printed,
                generic=info.generic if info else None,
                drug_class=info.primary_class if info else None,
                strength=it.strength,
                form=it.form,
                directions_on_label=it.directions_on_label,
                confidence=it.confidence,
                unreadable_fields=it.unreadable_fields,
                status="active" if info else "unverified",
                source="label",
            )
            items.append(item)
            if it.confidence < MIN_CONFIDENCE or it.unreadable_fields:
                fields = ",".join(it.unreadable_fields) or "name"
                missing.append(Missing(field=f"{it.name_as_printed}:{fields}", why="low confidence or unreadable label text", priority=1))
                continue
            proposal = box.call(
                "propose_medication",
                payload={
                    "name_display": it.name_as_printed,
                    "generic": item.generic,
                    "drug_class": item.drug_class,
                    "strength": it.strength,
                    "form": it.form,
                    "source": "label",
                    "status": item.status,
                    "confidence": it.confidence,
                    "source_image_key": s3_key,
                },
            )
            proposal_ids.append(proposal.proposal_id)
        return MedPhotoResult(items=items, missing=missing, proposal_ids=proposal_ids)
