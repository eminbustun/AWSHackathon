# Health Companion frontend

Plain HTML/CSS/JS, no build step. Open `index.html` in a browser, or serve the folder (`python -m http.server` in `frontend/`).

By default it runs on a built-in simulator (`js/mock.js`) using the demo patients from `data/`. To use the real backend, set `apiBaseUrl` in `config.js`.

## Backend contract

All bodies are JSON. Replies must be in the language of the latest user message.

### `POST /chat`
Request:
```json
{ "session_id": "s-1", "patient_id": "PAT-01", "language": "ar",
  "message": "text, or empty when action is set",
  "action": null,
  "context": { "profile": {}, "medications": [] } }
```
`action` is one of: `{type:"select_provider", provider_id, slot}`, `{type:"confirm_booking", provider_id, slot}`, `{type:"decline"}`, `{type:"confirm_medication", medication}`, `{type:"discard_medication"}`. Nothing is booked or saved without a `confirm_*` action.

Response:
```json
{ "reply": "text", "language": "en|tr|ar",
  "quick_replies": ["short answer buttons for the one clarifying question"],
  "tool_log": [{ "tool": "triage_symptoms", "why": "one sentence" }],
  "cards": [] }
```

Card types (the UI renders them in this order):

| `type` | Fields |
|---|---|
| `triage` | `level` (`routine\|urgent\|emergency`), `reason`, `guideline`, `adjustments[]`, `raised {from,to}` or null |
| `emergency` | `number`, `history` (text, optional). The UI hides all booking. |
| `crisis` | `number`, `line` |
| `providers` | `specialty`, `specialty_label`, `note`, `options[]` of `{provider_id, name, specialty, specialty_label, location, slot (ISO), slot_label, covered}` (max 3, ranked) |
| `booking_confirm` | `provider` (one option), `slot` (ISO) |
| `booked` | `appointment {id, provider_id, provider, specialty, location, start (ISO), status, language, summary}` |
| `confirm_medication` | `medication {drug, strength, frequency, status}` |
| `medication_saved` | `medication` |
| `interactions` | `flags[] {id, severity: serious\|review, drugs[], reason}` |

`summary` shape: `{lang, patient, concern, timeline[], history[], medications[], allergies[], flags[], created}`.

### Other endpoints
- `POST /interactions` `{patient_id, language, medications[]}` returns `{flags[]}`.
- `POST /medications/parse-text` `{text, language}` returns `{medication}` or `{medication: null}`.
- `POST /medications/parse-image` `{image_base64, media_type, language}` returns `{medication, confidence}`. Below 0.7 the UI asks the user to check the details; an empty `drug` triggers "what does the box say?".

Profile, medications and appointments are kept in `localStorage` for the demo (`js/store.js`). Replace those calls with your DynamoDB-backed endpoints when ready. CORS must allow the page origin.

## Safety text
Disclaimer, refusal, emergency and crisis texts live in `js/i18n.js` and `js/mock.js`. They are hand-written, not runtime translated, and still need clinical and native-speaker review. Emergency numbers (`HC.EMERGENCY`) assume UAE (999) and Turkey (112), which is an open question in PRODUCT.md.

## Tests
Open `tests/smoke.html`. It checks the simulator against the demo flow, escalation, boundary refusals in all three languages and the interaction rules.

## Design notes
Palette (red, gold, warm sand) and calm, hospitality-style tone are inspired by premium airline service. No Emirates logos or fonts are used.
