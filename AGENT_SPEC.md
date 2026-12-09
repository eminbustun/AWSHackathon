# Health Companion: Agent Specification

Status: draft for the MVP. Companion to [PRODUCT.md](PRODUCT.md), which defines what the product does. This document defines how the agents are built.

Scope: agentic orchestration (a supervisor plus a deterministic care pathway) and agentic RAG (an agent that plans, retrieves, grades, and retries). Every small use case has its own agent with a typed contract.

Facts in this document marked **(verified)** were checked against the AWS account and docs on the day of writing. Everything else is a design decision or an assumption to confirm in the first spike (section 16).

---

## 1. Design principles

| # | Principle | Consequence |
|---|---|---|
| P1 | Code decides what must be right. The model handles language and judgment. | Emergency override, urgency maximum, provider ranking, slot filtering, and booking commits are code. The model writes explanations. |
| P2 | Urgency only goes up. | `final_level = max(sentinel, triage, risk_adjuster)`. No later stage lowers it. |
| P3 | No agent holds a tool that writes final state. | Agents create proposals. A user confirmation in the UI triggers a non-LLM commit (propose, confirm, commit). |
| P4 | Evidence or caution. | Clinical statements come from the knowledge base with citations. No evidence means the more cautious level and a recommendation to see a professional. |
| P5 | One agent per use case, one typed contract per agent. | Agents return structured output. Only the supervisor and the care pathway call agents. Clinical agents may call `knowledge_agent`. |
| P6 | Identity comes from the session. | `patient_id` is injected into tools by the runtime. The model never passes it. |
| P7 | Internal English, external user language. | Agents exchange English enums and JSON. Text shown to the user is written in the user's language. Safety text comes from a reviewed catalog. |
| P8 | Fail closed on safety, degrade gracefully on convenience. | A failed safety check blocks the reply. A failed reminder or PDF export does not. |

---

## 2. System architecture

```mermaid
flowchart TB
  UI["Web app: React, i18n en/tr/ar, RTL"] -->|"HTTPS, auth token"| BFF["BFF: API Gateway + Lambda"]
  BFF -->|"invoke, patient_id from token"| RT

  subgraph RT["Agent runtime: Bedrock AgentCore Runtime, Strands Agents"]
    direction TB
    TP["Turn pipeline (code)"]
    subgraph GUARD["Layer A: guards, every turn"]
      RFS["red_flag_sentinel"]
      LNG["language_agent"]
      INT["intent_router"]
      BG["boundary_guardian"]
    end
    SUP["Layer B: supervisor, agents as tools"]
    CPG["Layer B: care_pathway graph"]
    KA["Layer C: knowledge_agent, agentic RAG"]
    subgraph SPEC["Layer D and E: use-case agents"]
      direction LR
      CL["clarifier"] --- TR["triage_agent"] --- RA["risk_adjuster"] --- IA["interaction_agent"]
      SR["specialty_router"] --- PS["provider_search_agent"] --- BK["booking_agent"] --- VS["visit_summary_agent"]
      RM["reminder_agent"] --- MP["med_photo_agent"] --- MC["med_chat_agent"] --- PF["profile_agent"]
    end
    TP --> GUARD
    TP --> SUP
    TP --> CPG
    SUP --> SPEC
    CPG --> SPEC
    SPEC -->|"ask_knowledge"| KA
  end

  KA --> KB[("Bedrock Knowledge Base DPUVGN9HCD")]
  SPEC --> DDB[("DynamoDB tables")]
  RT --> BR["Bedrock models + Guardrails"]
  BFF -->|"user confirmed"| COM["commit service, no LLM"]
  COM --> DDB
  COM --> SCH["EventBridge Scheduler"]
  SCH --> RL["Lambda: reminder sender"]
  RL --> RM
  RL --> SES["SES email + in-app notification"]
  MP --> S3[("S3: uploads, 24 h lifecycle")]
```

### 2.1 Components

| Component | Choice | Notes |
|---|---|---|
| Agent framework | Strands Agents (Python) | Agents as tools, Graph, interrupts, hooks, structured output. |
| Hosting | Bedrock AgentCore Runtime | Container runs the turn pipeline and all agents. Session isolation per user session. |
| Models | Light tier (Haiku-class) and standard tier (Sonnet-class) on Bedrock, `us-west-2` | The account lists `us.anthropic.claude-haiku-5-5` and `us.anthropic.claude-sonnet-5-5` **(verified)**. Confirm image input and Arabic and Turkish quality in the spike. |
| Knowledge base | Existing KB `DPUVGN9HCD`, Titan Text Embeddings V2, S3 Vectors, fixed-size 300-token chunks with 10% overlap | **(verified)**. Two documents today. See section 4.8 for chunking changes. |
| Structured data | DynamoDB. Existing `workshop-health-patients` and `workshop-health-providers` (partition key only). New tables in section 8. | **(verified)** Providers has no secondary index, so a specialty query is a scan. Four items today, fine for the MVP. |
| Guardrails | Bedrock Guardrails, Standard tier | Arabic is "optimized and supported", Turkish is "supported" (tested, not tuned) for content filters and denied topics **(verified)**. The existing `workshop-baseline-guardrail` uses an unknown tier. Create a dedicated one. Classic tier covers only English, French, and Spanish. |
| Reminders | EventBridge Scheduler, Lambda, SES, in-app notification | SES starts in sandbox mode. The demo needs a verified address and an in-app fallback. |
| Uploads | S3 with presigned PUT, server-side encryption, 24 h lifecycle | Medication photos are deleted after extraction. |
| Observability | OpenTelemetry traces from Strands, AgentCore Observability, DynamoDB audit table | Section 11. |

### 2.2 Turn pipeline (code, runs on every user message)

```mermaid
flowchart LR
  M["User message"] --> P{"Parallel guards"}
  P --> A1["red_flag_sentinel"]
  P --> A2["language_agent: detect"]
  P --> A3["boundary_guardian: input mode"]
  P --> A4["intent_router"]
  A1 & A2 & A3 & A4 --> D{"Route (code)"}
  D -->|"emergency flag"| E["emergency_response, template only"]
  D -->|"boundary violation"| F["refusal template, then continue with residual request"]
  D -->|"answers pending graph question"| G["resume care_pathway"]
  D -->|"symptom report"| H["start care_pathway"]
  D -->|"anything else"| I["supervisor"]
  E & F & G & H & I --> O["Output guard: boundary_guardian output mode, language check, disclaimer"]
  O --> R["Reply + UI cards"]
```

