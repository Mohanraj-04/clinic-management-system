# Valoxis Clinic OS — Portfolio Overview & Live Demo Script

> **Notice:** This document is a client-facing engineering showcase and demonstration script for an isolated demo environment populated with fictional `.example` data and Razorpay TEST MODE (`rzp_test_*`) keys. Live PostgreSQL/MySQL concurrent stress benchmarks should still be executed against the target staging database before production go-live.

---

## 1. Concise Project Description (60-Second Client Pitch)

**Valoxis Clinic OS** is a multi-tenant B2B outpatient clinic operations platform built with **FastAPI**, **SQLAlchemy 2**, **Alembic**, and **React**. It gives small and mid-sized clinics a single, strict-tenant backend for managing staff roles (`owner`, `admin`, `doctor`, `receptionist`), normalized patient records with household phone-sharing safeguards, conflict-free appointment scheduling, atomic OPD queue tokens, fee tracking / Razorpay TEST MODE reconciliation, and webhook-driven WhatsApp/n8n automation.

Instead of bolting automation onto brittle spreadsheets or leaking records across clinics, Valoxis keeps all tenant authorization, row locking, idempotency guarantees, and HMAC signatures in one testable, documented REST API.

---

## 2. Technical Architecture Explanation

- **Layered FastAPI Modular Monolith (`backend/app/`)**:
  - **`routers/`**: Thin HTTP controllers validating inputs with Pydantic v2 (`ConfigDict(extra="forbid")`), applying sliding-window rate limits, and mapping domain exceptions cleanly to `401`/`403`/`404`/`409`/`422`/`503`.
  - **`dependencies/`**: Enforces two explicit authentication boundaries: JWT Bearer + clinic membership RBAC (`require_clinic_roles(...)`) for staff UI calls, and SHA-256 hashed `X-Clinic-API-Key` (`vx_live_*`) scope enforcement (`require_api_key_scope(...)`) for external n8n/WhatsApp bots.
  - **`services/`**: Owns multi-step SQLAlchemy transactions, IANA timezone conversion (`ZoneInfo`), SSRF-checked webhook dispatch, phone normalization/locking, and strict lock ordering (`Doctor(s) -> Clinic (shared) -> Patient (FOR UPDATE when needed) -> Appointment -> TokenCounter -> PaymentOrder`) with bounded deadlock retries (MySQL `1213` / PostgreSQL `40P01`).
  - **`models/` & `alembic/`**: Relational schema supporting MySQL (`PyMySQL`) and PostgreSQL (`psycopg`) with dialect-portable Alembic revisions.
- **React + Vite SPA (`frontend/`)**: Responsive receptionist queue board, walk-in quick booking, doctor schedules, searchable patient directory, and clinic integration/webhook console wired cleanly to `/api/v1` via Axios interceptors.

---

## 3. Core Backend Capabilities

1. **Strict Multi-Tenant Isolation & RBAC**: Every clinical endpoint verifies active `ClinicMembership` and clinic activity before querying or locking data; API keys (`api_keys`) are strictly bound to one `clinic_id` and granular scopes.
2. **Double-Booking Prevention & Entity Lock Ordering**: Overlapping appointments for a doctor are prevented across active statuses (`booked`, `checked_in`, `in_consultation`, `completed`) using deterministic sorted entity locks and clinic-local single-day timezone checks.
3. **Atomic OPD Walk-In Token Allocation**: Tokens are generated per `(clinic_id, doctor_id, service_date)` inside `appointment_token_counters` within the same transaction as appointment creation — avoiding unsafe `MAX(token_number) + 1` reads.
4. **Controlled State Machine Transitions**: Enforces valid outpatient transitions (`booked -> checked_in -> in_consultation -> completed`, `booked -> cancelled/no_show`, and cancellation slot release) with webhook event emission after transaction commit.
5. **Family-Safe Patient Identity & Phone Locks**: Distinguishes E.164 numbers from unresolved digits, uses `patient_phone_locks` row locks to serialize concurrent walk-ins on new numbers, prevents silent family merges, and records provenance when reception/admin staff authorize household phone sharing.
6. **Indexed Patient Prefix Search**: `GET /api/v1/clinics/{clinic_id}/patients/search` performs clinic-scoped SQL `LIKE`/`ILIKE` prefix lookups (escaping `%` and `_`, and expanding national digits via clinic `default_country_code`) instead of loading entire patient directories into memory.
7. **Idempotent External Booking (`Idempotency-Key`)**: The `idempotency_keys` table enforces `(clinic_id, idempotency_key)` uniqueness with canonical request hashing so retried WhatsApp/n8n requests replay the original `201` response and conflicting payloads return `409`.
8. **SSRF-Safe HMAC Outbound Webhooks**: Stores clinic webhook secrets Fernet-encrypted at rest (`integration_encryption_key`), signs exact transmitted JSON bytes (`X-Valoxis-Signature: sha256=...` + `X-Valoxis-Timestamp`), validates URLs/DNS resolution against loopback/private/link-local targets, and blocks unsafe redirects.
9. **Razorpay TEST MODE Reconciliation (`rzp_test_*`)**: Creates orders outside DB row locks, verifies Checkout HMAC-SHA256 signatures server-side, deduplicates webhooks via `payment_webhook_events`, blocks accidental `rzp_live_*` startup, and prevents double payment across cash/UPI/card/Razorpay modes.

