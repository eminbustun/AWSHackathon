# Agent layer (Python)

Implements the agentic parts of [AGENT_SPEC.md](AGENT_SPEC.md). No backend (BFF, commit service, reminder Lambda, IaC) and no frontend.

```bash
uv venv .venv --python 3.13 && uv pip install --python .venv/bin/python -e ".[dev]"
.venv/bin/python -m pytest          # 92 tests, no AWS needed (scripted fake LLM, local KB, in-memory data)
```

## Layout

| Path | Content |
|---|---|
| `agents/` | One module per agent (18 plus `emergency_response`), `prompts/<agent_id>[.step].md` |
| `pathway/care_pathway.py` | Triage to booked visit, interrupts, timeouts, audit of handoffs |
| `pipeline/turn.py` | Turn pipeline: parallel guards, router, output guard, commit callbacks |
| `pipeline/bootstrap.py` | `build_runtime()` and `build_pipeline()` wiring |
| `tools/` | `ToolBox` (the only path to data), permission matrix and policy hook, repositories, KB, lexicon |
| `common/` | Contracts, case state, config, model access (`StrandsLLM`), reviewed safety text loader |
| `safety/`, `data/` | `red_flags.yaml`, `boundary_rules.yaml`, `safety_text.yaml`, `drug_lexicon.json`, `interaction_rules.json` |
| `evals/judge.py` | Offline `eval_judge` |

## Entry points for the backend

- `TurnPipeline.handle_turn(patient_id, message, case_id=None, attachments=None) -> TurnResult`. `patient_id` comes from the auth token.
- `TurnPipeline.after_commit(patient_id, case_id, proposal_id, commit_result)`. The BFF calls it after its non-LLM `commit_proposal`. Runs the summary, the next-slot proposal, or the interaction check.
- `ReminderAgent.compose(ctx, appointment_id, "24h"|"1h")` for the reminder Lambda. Returns `None` for cancelled appointments. The caller sends the result through `BoundaryGuardian.check_output`.
- `Settings.from_ssm(...)` reads `/app/workshop/health-companion/*`. New tables and parameters follow spec section 8.3 and are not created here.
- `commit_proposal` and `schedule_reminders` do not exist in `tools/`. `LocalCommitStub` (tests only) stands in.

## Decisions to know about

- **Care pathway is a Python workflow, not a Strands `Graph`.** This is the fallback named in spec section 16 (spikes 1 and 4). The pathway state lives in `Case` and is persisted per turn, so a pause survives restarts. Nodes are plain methods and can be wrapped as Graph nodes later. Strands is used for model calls, structured output, tools, `@tool`, and `BeforeToolCallEvent` hooks.
- **Specialists as supervisor tools are `@tool` wrappers around our agent classes**, not `Agent.as_tool()`, because most specialists are code plus narrow model calls. Each model call builds a fresh Strands `Agent`, which gives the clean context of `preserve_context=False`.
- **Language fallback.** Spec: low-confidence detection uses the profile language. Here it uses the case's current language once a conversation exists, so a reply such as "no" does not flip an English chat to Arabic. The profile language still applies on the first message.
- **Legacy medications.** `list_medications` falls back to the patient's free-text `medications` only while the medications table has no rows for that patient. Migrate before relying on it.
- **`get_safety_text`** is also granted to the agents that insert catalog text from code (spec lists four). Reviewed text only, read-only.
- No rule in the reference is marked "serious", so no interaction raises urgency today. The path from `serious` to `risk_adjuster` is built and tested only through the rule table.

## Not verified here (needs the day-1 spike with AWS access)

- `StrandsLLM` against Bedrock (`us.anthropic.claude-haiku-5-5` / `sonnet-5-5`), image input, Arabic and Turkish quality.
- `BedrockKnowledgeBase` and `DynamoRepository` against the real KB and tables. Tests use a lexical stand-in over `data/kb-docs`.
- Guardrail id (`HC_GUARDRAIL_ID`) is optional and unset. Create the Standard-tier guardrail first.
- Titan retrieval for Turkish and Arabic queries.

## Needs human review before any real use

- Turkish and Arabic text in `safety/safety_text.yaml`, red-flag and boundary patterns, `drug_lexicon.json`, `interaction_rules.json` (all marked DRAFT).
- Emergency numbers (default 112 for every language is a placeholder), `urgent_hours`, and the guideline gap for "hypertension raises urgency of headache" (spec section 16). The demo's priority raise needs that rule in the KB, or the risk step cites the existing hypertension rule only for chest symptoms.
- The eval datasets (spec section 13) are not written. Only the judge exists.