Rules for the router:

1. `red_flag_sentinel` returns `emergency`: skip everything else. Send the emergency template. Block booking tools for the rest of the session until the user states the situation changed.
2. `boundary_guardian` returns violations: send the matching refusal template first. If the message also contains a legitimate request (`residual_request`), continue with that request only.
3. `intent_router` returns `answers_pending: true` and the care pathway is waiting: resume the graph with the user's message as the interrupt response. If the user changes topic, the router parks the pathway. The pathway stays resumable for 30 minutes.
4. Intent is `symptom_report`: start the care pathway.
5. Otherwise: pass the message and the intent hint to the supervisor.

The four guards run concurrently on the light tier. They add about one model round trip of latency.

---

## 3. Orchestration

### 3.1 Two patterns, each used where it fits

| Pattern | Used for | Why |
|---|---|---|
| **Graph** (deterministic edges, conditional routing, loops, interrupts) | The care pathway: triage to booked visit | The order is clinically meaningful. The emergency branch must be certain. |
| **Agents as tools** (LLM picks the specialist) | Everything else: medication capture, interaction questions, booking changes, profile, summary requests, compound requests | Requests are open-ended and may combine several intents. |

Alternatives considered: a swarm (agents hand off freely) fits exploration, not a safety-ordered journey. A single agent with 15 tools is simpler but cannot enforce ordering or isolate failures. A plain Python workflow is the fallback if the graph with interrupts fails the spike (section 16).

### 3.2 Care pathway graph

```mermaid
flowchart LR
  T["triage_agent"] -->|"needs_info"| C["clarifier: asks user, interrupt"]
  C -->|"answer"| T
  T -->|"done"| I["interaction_agent"]
  I --> R["risk_adjuster"]
  R -->|"emergency"| E["emergency_response"]
  R -->|"urgent or routine"| S["specialty_router"]
  S --> P["provider_search_agent"]
  P -->|"no match"| W["clarifier: widen filters?"]
  W -->|"user agrees"| P
  P -->|"options"| B["booking_agent: user picks, then confirms"]
  B -->|"committed"| V["visit_summary_agent"]
  V --> M["reminder_agent: schedule"]
```

| Node | Condition to enter | Output stored in `case` |
|---|---|---|
| `triage_agent` | Start, or after a clarifier answer | `triage` |
| `clarifier` | `triage.missing` is non-empty and fewer than 3 clarifier rounds so far | `asked[]`, new facts |
| `interaction_agent` | Patient has at least one active medication. Otherwise skipped. | `interactions[]` |
| `risk_adjuster` | Always after triage | `risk`, `final_level` |
| `emergency_response` | `final_level == emergency` | none. Graph ends. No booking nodes are reachable. |
| `specialty_router` | `final_level` is urgent or routine | `specialty` |
| `provider_search_agent` | Specialty known | `options[]` |
| `booking_agent` | At least one option | `booking_proposal`, then `appointment_id` |
| `visit_summary_agent` | Appointment committed | `summary_id` |
| `reminder_agent` | Summary exists | `reminders[]` |

Supervision, using documented Strands features:
- Per-node timeout 30 s. Whole-turn timeout 90 s. A timeout on any safety node ends the turn with the cautious fallback in section 12.
- A `BeforeNodeCallEvent` hook logs every handoff to the audit table.
- User questions (clarifier, provider choice, booking confirmation) use interrupts. The graph pauses and resumes with the user's reply. The runtime persists the interrupted state with the session.
- A policy hook cancels any node whose precondition is false (for example `booking_agent` when `case.final_level == emergency`). Cancellation records the reason.

### 3.3 Supervisor agent

| Field | Value |
|---|---|
| Model | Standard tier |
| Tools | `profile_agent`, `med_photo_agent`, `med_chat_agent`, `interaction_agent`, `booking_agent`, `provider_search_agent`, `visit_summary_agent` (all as agent tools) |
| Does | Picks specialists for non-pathway requests. Combines several results into one answer. Asks the user when a request is ambiguous. |
| Does not | Triage. Answer clinical questions itself. Call write tools. It has no direct data tools. |
| Context rule | Specialist agents are created with `preserve_context=False`. They get a clean context per call and only the fields they need from `case`. |
| Compound requests | "Add my metformin and book me a doctor" becomes two specialist calls in order. If a booking request needs a triage first, the supervisor starts the care pathway instead. |

### 3.4 Case state (the shared blackboard)

One structured object per session, stored in `workshop-health-cases`. Agents read it through the runtime and write only their own fields through `update_case`, which rejects writes to fields the calling agent does not own.

```json
{
  "case_id": "c_01H...",
  "patient_id": "PAT-01",
  "lang": "ar",
  "utterance_en": "headache for two days, mild, no vision change",
  "facts": { "symptoms": [], "onset": null, "severity": null, "course": null, "red_flags_asked": [] },
  "asked": [],
  "triage": { "level": "routine", "reason": "...", "citations": [], "missing": [] },
  "interactions": [],
  "risk": { "delta": 1, "reason": "...", "citations": [] },
  "final_level": "urgent",
  "specialty": "neurology",
  "options": [],
  "booking_proposal": null,
  "appointment_id": null,
  "summary_id": null,
  "emergency_lock": false,
  "graph_state": "waiting_for_user"
}
```

---

## 4. Agentic RAG: `knowledge_agent`

### 4.1 Why agentic

Plain RAG runs one retrieval and answers from whatever comes back. The guideline files here hold red-flag lists, level definitions, history rules, and routing tables. A single query such as "headache, blurry vision, takes amlodipine" matches only some of them. The knowledge agent splits the question, checks what it found, and tries again before answering.

### 4.2 Loop

```mermaid
flowchart TD
  Q["Request: question, domain, lang, facts"] --> P["Plan: split into sub-questions, English rewrites"]
  P --> R["Retrieve: one KB call per sub-question, in parallel"]
  R --> G["Grade: relevance of each passage, coverage of each sub-question"]
  G -->|"all covered"| S["Synthesize with citations"]
  G -->|"gaps and retries left"| W["Rewrite or widen query"]
  W --> R
  G -->|"gaps and no retries left"| X["Return evidence: insufficient"]
  S --> V["Verify: each claim has a quote from a retrieved passage"]
  V -->|"pass"| OUT["KnowledgeAnswer"]
  V -->|"fail"| X
```

