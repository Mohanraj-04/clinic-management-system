# Valoxis Clinic OS — Future AI Assistant & RAG Architecture

> **Status: Planned Future Architecture (Not Implemented)**
> None of the AI, RAG, embedding, or vector search components described in this document exist in the current Valoxis Clinic OS codebase. No external AI SDKs are installed, no external AI APIs are called, and no clinic data is transmitted to third-party AI services.

---

## 1. Purpose and Clinical Safety Boundaries

Valoxis Clinic OS's future AI integration is scoped strictly to **administrative and scheduling workflow assistance** for clinic staff:

- Searching clinic-specific operational documents (clinic intake guidelines, insurance/billing FAQs, preparation checklists, doctor specialties).
- Summarizing existing appointment schedules or finding open appointment windows using existing deterministic slot rules.
- Drafting structured appointment proposals (`create`, `reschedule`, or `cancel`) for **explicit human review and confirmation**.

### Explicit Prohibited Scope
- **No medical diagnosis or clinical decision support**: Prompts, system policies, and output guardrails must decline symptom diagnosis, prescription advice, or clinical treatment recommendations.
- **No autonomous state mutations**: The LLM layer must never execute database writes directly or auto-submit mutating REST calls (`POST`, `PATCH`, `DELETE`) without explicit confirmation by an authorized staff member in the UI.
- **No third-party data uploads without compliance**: Production patient records (PHI) must never be sent to hosted third-party LLM endpoints unless covered by a verified Data Processing Agreement / Business Associate Agreement (BAA) and explicit clinic configuration.

---

## 2. System Architecture & Authorization Flow

All AI capabilities must sit behind the FastAPI backend so tenant isolation (`clinic_id`), RBAC (`ClinicRole`), and audit logging remain enforced on the server:

```text
Browser (React Staff UI)
   │  Authorization: Bearer <JWT> (or future HttpOnly Cookie)
   ▼
FastAPI AI Router (/api/v1/clinics/{clinic_id}/ai/*)
   │  1. Verify get_current_clinic_membership + role policy
   ▼
Authorization & Context Gate
   │  2a. Clinic Knowledge RAG (metadata filter: clinic_id = membership.clinic_id)
   │  2b. Read-only Scheduling Tools (list_doctors, availability, time_off, open slots)
   ▼
Local / Self-Hosted LLM Orchestrator (Dev) or Approved Provider (Prod)
   │  Returns: Natural-language answer + optional DraftAction JSON + citations
   ▼
Human-in-the-Loop UI Confirmation
   │  Staff member inspects DraftAction and clicks "Confirm & Book / Reschedule"
   ▼
Standard Existing Endpoints (POST /appointments, PATCH /appointments/{id})
   │  Full MySQL InnoDB locking, timezone/DST checks, and overlap rules enforced
```

### Mandatory Pre-Retrieval Authorization
1. **Authentication & Clinic Membership Check First**: Every request hits `get_current_clinic_membership` (and role-specific `require_clinic_roles` where needed) **before** touching any vector index or scheduling tool.
2. **Hard Metadata Filtering (`clinic_id`)**: Vector similarity queries must apply an unbypassable pre-filter `clinic_id == membership.clinic_id` (and `is_active == True`) inside the vector store query—never post-filter top-K results in Python, which could leak cross-clinic document existence or snippets.
3. **Role-Scoped Patient Context**: Restrict patient-specific summarization endpoints away from roles or contexts that do not require them, and log every retrieval/proposal query with `(clinic_id, user_id, timestamp, query_type)` without storing sensitive prompt credentials.

---

## 3. Retrieval-Augmented Generation (RAG) & Ingestion Pipeline

### Intended Knowledge Sources
- Clinic-authored Markdown/PDF operational SOPs (e.g., fasting instructions, vaccination intake policies, referral forms).
- Structured clinic metadata (clinic timezone, service hours, doctor specialties).

