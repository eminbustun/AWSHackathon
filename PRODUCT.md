# Health Companion: MVP Product Description

## 1. Summary

Health Companion is a web app with an AI agent that takes a person from "I don't feel right" to "I have an appointment, and I know what to tell the doctor." The agent triages symptoms, reads the user's medical profile, finds a suitable specialist, books the visit, checks medication interactions, and reminds the user before the appointment.

It does not diagnose. It decides how urgent a situation is and what to do next.

## 2. Problem

- People don't know whether symptoms need an ER, a GP, a specialist, or rest.
- Finding a specialist who is nearby, takes the user's insurance, and has an open slot takes many calls and searches.
- Patients forget their medications and symptom timeline during visits, so doctors get incomplete information.
- Medication lists are scattered across pill boxes, paper, and memory, and interactions go unnoticed.

## 3. Target user (MVP)

Adults managing their own health, especially those on regular medication (for example hypertension, diabetes), who see doctors a few times per year. Caregivers managing a parent are a later extension.

## 4. Core user flow (the demo scenario)

1. User types: "I've had a headache and blurry vision for two days."
2. Agent asks 3 to 5 follow-up questions (onset, severity, red flags).
3. Agent triages against guidelines and returns a level, for example **moderate**.
4. Agent reads the profile, finds a hypertension medication, and **raises priority** (headache plus vision change on antihypertensives). It explains why.
5. Agent searches for neurologists within 15 km, accepting the user's insurance, with a slot within 48 hours.
6. Agent shows 3 ranked options. User confirms one.
7. Agent books it: **tomorrow 2 pm, Dr. Khalid**.
8. Agent writes a **visit summary**: symptoms, medications, timeline, questions to ask.
9. Agent checks the new/current medications for interactions and flags any.
10. One hour before the visit: "Appointment in 1 hour. Here's what to mention."

## 5. MVP features

### 5.1 Symptom triage
- Conversational intake with structured follow-up questions.
- Four levels: **Emergency** (call emergency services now), **Urgent** (same day), **Moderate** (within 48 hours), **Self-care** (monitor, with advice).
- Hard-coded red-flag rules run before the model (chest pain, stroke signs, severe bleeding, suicidal thoughts). A match immediately shows emergency instructions and skips booking.
- Every result shows the reasoning and the guideline source.

### 5.2 Patient profile
- Age, sex, allergies, chronic conditions, medications, insurance, home location, preferred language.
- The agent reads it on every triage and may adjust priority. Every adjustment is explained to the user.
- User can view, edit, and delete all data.

### 5.3 Medication management
Three ways to add a medication:
- **Photo:** user photographs a box, blister pack, or prescription label. A vision model extracts name, strength, and form. The user confirms before saving.
- **Chat:** "I take 10 mg lisinopril every morning." The agent parses it into a structured entry and confirms.
- **Manual form:** search by name with autocomplete, as a fallback.

Each entry stores drug, dose, frequency, start date, and status (active or stopped). Names are normalized to a standard drug vocabulary (RxNorm).

### 5.4 Interaction checks
- Runs on every new medication and before each appointment.
- Covers drug-drug and drug-allergy interactions.
- Severity levels: minor, moderate, major. Major findings show a prominent warning and suggest contacting a pharmacist or doctor. The agent never tells the user to stop a medication.
- Can also answer "Can I take ibuprofen with my current medications?"

### 5.5 Specialist search
- Maps symptoms and triage result to a specialty (for example neurologist).
- Filters: distance (default 15 km), accepted insurance, first available slot (default within 48 hours).
- Ranks by earliest slot, then distance, then rating.
- MVP uses a mock provider directory with realistic data. A real provider API is a later integration.

### 5.6 Booking
- Agent proposes a slot and asks for explicit confirmation before booking.
- Supports confirm, reschedule, and cancel.
- Adds the appointment to the user's in-app calendar and offers an .ics download.