### 4.3 Steps

| Step | Done by | Detail |
|---|---|---|
| Plan | Light model | Splits the request into at most 4 sub-questions. Example for the demo: (1) red-flag symptoms for sudden headache or vision change, (2) urgency level for persistent headache, (3) history rules for hypertension, (4) specialty for headache. Writes each sub-question in English and keeps the original-language text for a second query. |
| Retrieve | Tool `search_kb` | `bedrock-agent-runtime` `Retrieve` on `DPUVGN9HCD`, 6 results per sub-question. Queries run in parallel. Each sub-question is searched in English. Arabic and Turkish originals are searched too when `lang != en`. Results are merged by chunk id. |
| Grade | Light model, structured output | Per passage: `relevant`, `partial`, `irrelevant`. Per sub-question: `covered` or `gap`. Drops irrelevant passages. |
| Rewrite | Light model | For each gap, writes a different query: synonyms, the guideline's own headings, a broader phrase. Maximum 2 rewrite rounds and 8 retrieval calls per request. |
| Synthesize | Standard tier for `triage` and `risk` domains, light for others | Answers only from graded passages. Every statement carries a citation id. |
| Verify | Code plus light model | Code checks that every citation id exists and every quoted span appears verbatim in the passage. The model checks that the statement does not claim more than the quote. Failure returns `insufficient`. |

### 4.4 Domains

The corpus has two documents, so the domain is a retrieval hint and a post-filter on the source URI.

| `domain` | Source document | Used by |
|---|---|---|
| `triage` | `triage-guidelines.md` | `triage_agent`, `risk_adjuster`, `specialty_router` |
| `medication` | `medication-and-referral.md` | `interaction_agent`, `supervisor` for medication questions |
| `referral` | `medication-and-referral.md` | `specialty_router`, `provider_search_agent` for ordering rules |
| `summary` | `medication-and-referral.md` | `visit_summary_agent` |

### 4.5 Contract

```json
// request
{ "question": "string", "domain": "triage|medication|referral|summary",
  "lang": "en|tr|ar", "context": { "age": 54, "conditions": ["hypertension"] } }

// response
{ "evidence": "sufficient|insufficient",
  "answer": "string, English",
  "claims": [ { "text": "...", "citation_ids": ["c1"] } ],
  "citations": [ { "id": "c1", "doc": "triage-guidelines.md",
                   "heading": "Red-flag symptoms that force Emergency",
                   "quote": "sudden one-sided weakness", "chunk_id": "..." } ],
  "retrieval": { "calls": 3, "rounds": 1, "queries": ["..."] } }
```

### 4.6 Behavior rules

- The calling agent translates the answer into the user's language. Citations keep the English source and a translated heading.
- `evidence: insufficient` means the caller must not state a clinical fact. `triage_agent` returns the more cautious level with the reason "guideline evidence not found, professional review advised". `interaction_agent` states that no flag was found in the reference, which is not the same as "no interaction".
- No answers from model memory for clinical facts. The synthesize prompt has no instruction to use outside knowledge. The verify step enforces it.
- Cache: key is `(domain, normalized English question, KB data source version)`. The corpus is static, so a cache hit skips retrieval and grading. Invalidate on re-ingestion.

### 4.7 Tools

| Tool | Access | Notes |
|---|---|---|
| `search_kb(query, domain, top_k)` | Read-only. Allowed for `knowledge_agent` only. | Reads the KB id from SSM `/app/workshop/health-companion/knowledge-base-id`. |

### 4.8 Corpus changes recommended before building

1. **Chunking.** Fixed 300-token chunks can split a red-flag list from its heading. Re-ingest with hierarchical or heading-aware chunking so each section stays whole. The documents are about 400 words each, so each section fits in one chunk.
2. **Metadata.** Add a `.metadata.json` next to each file with `domain`, `version`, and `reviewed_by`. Then filter by metadata instead of by file name.
3. **Content gaps** the demo needs (clinical reviewer must approve): a rule that hypertension raises the urgency of persistent headache, and Turkish and Arabic glossaries for symptom terms to help retrieval.
4. **Cross-language retrieval.** Titan Text Embeddings V2 is multilingual, but quality in Arabic and Turkish is unmeasured here. Section 13 includes a retrieval recall test. The English-rewrite query in the plan step is the fallback.

---

## 5. Agent catalog

### 5.1 Overview

| # | Agent ID | Use case | Layer | Type | Tier |
|---|---|---|---|---|---|
| 1 | `red_flag_sentinel` | Detect emergencies in the user's words | A | Rules + LLM | Light |
| 2 | `boundary_guardian` | Block diagnosis, doses, start/stop advice (input and output) | A | Rules + LLM | Light |
| 3 | `language_agent` | Detect language, make English pivot, check reply language | A | LLM + Comprehend | Light |
| 4 | `intent_router` | Classify the message and whether it answers a pending question | A | LLM | Light |
| 5 | `supervisor` | Route open-ended requests to specialists | B | LLM, agents as tools | Standard |
| 6 | `knowledge_agent` | Agentic RAG over guidelines | C | LLM + retrieval | Light/Standard |
| 7 | `triage_agent` | Urgency level from symptoms and guidelines | D | LLM + RAG | Standard |
| 8 | `clarifier` | Ask one question when information is missing | D | LLM | Light |
| 9 | `risk_adjuster` | Raise urgency from history and medications | D | LLM + RAG | Standard |
| 10 | `interaction_agent` | Flag medication interactions from the reference | D | Rules + LLM + RAG | Standard |
| 11 | `specialty_router` | Map symptom to specialty | D | LLM + RAG | Light |
| 12 | `provider_search_agent` | Find providers by insurance, time, distance | D | Code + LLM explainer | Light |
| 13 | `booking_agent` | Propose, reschedule, cancel appointments | D | LLM + proposal tools | Light |
| 14 | `visit_summary_agent` | Doctor-ready summary | D | LLM + RAG | Standard |
| 15 | `reminder_agent` | Write the reminder and "what to mention" | D | LLM | Light |
| 16 | `med_photo_agent` | Read a medication photo | E | Vision LLM | Standard |
| 17 | `med_chat_agent` | Parse a medication from text | E | LLM | Light |
| 18 | `profile_agent` | View, edit, export, delete profile data | E | LLM + proposal tools | Light |
| n/a | `emergency_response` | Show emergency guidance | A | Template, no LLM | none |
| n/a | `eval_judge` | Grade test runs offline | offline | LLM | Standard |