---

## 4. Three Realistic Client Use Cases

1. **Single-Location Busy Outpatient Clinic (Reception + 3 Doctors)**
   - **Problem**: Front-desk staff lose track of walk-ins vs scheduled bookings, misallocate handwritten token numbers, and mix up family members sharing one mobile phone.
   - **How Valoxis solves it**: Receptionists use `/queue` (`WalkInQuickBookModal`) for 10-minute grace walk-ins, one-click Check In / Start Consultation / Complete transitions, atomic per-doctor token numbers, and cash/UPI/card fee collection tracking.

2. **Clinic Adding Automated WhatsApp Appointment Booking (via n8n)**
   - **Problem**: Clinics want automated patient slot lookup and booking over WhatsApp without giving external workflow tools full database access or creating duplicate appointments on flaky mobile retries.
   - **How Valoxis solves it**: Clinic owners mint a scoped `vx_live_*` key in Settings (`Integrations`), n8n queries doctor availability and phones safely, posts bookings with an `Idempotency-Key` tied to the WhatsApp message ID, and receives signed HMAC webhooks (`appointment.created`, `appointment.cancelled`) for WhatsApp notifications.

3. **Multi-Branch Clinic Group Migrating Off Spreadsheets**
   - **Problem**: Two clinics share staff or run in different timezones (`Asia/Kolkata` and `America/New_York`) and need strict separation so front desk at Branch A cannot view patients or revenue from Branch B.
   - **How Valoxis solves it**: One user account can hold different roles across separate clinics, every query/update enforces `clinic_id` membership + RBAC permissions, and doctors see schedules/queues without unnecessary phone PII on appointment DTOs.

---

## 5. Short Live Demonstration Script (5 Minutes)

Precondition: Run the isolated demo server with fictional demo data (`python -m app.seed_demo --confirm-demo` with `VALOXIS_DEMO_PASSWORD`) and open both `http://127.0.0.1:5173` and `http://127.0.0.1:8000/docs`.

1. **Multi-Tenant Sign-In (`1 min`)**:
   - Sign into the UI as `elena.rostova@valoxis-demo.example` (`owner` of **Oakridge Family Health**).
   - Switch or inspect `Oakridge Family Health` (`Asia/Kolkata`) vs show Swagger UI `/docs` with **Health** and **Clinics** tags.
2. **OPD Queue, Walk-In & Token Allocation (`1.5 min`)**:
   - Navigate to **OPD Queue** (`/queue`), show patients grouped by doctor with token numbers and fee/payment pills.
   - Click **Walk-in quick book**, enter a phone number (show matching or family confirmation prompt), pick a doctor, collect a cash/UPI fee, and point out automatic token `#` increment.
   - Click **Check In** -> **Start Consultation** -> **Complete** on a queued patient.
3. **Interactive Swagger & API Keys / Idempotency (`1.5 min`)**:
   - In **Settings -> Integrations**, show how a `vx_live_*` API key is created (displayed once) and test webhook secret signing.
   - In Swagger `/docs`: authorize with Bearer JWT (`POST /api/v1/auth/login`), run `GET /api/v1/health/db` and `GET /api/v1/clinics/{clinic_id}/patients/search?q=98000`, then show `/api/v1/integrations/appointments` with `X-Clinic-API-Key` + `Idempotency-Key` replay behavior.
4. **Razorpay TEST MODE Safeguards (`1 min`)**:
   - Point out `POST .../razorpay/order`, `POST .../razorpay/verify`, and `POST /api/v1/webhooks/razorpay` in Swagger **Payments** tag — highlighting HMAC signature validation, `payment_webhook_events` deduplication, and `rzp_live_*` startup rejection in `app/core/config.py`.