### 5.7 Visit summary
- Generated at booking and updated if the user reports new symptoms.
- Contains: chief complaint, symptom timeline, current medications and allergies, relevant conditions, interaction warnings, and suggested questions.
- Shareable with the doctor as a PDF or link.

### 5.8 Reminders
- Notification 24 hours and 1 hour before the visit (email and browser push in the MVP).
- The 1-hour reminder includes a short "what to mention" list from the summary.
- Optional medication reminders from the saved schedule.

## 6. Additional use cases (post-MVP backlog)

| Use case | Value |
|---|---|
| Post-visit follow-up: log what the doctor said, new prescriptions, and next steps | Closes the loop; keeps the medication list current |
| Prescription refill reminders | Prevents gaps in treatment |
| Symptom diary and trends (blood pressure, headache days) | Gives doctors better data |
| Lab result and document upload with plain-language explanation | Helps patients understand results |
| Caregiver mode for a parent or child | Large real-world need |
| Telehealth option when no in-person slot fits | Faster access |
| Pharmacy and generic alternative lookup | Cost savings |
| Multilingual support | Access |
| Wearable import (blood pressure, heart rate) | Richer triage context |

## 7. Agent design

One orchestrating agent with tools:

| Tool | Purpose |
|---|---|
| `triage_symptoms` | Guideline-based urgency scoring plus red-flag rules |
| `get_patient_profile` | Read history, medications, allergies, insurance |
| `parse_medication_image` | Extract medication data from a photo |
| `parse_medication_text` | Extract medication data from chat |
| `check_interactions` | Drug-drug and drug-allergy checks |
| `search_providers` | Specialty, distance, insurance, availability |
| `book_appointment` | Create, reschedule, cancel (requires user confirmation) |
| `generate_visit_summary` | Build the summary document |
| `schedule_reminder` | Create notifications |

Rules:
- Writes (saving a medication, booking, cancelling) always need user confirmation.
- The agent states uncertainty and asks rather than guessing.
- Every tool call is logged and visible to the user as "what I did and why."

Suggested stack (assumption, change as needed): React web front end, Amazon Bedrock for the model and vision, Bedrock AgentCore or Strands Agents for orchestration, DynamoDB for profile and appointments, EventBridge Scheduler plus SES/SNS for reminders, RxNorm and openFDA for drug data.

## 8. Screens (keep it simple)

1. **Chat:** main screen; the agent converses and shows cards (triage result, provider options, booking confirmation).
2. **Medications:** list, add by photo, add by chat, interaction warnings.
3. **Appointments:** upcoming visits, visit summary, reschedule and cancel.
4. **Profile:** personal data, conditions, allergies, insurance, location.

## 9. Safety, privacy, compliance

- Visible disclaimer: not a medical diagnosis or a substitute for professional care.
- Emergency red flags bypass the AI and show emergency guidance.
- Health data is sensitive. Encrypt in transit and at rest, use least-privilege access, and give the user export and full deletion.
- Do not send identifiable data to third-party services without need. Use synthetic data for the MVP and demo.
- Production use needs review under HIPAA or GDPR, and clinical validation of triage rules.
- Keep an audit log of agent actions.

## 10. Success metrics

- Time from first message to confirmed booking (target under 5 minutes).
- Triage agreement with clinician-reviewed test cases (target 90% or higher, with zero missed emergencies in the test set).
- Medication extraction accuracy from photos after user confirmation.
- Share of booked appointments attended.
- User-reported usefulness of the visit summary.

## 11. MVP scope

**In:** chat triage, profile, medications by photo/chat/form, interaction checks, mock specialist search, booking, visit summary, reminders, synthetic data.

**Out:** real provider and insurer integrations, payments, wearables, caregiver mode, telehealth, native mobile apps, lab document analysis.

## 12. Open questions

- Target country and its emergency numbers, insurers, and regulations?
- Which triage guideline source to use (for example Schmitt-Thompson protocols are licensed; open alternatives exist)?
- Is the MVP a hackathon demo with mock data, or a pilot with real providers?
- Which notification channels matter most (email, SMS, push)?