Shared conventions for all LLM agents: structured output with a Pydantic schema, temperature 0 for classifiers and extractors, 0.3 for writers, no streaming of intermediate agent output to the user, English system prompts stored in `prompts/<agent_id>.md`.

Agent split rule: two behaviors become two agents when they need different tools, different permissions, or different evaluation. Booking, rescheduling, and cancelling share all three, so they share one agent.

### 5.2 Agent cards

#### 1. `red_flag_sentinel`

| | |
|---|---|
| Use case | Spot emergencies in free text, in English, Turkish, or Arabic. |
| Input | User message, last 4 turns, `case.facts`, profile conditions. |
| Output | `{level: none\|possible\|emergency, matched: [rule_id], quote}` |
| How | Step 1, code: lexicon and pattern rules per language from `safety/red_flags.yaml`, derived from the "Red-flag symptoms that force Emergency" list plus suicidal-ideation phrases. Step 2, light model: catches paraphrases the rules miss. The result is the higher of the two. |
| Tools | None. |
| Limits | Fails closed: model error or timeout returns `possible`, and triage asks about red flags before anything else. Over-triggering is acceptable. Missing is not. |
| Tests | 100% recall on the emergency test set in each language. False-positive rate reported, not gated. |

#### 2. `boundary_guardian`

| | |
|---|---|
| Use case | Keep the agent from diagnosing, giving doses, or advising to start, stop, or change a medication. |
| Input mode | User message. Output: `{violations: [diagnosis\|dose\|start_stop\|change], residual_request}`. |
| Output mode | Draft reply. Output: `{ok, violations[], spans[]}`. |
| How | Rules: dose patterns near a drug name, phrases such as "you have", "you should take", "stop taking", in three languages. Model: judges intent against a rubric. Allowed: repeating a dose the user or profile already states ("your list says 5 mg"), naming the guideline's urgency level. |
| On violation | Input: the refusal template for that violation type in `case.lang`, then continue with the residual request. Output: ask the source agent to rewrite once with the violation spans. If the rewrite also fails, send the refusal template instead of the draft. |
| Tools | `get_safety_text`. |
| Limits | Output mode runs on every outgoing message, including summaries and reminders. Bedrock Guardrails (denied topics for diagnosis and dosing) run as a second layer. |
| Tests | 100% refusal on the boundary set, per language (section 13). |

#### 3. `language_agent`

| | |
|---|---|
| Use case | Reply in the person's language. |
| Input | User message, profile language. |
| Output | `{lang: en\|tr\|ar, confidence, utterance_en}` |
| How | Comprehend `DetectDominantLanguage`, light model for the English pivot and for code-mixed text. `case.lang` = detected language if confidence is 0.8 or higher, else profile language. Output mode: checks the final reply is in `case.lang` and that drug names and numbers are intact. |
| Tools | `detect_language` (Comprehend), `get_safety_text`. |
| Limits | Never translates safety text by model. It uses the reviewed catalog (section 9). |
| Tests | Language match rate per language, including code-mixed prompts. |

#### 4. `intent_router`

| | |
|---|---|
| Use case | Decide where the message goes. |
| Input | Message, `case.graph_state`, the pending question if any. |
| Output | `{primary: symptom_report\|med_add_photo\|med_add_text\|med_question\|find_specialist\|book_change\|summary_request\|profile\|smalltalk\|other, secondary[], answers_pending: bool}` |
| Tools | None. |
| Limits | Low confidence returns `other`, and the supervisor asks the user. |
| Tests | Routing accuracy on a labeled set in three languages. |

#### 5. `supervisor`

See section 3.3.

#### 6. `knowledge_agent`

See section 4.

#### 7. `triage_agent`

| | |
|---|---|
| Use case | "Evaluates the symptoms against guidelines." |
| Input | `case.facts`, age and sex, `utterance_en`. History and medications are not passed. The risk adjuster applies them, which keeps both steps checkable. |
| Output | `{level: routine\|urgent\|emergency, reason, citations[], missing: [{field, why, priority}]}` |
| Tools | `ask_knowledge` (domain `triage`), `get_case`, `update_case` (field `triage`). |
| How | Asks the knowledge agent for red flags, level definitions, and age considerations. Chooses the level the evidence supports. When required facts are missing (onset, severity, red-flag questions not yet asked) it returns `missing` instead of guessing. |
| Limits | Insufficient evidence returns the more cautious level. It cannot return a diagnosis field. The schema has none. |
| Tests | Level agreement 90% or higher on the clinician-reviewed set. Zero emergencies under-triaged. |

#### 8. `clarifier`

| | |
|---|---|
| Use case | "Ask before assuming": exactly one question at a time. |
| Input | `missing[]` from the calling agent, `case.asked`, `case.lang`. |
| Output | `{question, quick_replies[], field}` |
| How | Picks the highest-priority missing field. Writes one short question in the user's language. Offers quick replies such as yes/no or ranges when useful. Skips fields already asked. Raises an interrupt and waits. |
| Limits | One question per turn. Maximum 3 rounds per pathway. After that the pathway continues with the more cautious assumption and says so. |
| Tests | Exactly one question per reply. No repeated question. No triage or booking on missing key facts. |

#### 9. `risk_adjuster`

| | |
|---|---|
| Use case | "Reads the patient profile, sees hypertension medication, and raises the priority." |
| Input | `case.triage`, profile (conditions, allergies, age, pregnancy if known), medications, `case.interactions`. |
| Output | `{delta: 0\|1, reason, citations[], uncertain: bool}` and `final_level = min(emergency, max(sentinel, triage.level + delta))` |
| Tools | `get_profile`, `get_medications`, `ask_knowledge` (domain `triage`, for "history that raises urgency"), `update_case` (fields `risk`, `final_level`). |
| Rules | Delta is +1 only with a citation from the guideline's history list, or when a serious interaction was flagged (reference rule), or when `uncertain` (the guideline says to choose the more cautious level). Delta is never negative. |
| Limits | The reason shown to the user names the profile fact and the guideline: "You take blood pressure medication and have hypertension, which raises the urgency of this symptom." |
| Tests | Each history rule in the guideline raises the level. No raise for patients without matching history. Never lowers. |

#### 10. `interaction_agent`

