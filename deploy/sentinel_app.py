"""AgentCore Runtime entrypoint for a single agent: `red_flag_sentinel`.

First deployment target to verify the stack against real Bedrock before shipping the rest.
Payload:  {"message": "...", "recent_turns": ["..."], "conditions": ["..."]}
Response: {"level": "none|possible|emergency", "matched": [...], "quote": "...", "crisis": false}

`patient_id` is not part of the payload: the sentinel needs no patient data. The full runtime will bind it from
the authenticated session (P6).
"""

from __future__ import annotations

import logging
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from bedrock_agentcore.runtime import BedrockAgentCoreApp  # noqa: E402

from agents.red_flag_sentinel import RedFlagSentinel  # noqa: E402
from common.config import Settings  # noqa: E402
from common.llm import StrandsLLM  # noqa: E402
from common.safety_text import SafetyCatalog  # noqa: E402
from tools.lexicon import DrugLexicon  # noqa: E402
from tools.runtime import Runtime, SessionContext  # noqa: E402

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("sentinel_app")

MAX_MESSAGE_CHARS = 4000

_settings = Settings.from_env()
_runtime = Runtime(
    settings=_settings,
    llm=StrandsLLM(_settings),
    repo=None,  # type: ignore[arg-type]  # the sentinel touches no data tables
    kb=None,  # type: ignore[arg-type]
    safety=SafetyCatalog.load(),
    lexicon=DrugLexicon.load(),
    detector=None,  # type: ignore[arg-type]
)
_sentinel = RedFlagSentinel(_runtime)

app = BedrockAgentCoreApp()


@app.entrypoint
def invoke(payload: dict) -> dict:
    message = str(payload.get("message", ""))[:MAX_MESSAGE_CHARS]
    if not message.strip():
        return {"error": "message is required"}
    recent = [str(t)[:MAX_MESSAGE_CHARS] for t in payload.get("recent_turns", [])][-4:]
    conditions = [str(c)[:80] for c in payload.get("conditions", [])][:10]
    ctx = SessionContext(patient_id="anonymous")
    result = _sentinel.assess(ctx, message, recent, conditions=conditions)
    log.info("sentinel level=%s matched=%s", result.level, result.matched)  # never log the message text
    return result.model_dump()


if __name__ == "__main__":
    app.run(port=int(os.environ.get("PORT", "8080")))
