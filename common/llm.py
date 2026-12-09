"""Model access. One narrow interface so agents are testable without Bedrock.

`StrandsLLM` builds a fresh Strands `Agent` per call. That gives every specialist a clean context
(the effect of `preserve_context=False`, spec 3.3) and structured output through a Pydantic schema.
The model handles language and judgment only (P1): callers keep the decisions that must be right in code.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Protocol, TypeVar

from pydantic import BaseModel

from .config import Settings

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseModel)
Tier = Literal["light", "standard"]

PROMPT_DIR = Path(__file__).resolve().parent.parent / "agents" / "prompts"


class LLMError(RuntimeError):
    """Base for model failures. Callers on a safety path fail closed on any LLMError."""


class ModelUnavailable(LLMError):
    """Throttling, timeout or service error after retries."""


class ModelOutputError(LLMError):
    """The model did not return output matching the schema."""


@dataclass(frozen=True)
class ImageData:
    format: str  # png | jpeg | gif | webp
    data: bytes


class LLM(Protocol):
    def structured(
        self,
        *,
        agent_id: str,
        tier: Tier,
        schema: type[T],
        user: str,
        system: str | None = None,
        temperature: float = 0.0,
        tools: Sequence[Any] = (),
        hooks: Sequence[Any] = (),
        images: Sequence[ImageData] = (),
        guardrail: bool = False,
        trace: Mapping[str, str] | None = None,
    ) -> T:
        """Run one agent step and return a validated `schema` instance.

        `user` carries all untrusted data as a JSON object (see `common.text.render_input`).
        `agent_id` selects the system prompt `agents/prompts/<agent_id>.md` unless `system` is given.
        """
        ...


@lru_cache(maxsize=64)
def load_prompt(agent_id: str) -> str:
    path = PROMPT_DIR / f"{agent_id}.md"
    if not path.exists():
        raise FileNotFoundError(f"no system prompt for agent {agent_id!r} at {path}")
    return path.read_text(encoding="utf-8")


class StrandsLLM:
    """Bedrock-backed `LLM` using Strands Agents."""

    def __init__(self, settings: Settings, boto_session: Any | None = None):
        self._settings = settings
        self._boto_session = boto_session
        self._models: dict[tuple[str, float, bool], Any] = {}

    def _model(self, tier: Tier, temperature: float, guardrail: bool) -> Any:
        from strands.models import BedrockModel

        key = (tier, temperature, guardrail)
        if key not in self._models:
            s = self._settings
            cfg: dict[str, Any] = {"model_id": s.model_light if tier == "light" else s.model_standard}
            if s.send_temperature:
                cfg["temperature"] = temperature
            if guardrail and s.guardrail_id:
                cfg["guardrail_id"] = s.guardrail_id
                cfg["guardrail_version"] = s.guardrail_version
            self._models[key] = BedrockModel(
                region_name=s.region, boto_session=self._boto_session, **cfg
            )
        return self._models[key]

    def structured(
        self,
        *,
        agent_id: str,
        tier: Tier,
        schema: type[T],
        user: str,
        system: str | None = None,
        temperature: float = 0.0,
        tools: Sequence[Any] = (),
        hooks: Sequence[Any] = (),
        images: Sequence[ImageData] = (),
        guardrail: bool = False,
        trace: Mapping[str, str] | None = None,
    ) -> T:
        from strands import Agent, ModelRetryStrategy
        from strands.types.exceptions import ModelThrottledException, StructuredOutputException

        agent = Agent(
            name=agent_id,
            model=self._model(tier, temperature, guardrail),
            system_prompt=system if system is not None else load_prompt(agent_id),
            tools=list(tools),
            hooks=list(hooks),
            structured_output_model=schema,
            callback_handler=None,  # no streaming of intermediate agent output to the user
            retry_strategy=ModelRetryStrategy(
                max_attempts=self._settings.model_max_attempts, initial_delay=1, max_delay=8
            ),
            trace_attributes={"agent.id": agent_id, **(trace or {})},
        )
        prompt: Any = user
        if images:
            prompt = [{"text": user}] + [
                {"image": {"format": img.format, "source": {"bytes": img.data}}} for img in images
            ]
        try:
            result = agent(prompt)
        except ModelThrottledException as exc:
            raise ModelUnavailable(f"{agent_id}: model throttled") from exc
        except StructuredOutputException as exc:
            raise ModelOutputError(f"{agent_id}: {exc}") from exc
        except Exception as exc:  # noqa: BLE001 - service and network errors must fail closed
            if type(exc).__module__.startswith(("botocore", "strands", "urllib3", "httpx")):
                raise ModelUnavailable(f"{agent_id}: {exc}") from exc
            raise
        out = result.structured_output
        if out is None:
            raise ModelOutputError(f"{agent_id}: no structured output")
        if not isinstance(out, schema):
            out = schema.model_validate(out)
        return out