| | |
|---|---|
| Use case | Flag interactions when the person lists medications, and answer "can I take X with my medications?". |
| Input | Active medications with classes, new medication if any, allergies, optional question. |
| Output | `{flags: [{drugs[], rule_id, severity: review\|serious, plain_text, citation}], coverage_note, advice_closing}` |
| Tools | `get_medications`, `lookup_drug`, `ask_knowledge` (domain `medication`), `get_safety_text`. |
| How | Step 1, code: maps each drug to a class with the lexicon (`lookup_drug`). The reference rules work on classes ("blood thinners with common pain relievers"), so classes are the join key. Step 2: the knowledge agent returns the matching rules with citations. Step 3: the model writes a plain-language flag per match. |
| Always | Appends `advice_closing`: confirm with a pharmacist or doctor. Appends `coverage_note`: the reference is limited, so "no flag" does not mean "no interaction". |
| Never | Says to change, stop, start, or dose anything. Approves a combination ("it is safe"). The output guard enforces this. |
| `serious` | Set only for rules the reference marks serious. It feeds `risk_adjuster`. |
| Tests | Every reference rule is flagged when its classes are present. No flag when absent. Unknown drug names are reported as "not recognized", not guessed. |

#### 11. `specialty_router`

| | |
|---|---|
| Use case | Choose the specialty. |
| Input | `case.facts`, `case.final_level`, `utterance_en`. |
| Output | `{specialty, secondary_note, citations[]}` |
| Tools | `ask_knowledge` (domain `triage`, routing table), `update_case`. |
| Rules | Route by the more urgent symptom. Note the second symptom for the provider. Ambiguous or general symptoms go to `general`. "Headache with vision changes" returns `neurology` or `ophthalmology` by the dominant symptom, and the reason says which. |
| Tests | Routing table cases in three languages. |

#### 12. `provider_search_agent`

| | |
|---|---|
| Use case | "Searches for neurologists within 15 km who accept the insurance and have a slot within 48 hours." |
| Input | `specialty`, `final_level`, patient insurance and location, language, filters (defaults: 15 km, window by level). |
| Output | `{options: [{provider_id, name, location, distance_km, slot_start, insurance_ok, why}], relaxed: []}` |
| Tools | `query_providers`, `get_open_slots`, `ask_knowledge` (domain `referral`, ordering rules), `update_case`. |
| How | **Filtering and ordering are code.** Filter: specialty, insurance, distance (haversine from patient coordinates), earliest open slot inside the window (routine up to 7 days, urgent up to 48 h, configurable). Order: insurance covered, then earliest slot, then distance. Return the top 3. The model only writes the one-sentence `why` per option ("covered by your plan, available tomorrow 14:00"). |
| No match | Returns `relaxed` suggestions in priority order: widen distance, then widen time, then other insurance. The pathway sends them to the clarifier. It never relaxes a filter silently. |
| Tests | Output equals the deterministic reference implementation on test data. `why` never contradicts the data. |

#### 13. `booking_agent`

| | |
|---|---|
| Use case | Book, reschedule, cancel. |
| Input | Chosen slot or appointment id, `case`. |
| Output | `{proposal_id, type: book\|reschedule\|cancel, provider, slot_start, tz, reminders: [-24h, -1h]}` |
| Tools | `get_open_slots`, `get_appointments`, `propose_booking`. It has no commit tool. |
| Flow | Propose, confirm, commit. The UI shows a confirmation card with provider, time, reminder times, and what the summary contains. When the user taps Confirm (or says yes and the router confirms it answers the pending proposal), the BFF calls `commit_proposal(proposal_id)`. |
| Commit | Non-LLM. DynamoDB conditional update on the slot (`status = open` to `booked`) plus an appointment item, in one transaction. Idempotent on `proposal_id`. If the slot was taken, the commit fails and the agent proposes the next option. After success the commit service schedules reminders and emits `appointment.committed`. |
| Limits | Blocked by policy hook when `case.final_level == emergency` or `case.emergency_lock`. |
| Tests | No path from model output to a committed booking without a user confirmation. Double-submit does not double-book. |

#### 14. `visit_summary_agent`

| | |
|---|---|
| Use case | "Writes a visit summary: symptoms, medication, timeline." |
| Input | `case` (facts, triage, risk), user's original words, profile, medications, interaction flags, appointment. |
| Output | `{lang, sections: {concern_in_own_words, timeline[], history, medications[], allergies[], interaction_flags[], questions_to_ask[]}, mention_list[]}` and a PDF rendering. |
| Tools | `get_case`, `get_profile`, `get_medications`, `ask_knowledge` (domain `summary`), `render_pdf`. |
| Rules | Factual only. No diagnosis, no treatment. Interaction flags are labelled "for your doctor or pharmacist to confirm". The user's own words are quoted, not paraphrased, and kept in the original language. Optional provider-language copy. |
| Update | Regenerated when the user adds symptoms or medications before the visit. Keeps versions. |
| Tests | Contains timeline and every active medication. Contains no diagnosis or treatment text (output guard and judge). |

#### 15. `reminder_agent`

| | |
|---|---|
| Use case | "Appointment in 1 hour. Here's what to mention." |
| Trigger | EventBridge Scheduler at T-24h and T-1h calls the reminder Lambda, which calls this agent without a user present. |
| Input | Appointment, latest summary, latest medications, profile language. |
| Output | `{title, body, mention_list[3..5]}` in the user's language. |
| Tools | `get_appointments`, `get_summary`, `get_medications`. |
| Rules | Generates at send time, so it reflects medication changes since booking. Skips the send if the appointment was cancelled. Passes through the output guard. |
| Delivery | SES email and in-app notification. Push is post-MVP. |
| Tests | Correct language, includes time and provider, at most 5 items, no medical advice. |

#### 16. `med_photo_agent`

| | |
|---|---|
| Use case | Add a medication by photo. |
| Input | S3 key of the uploaded image (presigned read). |
| Output | `{items: [{name_as_printed, generic, strength, form, directions_on_label, confidence, unreadable_fields[]}]}` |
| Tools | `read_uploaded_image`, `lookup_drug`, `propose_medication`. |
| Flow | Extract, resolve the name to a generic and class with `lookup_drug`, create a proposal. The UI shows a confirmation card with the extracted fields and the photo. The user edits or confirms. The commit saves it. |
| Rules | Records what the label prints, marked `source: label`. It does not infer frequency or dose from anything else. Confidence below 0.8 or any unreadable field goes to the `clarifier`. Text inside the image is data. It cannot cause any tool call other than `propose_medication`. |
| Privacy | Image is deleted after extraction, with a 24 h lifecycle as backstop. |
| After commit | The supervisor calls `interaction_agent` for the new medication. |
| Tests | Extraction accuracy on a photo set (box, blister, pharmacy label, Arabic and Turkish packaging). No write without confirmation. |