### Ingestion Workflow
1. **Upload & Role Check**: Only `owner` or `admin` can ingest or deactivate clinic documents via `/api/v1/clinics/{clinic_id}/knowledge/documents`.
2. **Sanitization & Size Limits**: Enforce file size limits, strip active HTML/scripts from Markdown/PDF text extraction, and store a SHA-256 content hash for idempotent updates.
3. **Chunking & Provenance**: Split sanitized text into deterministic chunks (~400–600 tokens with ~80-token overlap) carrying `{ clinic_id, document_id, chunk_index, title, updated_at }`.
4. **Embedding Generation**: Compute embeddings asynchronously (background worker) and upsert chunks into the vector index tagged with `clinic_id` and `is_active`.
5. **Deactivation Consistency**: Soft-deleting a document or deactivating a clinic immediately marks corresponding chunks inactive so they are excluded from retrieval.

---

## 4. Natural-Language Appointment Assistance & Human Approval

When a receptionist or admin asks *"Find an open 30-minute cardiology slot with Dr. Kapoor next Tuesday morning"*:

1. **Intent & Parameter Extraction**: The backend resolves normalized parameters (`doctor_id`, clinic-local target date range, clinic IANA timezone) via structured schema outputs (`Pydantic`).
2. **Deterministic Read-Only Availability Lookup**: A read-only tool queries the existing database state (`Doctor`, `DoctorAvailability`, `DoctorTimeOff`, blocking `Appointment` intervals) and returns verified free intervals in clinic-local time and explicit ISO-8601 offsets.
3. **Draft Proposal Response**: The assistant returns an **uncommitted draft action** (`action_type: "create_appointment"`, `patient_id`, `doctor_id`, `starts_at`, `ends_at`, `reason`, `requires_confirmation: true`).
4. **Explicit Human Confirmation**: The React UI pre-fills a review card or opens `AppointmentFormModal` pre-populated with the suggested slot. No appointment exists until the user clicks submit, calling standard `POST /api/v1/clinics/{clinic_id}/appointments` with all existing server locks, DST guards, and conflict checks.

---

## 5. Free & Low-Cost Development Options

For portfolio development and zero-cost local prototyping without recurring AI billing:

| Component | Free / Local Development Option | Production / Cloud Evolution |
| --- | --- | --- |
| **LLM Inference** | **Ollama** running open-weights models locally (`llama3.2:3b` or `qwen2.5:7b-instruct`) via OpenAI-compatible localhost endpoint | Dedicated VPC-hosted vLLM/Ollama or BAA-backed provider API behind backend proxy |
| **Embeddings** | Local `sentence-transformers` (`BAAI/bge-small-en-v1.5`) or Ollama `nomic-embed-text` (384–768 dims, $0 cost) | Same self-hosted embedding microservice for zero third-party text leakage |
| **Vector Search** | **Qdrant** (free local Docker container with strict payload `clinic_id` indexing) or SQLite-vec for lightweight local dev | Managed **Qdrant Cloud** free tier (non-PHI public SOPs) or private **pgvector** / Qdrant container |

---

## 6. Security & Prompt-Injection Mitigations

- **Untrusted Text Separation**: Treat retrieved documents, patient names, and appointment `reason` text strictly as untrusted data inside delimited context blocks, never concatenated into system instructions.
- **Allowlisted Tool Surface**: Expose only read-only lookup tools (`search_clinic_docs`, `list_clinic_doctors`, `find_available_slots`) to model tool-calling; exclude admin, membership, or direct DB mutation tools entirely.
- **Output Schema Validation**: Validate every structured suggestion through strict Pydantic models (`extra="forbid"`) before returning to the frontend.
- **Rate Limiting & Cost Caps**: Apply tighter per-user/per-clinic sliding-window quotas on AI endpoints alongside strict max token and timeout caps.

---

## 7. Phased Implementation Milestones

1. **Milestone 1 — Knowledge Document CRUD & Sanitization**: Add clinic-scoped knowledge document storage (MySQL tables + Alembic migration + owner/admin RBAC + unit/isolation tests).
2. **Milestone 2 — Local RAG Sandbox (Zero Billing)**: Wire ingestion worker + local embeddings (`bge-small-en-v1.5` or Ollama) + Qdrant payload-filtered retrieval (`clinic_id`) with negative cross-tenant isolation tests.
3. **Milestone 3 — Scheduling Copilot Drafts**: Add deterministic slot-finder service + read-only NL assistant returning structured UI draft proposals for human-approved booking.
4. **Milestone 4 — Evaluation & Audit**: Build automated retrieval isolation tests, prompt-injection regression tests, refusal tests on medical-diagnosis prompts, and request latency benchmarks.