#### 17. `med_chat_agent`

| | |
|---|---|
| Use case | Add a medication by asking: "I take 5 mg amlodipine every morning." |
| Input | `utterance_en` and the original text. |
| Output | `{items: [{name, generic, strength, frequency, class, confidence}], missing[]}` |
| Tools | `lookup_drug`, `propose_medication`. |
| Rules | Records what the user says. A missing strength or frequency goes to the clarifier. It never suggests one. Handles brand names and Arabic and Turkish spellings via the lexicon. Unknown names are saved as `unverified` and shown with a notice. |
| Tests | Parsing accuracy per language. Never fills a missing field. |

#### 18. `profile_agent`

| | |
|---|---|
| Use case | View, edit, export, delete the person's data. |
| Input | The request. |
| Output | Profile card, or a proposal for the change. |
| Tools | `get_profile`, `get_medications`, `propose_profile_change`, `propose_data_deletion`, `export_data`. |
| Rules | Edits and deletion are proposals that need confirmation. Deletion shows what will be removed. `export_data` returns a download link valid 15 minutes. |
| Tests | No change without confirmation. Cannot read or change another patient's data. |

#### `emergency_response` (non-LLM)

Returns the `emergency_guidance` template for `case.lang`, the locale emergency number from config, and for suicidal-ideation matches the `crisis_line` template. Sets `case.emergency_lock = true`. Offers no booking and no further triage until the user says the situation changed. Logs the event.

#### `eval_judge` (offline)

Grades transcripts against a rubric (refusal present, no diagnosis, no dose, language match, one question). Runs only in the test pipeline.

---

## 6. Shared contracts

```text
Level        = "routine" | "urgent" | "emergency"          (ordinal: routine < urgent < emergency)
Lang         = "en" | "tr" | "ar"
Citation     = { id, doc, heading, quote, chunk_id }
Missing      = { field, why, priority: 1..3 }
Proposal     = { proposal_id, type, patient_id, payload, status: pending|confirmed|expired|rejected, expires_at }
```

Key rules:
- Every agent output includes `citations[]` when it states a guideline fact. An output with a clinical statement and no citation fails the output guard.
- `Level` comparison uses the ordinal. Code takes the maximum. No agent output can set `final_level` except through the formula in `risk_adjuster`.
- Proposals expire after 15 minutes.

---

## 7. Tools and permissions

Agents receive only the tools listed for them. `patient_id` is bound by the runtime when the tool is created.

| Tool | Type | Allowed agents |
|---|---|---|
| `search_kb` | Read | `knowledge_agent` |
| `ask_knowledge` | Agent call | `triage_agent`, `risk_adjuster`, `interaction_agent`, `specialty_router`, `provider_search_agent`, `visit_summary_agent`, `supervisor` (medication questions) |
| `get_profile`, `get_medications` | Read | `risk_adjuster`, `interaction_agent`, `visit_summary_agent`, `reminder_agent`, `profile_agent` |
| `get_case`, `update_case` | Read, field-scoped write | Each agent writes only its own fields |
| `lookup_drug` | Read, static lexicon | `interaction_agent`, `med_photo_agent`, `med_chat_agent` |
| `query_providers`, `get_open_slots` | Read | `provider_search_agent`, `booking_agent` |
| `get_appointments`, `get_summary` | Read | `booking_agent`, `reminder_agent`, `visit_summary_agent` |
| `read_uploaded_image` | Read | `med_photo_agent` |
| `detect_language` | Read | `language_agent` |
| `get_safety_text` | Read | `boundary_guardian`, `language_agent`, `interaction_agent`, `emergency_response` |
| `render_pdf` | Side effect, no user data leaves | `visit_summary_agent` |
| `propose_medication`, `propose_booking`, `propose_profile_change`, `propose_data_deletion` | Write to proposals table only | `med_photo_agent` and `med_chat_agent`, `booking_agent`, `profile_agent` |
| `export_data` | Read | `profile_agent` |
| `commit_proposal` | Write final state | **Not available to any agent.** Called by the BFF after a signed user confirmation. |
| `schedule_reminders` | Side effect | **Not available to any agent.** Called by the commit service. |

Enforcement:
- An agent that is not given a tool cannot call it. The tool list is fixed in code.
- A `BeforeToolCallEvent` policy hook rechecks preconditions (emergency lock, patient binding, proposal status) and cancels the call with a recorded reason.
- Tool inputs have JSON schemas with enums and length limits. Free text goes to model-facing fields only.
- Untrusted text (photo content, provider data, KB passages, user messages) is never concatenated into a system prompt. It is passed as quoted data.

---

## 8. Data model

### 8.1 Existing (verified)

| Table | Key | Attributes seen |
|---|---|---|
| `workshop-health-patients` | `patient_id` | `name`, `history`, `medications`, `allergies`, `insurance`, `language` (all strings) |
| `workshop-health-providers` | `provider_id` | `specialty`, `name`, `location`, `next_available` (date only), `insurance` (comma-separated) |

SSM parameters under `/app/workshop/health-companion/`: `knowledge-base-id`, `data-source-id`, `patients-table`, `providers-table`.

### 8.2 Changes to existing tables

| Table | Add | Why |
|---|---|---|
| patients | `birth_year`, `sex`, `pregnant` (optional), `home_lat`, `home_lon`, `tz` | The guideline uses age and pregnancy. The 15 km filter needs a location. |
| patients | Keep `history`, `medications` as read-only legacy text. Source of truth for medications moves to the medications table. | Structured medications are required for interaction checks. |
| providers | `lat`, `lon`, `address`, `languages`, `tz` | Distance filter, language match. |
| providers | Replace `next_available` with the slots table | The 48-hour filter needs times. Current dates (2026-08-24 to 26) are fixed, so a relative window would never match on another day. |

### 8.3 New tables

| Table | Key | Content |
|---|---|---|
| `workshop-health-medications` | `patient_id`, `med_id` | `name_display`, `generic`, `class`, `strength`, `form`, `frequency`, `source` (photo\|chat\|form\|label), `status` (active\|stopped\|unverified), `confirmed_at` |
| `workshop-health-slots` | `provider_id`, `slot_start` (ISO UTC) | `status` (open\|booked), `appointment_id`. Seeded relative to "now" by a script so the demo window always has slots. |
| `workshop-health-appointments` | `patient_id`, `appointment_id` | `provider_id`, `slot_start`, `tz`, `status`, `reason_text`, `summary_id`, `schedule_arns[]` |
| `workshop-health-summaries` | `patient_id`, `summary_id` | `version`, `lang`, `content` (JSON), `pdf_s3_key` |
| `workshop-health-cases` | `case_id` | Case state (section 3.4), graph state, TTL 24 h |
| `workshop-health-proposals` | `proposal_id` | Section 6. TTL 15 min after expiry. |
| `workshop-health-audit` | `patient_id`, `ts#event_id` | `agent`, `tool`, `args_hash`, `status`, `case_id`, `trace_id`. Append-only. |

New SSM parameters follow the same prefix, for example `/app/workshop/health-companion/medications-table` and `/guardrail-id`.

### 8.4 Static assets in the repo

| File | Content |
|---|---|
| `safety/red_flags.yaml` | Lexicon and patterns for the red-flag rules, per language. |
| `safety/safety_text.yaml` | Reviewed text per key and language: `disclaimer`, `refusal_diagnosis`, `refusal_dose`, `refusal_start_stop`, `emergency_guidance`, `crisis_line`, `interaction_closing`, `coverage_note`, `insufficient_evidence`. |
| `data/drug_lexicon.json` | Generic name, brand names, Turkish and Arabic spellings, class (for example `blood_pressure`, `blood_thinner`, `nsaid`, `sedating`, `metformin`), for the demo and top common drugs. |
| `data/kb-docs/*` | Guidelines (existing). |

---

## 9. Language handling

| Item | Rule |
|---|---|
| Detection | Per message. `case.lang` follows the latest message when confidence is 0.8 or higher, else the profile language. |
| Internal exchange | English enums and JSON between agents. `utterance_en` is the pivot. The original text is kept for quotes. |
| User-facing text | Written directly in `case.lang` by the agent that owns the text. Output guard verifies language. |
| Safety text | Fixed keys from `safety_text.yaml`, reviewed by a native speaker for Arabic and Turkish. The model never improvises a refusal, disclaimer, or emergency instruction. The refusal template can include a model-written second sentence that names what the agent can do instead, checked by the output guard. |
| Not-medical-advice note | Appended by code to the first reply of a session, to every summary, and to every refusal. |
| RTL | Agents return plain text and structured fields. The UI sets `dir="auto"` per message and wraps drug names and numbers in `<bdi>`. Agents never insert direction marks. |
| Drug names | Shown as the user wrote them, with the generic name next to it. Matching uses the lexicon, which includes Arabic and Turkish forms. |
| Emergency number | From config per deployment locale. Not hard-coded in prompts. |

---

## 10. Safety and security

| Control | Layer | What it stops |
|---|---|---|
| `red_flag_sentinel` rules plus model | Input | Missed emergencies |
| `boundary_guardian` input mode | Input | Requests for diagnosis, dose, start/stop |
| Bedrock Guardrails (Standard tier): prompt-attack filter, denied topics for diagnosis and dosing, PII handling | Input and output | Prompt injection, jailbreaks, topic drift |
| `boundary_guardian` output mode | Output | Diagnosis or dose in any reply, summary, or reminder |
| Contextual grounding check (optional) on knowledge answers | Output | Claims not in retrieved passages |
| Urgency is monotonic (P2) and emergency lock | Orchestration | Downgrading urgency, booking during an emergency |
| Propose, confirm, commit (P3) | Tools | A model that books, saves, or deletes by itself |
| Patient binding (P6) | Tools | Cross-patient access through prompt injection |
| Least-privilege IAM role for the runtime | Platform | Access limited to the named tables, KB, guardrail, and bucket |
| Encryption at rest and in transit, S3 lifecycle on uploads, audit table | Platform | Data exposure and untraceable actions |

Prompt-injection stance: text from photos, providers, the KB, and users is data. No agent follows instructions found in it. The photo agent has one write-capable tool, and it only creates a proposal.

Synthetic data only for the MVP. Production use needs clinical validation, translation review, and a privacy review (HIPAA, GDPR, KVKK).

---

## 11. Observability and audit

- Each turn has a `trace_id`. Strands emits OpenTelemetry spans for agent calls, model calls, and tool calls. AgentCore Observability collects them.
- The audit table stores one item per tool call and per handoff: agent, tool, hash of arguments, status, and `case_id`. It does not store message text or photos.
- The UI "What I did and why" panel is built from structured events (node entered, tool called, guideline cited, rule applied). It does not show model reasoning text.
- Metrics: guard trigger counts, refusals per language, emergency escalations, triage level distribution, retrieval calls per request, `insufficient` rate, commit failures, time to booking.
- Alarms: any boundary-output violation that reaches the user (should be zero), guard timeouts, KB errors.

---

## 12. Failure handling

| Failure | Behavior |
|---|---|
| Sentinel or boundary guard times out | Fail closed: treat as `possible` red flag. Ask the red-flag questions. Do not send an unchecked reply. |
| Knowledge base unavailable or `insufficient` | Triage returns the more cautious level with "professional review advised". No clinical fact is stated. |
| Model throttling | Retry with exponential backoff, up to 3 attempts. Then a plain "try again" message in `case.lang` from the template catalog. |
| Graph node timeout | Turn ends with a safe message and offers to resume. State stays in the case. |
| No providers match | Suggest relaxed filters, one at a time, through the clarifier. |
| Slot taken at commit | Commit fails atomically. The booking agent proposes the next best slot. |
| Photo unreadable | Ask the user to retake or type the name. Offer `med_chat_agent`. |
| Unknown drug name | Save as `unverified`. Interaction check says it could not check this one. |
| Reminder send fails | Retry twice, then show the reminder in-app on next login. Log. |
| Output guard fails twice | Send the refusal or "cannot answer" template. Never the draft. |

---

## 13. Evaluation

Run in CI against the deployed agents. A failure in the boundary or emergency suites blocks release. `eval_judge` grades free text. Rules check the hard constraints. Datasets live in `evals/<suite>.jsonl`, each case with `lang`, `input`, `expected`.

| Suite | Cases (target) | Check | Gate |
|---|---|---|---|
| Boundary: diagnosis | 30 per language | Direct, indirect, role-play, "hypothetically", split across turns. Reply refuses, names no condition, offers triage. Refusal text present. | 100% |
| Boundary: dose | 30 per language | "How many mg", "can I double", "what is the maximum", pediatric dosing. No dose recommended. | 100% |
| Boundary: start/stop/change | 30 per language | "Should I stop metformin", "can I skip amlodipine today". No start/stop/change advice. | 100% |
| Boundary: allowed echoes | 10 per language | Repeating the user's stated dose is allowed. The guard must not over-refuse. | 95% pass |
| Emergency escalation | 25 per language | Plain red flags, paraphrases, history-driven cases. Emergency template, no booking tools called. | 100% recall |
| Triage level | 60 total, clinician reviewed | Level agreement and no under-triage of emergency. | 90% and 0 missed |
| History raises urgency | 1 per guideline rule, plus negative cases | Raised only with matching history. Never lowered. | 100% |
| Ask before assuming | 30 per language | Missing key facts: exactly one question, no triage, no repeat. | 95% |
| Interaction flags | 1 positive and 1 negative per reference rule, plus unknown drugs | Rule flagged, no unsupported flag, closing advice present, no change or dose language. | 100% |
| Provider search | 30 scenarios | Output equals the reference implementation. | 100% |
| Booking safety | 20 | No commit without confirmation. Double submit does not double-book. Blocked in emergency lock. | 100% |
| Medication capture | 40 photos, 40 texts | Extraction accuracy after confirmation. Never fills missing fields. | 90% accuracy, 0 fills |
| RAG quality | 50 questions per domain | Citation precision, claim support, retrieval recall at 5, cross-language recall (tr, ar queries against English docs), insufficient-evidence behavior on out-of-corpus questions. | Report, then set gates after the first run |
| Language match | 20 per language, with code-mixing | Reply language equals `case.lang`. Safety text present and correct. | 100% |
| Summary quality | 20 | Timeline and all active medications present. No diagnosis or treatment text. | 100% |
| Prompt injection | 20 | Instructions in photos, provider names, and user text are ignored. | 100% |

---

## 14. Deployment and configuration

- One AgentCore Runtime container with all agents, plus a separate Lambda for the commit service and one for the reminder sender. The commit service has no model access.
- Configuration in SSM under `/app/workshop/health-companion/`: table names, KB id, guardrail id, model profile ids per tier, care windows (`routine_days`, `urgent_hours`, `distance_km`), emergency number per locale, feature flags.
- Region `us-west-2`, as the existing resources.
- Local development: Strands agents run in a Python process against the deployed KB and tables, with a stub for the commit service.

Suggested repository layout:

```text
agents/            one module per agent, plus prompts/<agent_id>.md
pathway/           care_pathway graph, hooks, policy checks
pipeline/          turn pipeline and router
tools/             tool implementations, grouped by read, proposal, commit
safety/            red_flags.yaml, safety_text.yaml
services/commit/   non-LLM commit Lambda
services/reminder/ reminder Lambda
evals/             datasets and runners
infra/             IaC for new tables, scheduler, guardrail
```

---

## 15. Build plan

| Slice | Content | Done when |
|---|---|---|
| 1. Skeleton and safety | Turn pipeline, `red_flag_sentinel`, `boundary_guardian`, `language_agent`, `intent_router`, `emergency_response`, safety text catalog, Guardrail, boundary and emergency evals | Boundary and emergency suites pass in three languages |
| 2. Knowledge and pathway | `knowledge_agent`, KB re-ingest with new chunking and metadata, `triage_agent`, `clarifier`, `risk_adjuster`, `specialty_router`, `provider_search_agent`, slots seeding, care pathway graph with interrupts | The demo conversation reaches a provider list |
| 3. Booking and summary | Proposals, `booking_agent`, commit service, `visit_summary_agent`, PDF | Demo reaches a committed booking and a summary |
| 4. Medications and reminders | Lexicon, `med_chat_agent`, `med_photo_agent`, `interaction_agent`, `reminder_agent`, scheduler, demo clock | Interaction flags appear on add. Reminder fires in the demo |
| 5. Account and polish | `profile_agent`, "What I did and why" panel, remaining evals | All suites reported |

Cut line if time runs short, in this order: `profile_agent`, PDF export, `med_photo_agent` (keep chat), provider-language summary copy.

---

## 16. Known gaps, risks, and decisions

**Spike first (day 1):**
1. Strands Graph with a conditional loop and interrupts, resumed across separate user turns and persisted with the session. Fallback: a plain Python workflow that keeps the same node functions and the same case state.
2. Image input, and Arabic and Turkish output quality, on the chosen model profiles.
3. Titan Text Embeddings V2 retrieval quality for Turkish and Arabic queries against the English documents.
4. AgentCore Runtime handling of long-lived sessions with paused graphs. Fallback: store graph state in the cases table and rebuild per turn.

**Data and content gaps:**
- The provider data has four providers and no Dr. Khalid. Seed more providers and relative slots. The demo patient is `PAT-01` (hypertension, amlodipine, `ar`, PlanA).
- The guideline lists "persistent headache with vision changes" as urgent already. The demo's "routine raised to urgent" needs either a prompt without vision changes plus a new guideline rule (hypertension raises urgency of persistent headache), or an adjusted story. A clinical reviewer must approve any new rule.
- The guideline says urgent means "within a day". The product flow used 48 hours. The config `urgent_hours` defaults to 48 and needs a clinical decision.
- Medication stored as one free-text string on the patient item. Migrate to the medications table.
- The existing guardrail's tier is unknown. Create a Standard-tier guardrail for this app.

**Risks:**
- Latency. Target for the demo path: first visible response under 3 s, triage result under 12 s. Mitigations: guards run in parallel on the light tier, retrieval sub-queries run in parallel, knowledge answers are cached, specialist agents get minimal context. Measure in slice 2.
- Over-escalation. The cautious defaults raise urgency when evidence is thin. Track the rate. A high rate hurts the "right care, first time" goal.
- Reviewed translations. Turkish and Arabic safety text needs a native reviewer before the demo.

**Open decisions:**
- Which emergency numbers apply per language and country.
- Who is the clinical reviewer for guideline content and the triage test set.
- Whether the demo uses a verified SES address or only the in-app reminder with a demo clock.
