# Valoxis Clinic OS

Multi-tenant B2B outpatient clinic operations, OPD queue, appointment scheduling, Razorpay TEST MODE payments, and WhatsApp/n8n integration platform built with **FastAPI**, **SQLAlchemy 2**, **Alembic**, and **React**.

> **Status**: Portfolio / Pre-Production Demonstration Build — **live cloud deployment has not been executed yet**. Verified locally via isolated SQLite tests (with foreign keys and Alembic schema parity), frontend Vitest/ESLint/Vite checks, and Alembic SQLite migration roundtrips. Live PostgreSQL `psycopg` connectivity and two-transaction PostgreSQL/MySQL `FOR UPDATE` row-locking concurrency must still be verified against your provisioned staging database before live client traffic. See [Security, Limitations & Remaining Deployment Blockers](#security-limitations--remaining-deployment-blockers).

---

## Business Problem Solved (60-Second Overview)

Small and mid-sized outpatient clinics commonly struggle with:
- **Double-booked doctor slots & manual OPD token chaos** when walk-ins and advance bookings overlap across front desks.
- **Cross-clinic data leaks or brittle role permissions** when receptionists, doctors, admins, and external booking bots share unstructured spreadsheets.
- **Household phone-number collisions** (parents/children sharing one mobile number) causing either duplicate patient records or dangerous accidental merges.
- **Unreliable external integrations** where WhatsApp/n8n retries create duplicate appointments or unsigned webhook calls risk tampering.

**Valoxis Clinic OS** acts as a strict-tenant system of record that enforces row-level locking, atomic token allocation, idempotent integration keys, HMAC-signed webhooks, and test-mode payment verification inside one modular REST backend paired with a responsive React workspace.

---

## Architecture & Project Structure

```text
clinic-management-system/
├── backend/                  # FastAPI modular monolith + Alembic + Pytest
│   ├── alembic/              # Database schema migrations
│   ├── app/
│   │   ├── core/             # Settings, CORS configuration, Argon2 & JWT security
│   │   ├── db/               # SQLAlchemy engine, session, MySQL connectivity check
│   │   ├── dependencies/     # JWT user & clinic-scoped RBAC dependencies
│   │   ├── models/           # SQLAlchemy 2 ORM models
│   │   ├── routers/          # /api/v1 REST endpoints
│   │   ├── schemas/          # Pydantic v2 validation schemas
│   │   └── services/         # Domain logic, transactions & InnoDB row locking
│   └── tests/                # Pytest test suite (SQLite in-memory w/ FK & Alembic parity)
└── frontend/                 # React + Vite + Tailwind CSS + Axios SPA
    ├── src/
    │   ├── api/              # Centralized Axios client, interceptors & endpoint wrappers
    │   ├── components/       # Reusable UI primitives and appointment modals
    │   ├── context/          # AuthContext, ClinicContext, ToastContext
    │   ├── layouts/          # AppShell (responsive sidebar + header) & AuthLayout
    │   ├── pages/            # Dashboard, Appointments, Patients, Doctors, Settings, Auth
    │   ├── routes/           # ProtectedRoute & ClinicRoute guards
    │   ├── styles/           # Tailwind CSS entry & typography configuration
    │   ├── test/             # Vitest + React Testing Library tests
    │   └── utils/            # Clinic-timezone ISO offset conversion, validators, RBAC helpers
    ├── .env.example
    └── package.json
```

---

## Implemented Features

- **Authentication**: User registration (Argon2 password hashing via `pwdlib`), JWT HS256 login, and `/api/v1/auth/me`.
- **Clinics & Multi-Tenant RBAC**: User clinic discovery (`GET /api/v1/clinics`), clinic creation (atomic creator `owner` membership, configurable IANA `timezone` defaulting to `Asia/Kolkata`), retrieval, partial updates (timezone changes allowed only while no availability, time-off, or appointment records exist), and soft deactivation; clinic-scoped roles (`owner`, `admin`, `doctor`, `receptionist`).
- **Membership Management**: List active members, add existing users by normalized email, update roles with last-owner and privilege-escalation safeguards, and deactivate memberships.
- **Patient Identity, Phone Normalization & Indexed Search**: Clinic-scoped patient records (`POST`/`GET`/`PATCH` and `POST /clinics/{clinic_id}/patients/{patient_id}/deactivate`; no `DELETE` route), paginated indexed prefix search (`GET /api/v1/clinics/{clinic_id}/patients/search` escaping SQL LIKE `%`/`_`), and resumable phone backfill (`python -m app.backfill_patient_phones`). Shared household phones are never auto-merged or blocked blindly: explicit `allow_shared_phone_create=True` confirmation (`owner`/`admin`/`receptionist` only, persisted with actor provenance) creates separate family records safely under serialized per-(clinic, phone) advisory lock rows (`patient_phone_locks`) with sorted deadlocks-safe acquisition. Explicit `patient_id` bookings reject conflicting phone/name overrides instead of mutating records.
- **Doctor Management & Availability**: Clinic-scoped doctor profiles linked to active `doctor` memberships, weekly recurring clinic-local working hours (multiple periods/day, overlap prevention), and full-day/multi-day clinic-local time-off entries.
- **Appointment Scheduling, OPD Queue & Atomic Token Allocation**: Clinic-scoped booking, clinic-local calendar date & status filtering/pagination (`date`, `starts_after`, `order`, `doctor_id`, `patient_id`, `status`, `limit`, `offset`), atomic per-`(clinic_id, doctor_id, service_date)` OPD queue token counter (`appointment_token_counters`), receptionist walk-in registration & queue board (`/queue`, `GET /appointments/queue/today`, `POST /appointments/walk-in` with 10-minute backward walk-in grace window, `/check-in`, `/start-consultation`, `/complete`), enforced workflow transitions (`booked`, `checked_in`, `in_consultation`, `completed`, `cancelled`, `no_show`), cancellation slot release, consultation fee & manual payment tracking (`fee_amount`, `payment_status`, `payment_mode`, `POST /collect-payment` for `owner`/`admin`/`receptionist`), and strict entity lock hierarchy (`Doctor(s) -> Clinic (shared) -> Patient (FOR UPDATE when rescheduling) -> Appointment -> TokenCounter`) plus MySQL `1213` / PostgreSQL `40P01` deadlock retry.
- **Razorpay TEST MODE Payments (`rzp_test_*`)**: Backend-only Razorpay Orders creation (`POST /api/v1/clinics/{clinic_id}/appointments/{appointment_id}/razorpay/order`), server-side Checkout HMAC-SHA256 verification (`POST .../razorpay/verify`), and raw-body HMAC webhook reconciliation (`POST /api/v1/webhooks/razorpay`) with duplicate `X-Razorpay-Event-Id` protection (`payment_webhook_events`) and strict `Appointment -> PaymentOrder` lock ordering. Configuration rejects `rzp_live_*` keys, and zero card numbers/CVVs are stored.
- **External Integrations & Outbound Webhooks (`n8n` / WhatsApp Ready)**: Clinic-scoped `vx_live_*` API keys (SHA-256 hashed at rest, granular permission scopes, key rotation/revocation), multi-match phone lookup (`GET /api/v1/integrations/patients/by-phone` & `/lookup`), per-(clinic/key, IP) integration rate limiting, idempotent booking (`Idempotency-Key` + request hash verification), and encrypted-secret HMAC-SHA256 outbound webhooks (`appointment.created`, `appointment.status_updated`, `appointment.cancelled`) with SSRF and redirect protections. See [n8n & WhatsApp Integration Guide](docs/N8N_WHATSAPP_INTEGRATION.md).

### Timezone & Concurrency Notes

- **Timezone policy**: Each `Clinic` stores a validated IANA `timezone` identifier (default `Asia/Kolkata`). Doctor weekly availability (`start_time`, `end_time`) and time-off (`start_date`, `end_date`) represent **clinic-local** wall-clock times/calendar dates, and `GET /appointments?date=YYYY-MM-DD` filters by the clinic-local calendar day (including 23h/25h DST days). Appointment `starts_at`/`ends_at` payloads require explicit timezone offsets, are stored and compared for conflicts in UTC, and must stay within a single clinic-local calendar day (appointments spanning local midnight, including ending at `00:00:00`, are rejected with `409`).
- **Concurrency & SQLite test limitation**: Automated tests run against isolated in-memory SQLite (`StaticPool`, `PRAGMA foreign_keys=ON`), where SQLAlchemy compiles `.with_for_update()` / `LOCK IN SHARE MODE` as a no-op. MySQL InnoDB row locking (`SELECT ... FOR UPDATE` / `LOCK IN SHARE MODE`) for concurrent ownership changes, timezone updates, and appointment bookings should additionally be verified against a live MySQL instance using two concurrent transactions (`READ COMMITTED` or `REPEATABLE READ`).

---

## Authentication & Authorization

- **User Auth (Staff Dashboard & Admin APIs)**: Password hashing uses Argon2 (`pwdlib[argon2]`); login (`POST /api/v1/auth/login`) returns an HS256 JWT Bearer `access_token` (`JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, default 30 min). `APP_ENV=production` rejects placeholder or short (<32 byte) `JWT_SECRET_KEY` values at startup.
- **Clinic-Scoped RBAC (`clinic_memberships`)**: Every tenant route resolves both the user and an active membership in `{clinic_id}` with explicit role checks across `owner`, `admin`, `doctor`, and `receptionist`:
  - `owner` / `admin`: clinic settings, member/role management (with last-owner protection), patient deactivation, API key lifecycle, and webhook configuration.
  - `receptionist` / `owner` / `admin`: patient intake, shared-family phone authorization, walk-in booking, OPD queue progression, fee collection, and Razorpay payment verification.
  - `doctor`: view assigned schedules, manage appointments/OPD clinical progression, edit patient non-phone fields without unnecessary phone PII exposure on appointment summaries.
- **External Integrations (`api_keys`)**: Automation endpoints under `/api/v1/integrations/*` authenticate via `X-Clinic-API-Key` (`vx_live_*` raw tokens hashed with SHA-256 at rest) and enforce clinic isolation plus granular scopes (`availability:read`, `patients:read`, `patients:write`, `appointments:read`, `appointments:write`).

---

## Database Design & Multi-Tenancy

All tenant entities carry an explicit `clinic_id` foreign key managed across 14 Alembic-tracked relational tables:
- **Tenancy & Access**: `users`, `clinics` (with IANA `timezone`, optional `default_country_code`, and Fernet-encrypted `webhook_secret_encrypted`), `clinic_memberships`, `api_keys`
- **Patients & Identity Safety**: `patients` (indexed `phone_e164` and `phone_digits`, optional shared-phone actor provenance), `patient_phone_locks` (advisory lock rows per `(clinic_id, phone_key)`)
- **Doctors & Schedules**: `doctors`, `doctor_availabilities`, `doctor_time_off`
- **Appointments, Queue & Idempotency**: `appointments` (`token_number`, `service_date`, `source`, `fee_amount`, `payment_status`, `payment_mode`), `appointment_token_counters` (unique per `(clinic_id, doctor_id, service_date)`), `idempotency_keys` (unique per `(clinic_id, idempotency_key)`)
- **Payments (Razorpay TEST MODE)**: `payment_orders`, `payment_webhook_events` (deduplicated by `event_id`)

---

## Interactive API Documentation (Swagger UI & ReDoc)

When running locally (or when `ENABLE_API_DOCS_IN_PROD=true` in a portfolio staging environment):
- **Swagger UI**: `http://127.0.0.1:8000/docs` (grouped across 11 domain tags with `persistAuthorization` enabled)
- **ReDoc**: `http://127.0.0.1:8000/redoc`
- **OpenAPI JSON**: `http://127.0.0.1:8000/openapi.json`
- **Liveness & DB Health**: `GET /api/v1/health` and `GET /api/v1/health/db`

To test endpoints in Swagger UI:
1. Call `POST /api/v1/auth/login` (or `POST /api/v1/auth/register`) and copy the returned `access_token`.
2. Click **Authorize** in Swagger UI and authenticate with the Bearer token (`HTTPBearer`) for clinic routes, or provide a clinic `vx_live_*` key in **`X-Clinic-API-Key`** for `/api/v1/integrations/*`.

---

## Technology Stack

### Backend
- Python 3.13
- FastAPI & Uvicorn
- Pydantic v2 & Pydantic Settings
- SQLAlchemy 2, `PyMySQL`, & `psycopg[binary]` (PostgreSQL / MySQL dual support)
- Alembic
- `pwdlib[argon2]` & `PyJWT`
- Pytest & HTTPX

### Frontend
- React 18 & React Router 7
- Vite 6 & Tailwind CSS
- Axios & Lucide React
- Vitest & React Testing Library
- ESLint

---

## Backend Setup & Execution

### 1. Navigate to the backend directory and create a virtual environment

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. Configure environment variables

From `backend/`, copy the example template and set local values in `backend/.env` (never commit `.env`):

```bash
cp .env.example .env
```

Supported environment variables (see `backend/.env.example` and `backend/.env.production.example`):
- Database: `DATABASE_URL` (`postgresql+psycopg://...`, `postgres://...`, or `mysql+pymysql://...`) OR discrete `DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`
- Security & Docs: `JWT_SECRET_KEY` (32+ bytes), `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`, `CORS_ALLOWED_ORIGINS`, `ENABLE_API_DOCS_IN_PROD`, `INTEGRATION_ENCRYPTION_KEY`
- Rate Limits: `AUTH_RATE_LIMIT_REQUESTS`, `INTEGRATION_RATE_LIMIT_REQUESTS` (single-process in-memory sliding windows)
- Razorpay TEST MODE: `RAZORPAY_KEY_ID` (`rzp_test_*` only), `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`

Ensure your local MySQL database exists:

```sql
CREATE DATABASE IF NOT EXISTS clinic_db;
```

### 3. Run database migrations

From `backend/` (with `.venv` activated):

```bash
alembic upgrade head
alembic current
```

### 4. Run the development server & inspect OpenAPI docs

From `backend/` (with `.venv` activated):

```bash
uvicorn app.main:app --reload
```

- API base: `http://127.0.0.1:8000`
- Interactive Swagger UI: `http://127.0.0.1:8000/docs`

### 5. Run automated tests

From the repository root (or run `pytest -v` directly inside `backend/`):

```bash
cd backend
pytest -v
```

Latest verified offline/SQLite local results:

| Check | Command | Observed Result |
| --- | --- | --- |
| Backend suite | `cd backend && ./.venv/bin/pytest -v` | **189 passed** (in-memory SQLite + Alembic schema parity; excludes live DB concurrency) |
| Frontend tests | `cd frontend && npm test` | **5 files / 40 tests passed** (Vitest + RTL) |
| Frontend lint | `cd frontend && npm run lint` | Passed (0 errors) |
| Frontend build | `cd frontend && npm run build` | Passed (`frontend/dist/` built via Vite) |
| Alembic chain | `cd backend && ./.venv/bin/alembic heads` | Single head `f9a23d5e1b7c` |

### 6. MySQL InnoDB concurrency verification (manual / staging)

1. Run `alembic upgrade head` against a dedicated test/staging MySQL database.
2. Execute two concurrent HTTP requests (e.g. via `asyncio` / two `curl` background calls) targeting `POST /api/v1/clinics/{clinic_id}/appointments` for the same doctor and overlapping `starts_at`/`ends_at` (or concurrent `PATCH /members/{id}` on the remaining owners).
3. Verify one request commits (`201`/`200`) and the competing request returns `409 Conflict` after waiting on the InnoDB `FOR UPDATE` row lock.

---

## End-to-End API Demonstration Sequence

Assuming the server is running at `http://127.0.0.1:8000`:

1. **Register owner & doctor accounts**
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/auth/register \
     -H "Content-Type: application/json" \
     -d '{"email":"owner@example.com","full_name":"Clinic Owner","password":"ChangeMe123!"}'

   curl -s -X POST http://127.0.0.1:8000/api/v1/auth/register \
     -H "Content-Type: application/json" \
     -d '{"email":"doctor@example.com","full_name":"Dr. Maya Patel","password":"ChangeMe123!"}'
   ```
2. **Login as owner** (save `access_token` as `TOKEN`)
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
     -H "Content-Type: application/json" \
     -d '{"email":"owner@example.com","password":"ChangeMe123!"}'
   ```
3. **Create a clinic** (defaults to `Asia/Kolkata` timezone; save returned `id` as `CLINIC_ID`)
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"name":"Sunrise Clinic","slug":"sunrise-clinic","timezone":"Asia/Kolkata"}'
   ```
4. **Add the doctor membership** (save returned `id` as `MEMBERSHIP_ID`)
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/members \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"email":"doctor@example.com","role":"doctor"}'
   ```
5. **Create the doctor profile** (save returned `id` as `DOCTOR_ID`)
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/doctors \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d "{\"clinic_membership_id\":$MEMBERSHIP_ID,\"specialty\":\"General Medicine\",\"consultation_duration_minutes\":30}"
   ```
6. **Configure weekly availability** (e.g. Monday `day_of_week=0`, `09:00`–`17:00` clinic-local time)
   ```bash
   curl -s -X PUT http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/doctors/$DOCTOR_ID/availability \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"periods":[{"day_of_week":0,"start_time":"09:00:00","end_time":"17:00:00"}]}'
   ```
7. **Create a patient** (save returned `id` as `PATIENT_ID`)
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/patients \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"full_name":"Alex Rivera","email":"alex@example.com","phone":"+1 555 010 9999"}'
   ```
8. **Book an appointment** on a future Monday within `09:00`–`17:00` clinic-local time (save returned `id` as `APPT_ID`)
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/appointments \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d "{\"patient_id\":$PATIENT_ID,\"doctor_id\":$DOCTOR_ID,\"starts_at\":\"2027-01-04T10:00:00+05:30\",\"ends_at\":\"2027-01-04T10:30:00+05:30\",\"reason\":\"Routine consultation\"}"
   ```
9. **Retrieve the appointment**
   ```bash
   curl -s http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/appointments/$APPT_ID \
     -H "Authorization: Bearer $TOKEN"
   ```
10. **Cancel the appointment** (releases the slot)
    ```bash
    curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/appointments/$APPT_ID/cancel \
      -H "Authorization: Bearer $TOKEN"
    ```

### Razorpay TEST MODE Payment & Webhook Example

1. **Create server-side TEST order** (`rzp_test_*` configured):
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/appointments/$APPT_ID/razorpay/order \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"fee_amount":"550.00"}'
   ```
2. **Verify Checkout payment signature (`HMAC-SHA256(order_id|payment_id, RAZORPAY_KEY_SECRET)`)**:
   ```bash
   curl -s -X POST http://127.0.0.1:8000/api/v1/clinics/$CLINIC_ID/appointments/$APPT_ID/razorpay/verify \
     -H "Authorization: Bearer $TOKEN" \
     -H "Content-Type: application/json" \
     -d '{"razorpay_order_id":"order_test_1","razorpay_payment_id":"pay_test_1","razorpay_signature":"<hex-hmac>"}'
   ```
3. **Simulate signed Razorpay webhook (`payment.captured`)**:
   ```bash
   BODY='{"event":"payment.captured","payload":{"payment":{"entity":{"id":"pay_test_1","order_id":"order_test_1"}}}}'
   SIG=$(python3 -c 'import hmac, hashlib, os, sys; print(hmac.new(os.environ["RAZORPAY_WEBHOOK_SECRET"].encode(), sys.stdin.buffer.read(), hashlib.sha256).hexdigest())' <<< "$BODY")
   curl -s -X POST http://127.0.0.1:8000/api/v1/webhooks/razorpay \
     -H "X-Razorpay-Signature: $SIG" \
     -H "X-Razorpay-Event-Id: evt_demo_001" \
     -H "Content-Type: application/json" \
     -d "$BODY"
   ```

---

## Frontend Setup & Execution

### 1. Navigate to the frontend directory and install dependencies

From the repository root:

```bash
cd frontend
npm install
```

### 2. Configure frontend environment variables

From `frontend/`, copy the template and set your backend `/api/v1` URL in `frontend/.env` (never commit `.env`):

```bash
cp .env.example .env
```

Supported variable (`frontend/.env.example`):
- `VITE_API_BASE_URL` (defaults to `http://127.0.0.1:8000/api/v1`)

### 3. Run the development server

Start the backend (`uvicorn app.main:app --reload` from `backend/`) and then start Vite from `frontend/` (or from the repository root as shown):

```bash
cd frontend
npm run dev
```

- Frontend URL: `http://127.0.0.1:5173`

### 4. Lint, test, and build

From the repository root (or run the `npm` commands directly inside `frontend/`):

```bash
cd frontend
npm run lint
npm run test
npm run build
```

For a production build targeting a deployed HTTPS API, run from the `frontend/` directory:

```bash
cd frontend
VITE_API_BASE_URL=https://api.yourdomain.com/api/v1 npm run build
```

Production static assets are emitted to `frontend/dist/`.

---

## Demonstration Data Seeding & Reset Procedure (Non-Production Only)

An idempotent CLI seeder (`backend/app/seed_demo.py`) populates a **dedicated demonstration or staging database** with strictly fictional records on reserved `.example` domains:

- **Clinics**: `Oakridge Family Health` (`slug=valoxis-oakridge`, `Asia/Kolkata`, `default_country_code=None` — patients use explicit `+91` E.164 prefixes) and `Harborview Specialty Center` (`slug=valoxis-harborview`, `America/New_York`, `default_country_code=None` — patients use explicit `+1` E.164 prefixes)
- **Demo Accounts** (all 10 users share the operator-chosen `VALOXIS_DEMO_PASSWORD`):

| Email | Role | Clinic |
| --- | --- | --- |
| `elena.rostova@valoxis-demo.example` | `owner` | Oakridge Family Health |
| `arjun.mehta@valoxis-demo.example` | `admin` | Oakridge Family Health |
| `priya.nair@valoxis-demo.example` | `doctor` | Oakridge Family Health |
| `vikram.kapoor@valoxis-demo.example` | `doctor` | Oakridge Family Health |
| `ananya.bose@valoxis-demo.example` | `doctor` | Oakridge Family Health |
| `meera.iyer@valoxis-demo.example` | `receptionist` | Oakridge Family Health |
| `claire.bennett@valoxis-demo.example` | `owner` | Harborview Specialty Center |
| `marcus.reed@valoxis-demo.example` | `doctor` | Harborview Specialty Center |
| `sofia.alvarez@valoxis-demo.example` | `doctor` | Harborview Specialty Center |
| `noah.brooks@valoxis-demo.example` | `receptionist` | Harborview Specialty Center |

- **Safety guards**: Refuses to run when `APP_ENV=production`, requires explicit `--confirm-demo`, and requires an explicit demo password (`VALOXIS_DEMO_PASSWORD` or `--demo-password`).

```bash
cd backend
alembic upgrade head
VALOXIS_DEMO_PASSWORD="<chosen-demo-only-password>" python -m app.seed_demo --confirm-demo
```

Re-running is idempotent (`Clinic.slug`, `User.email`, `Doctor`, `Patient`, `Appointment`). To **reset** a disposable PostgreSQL demo schema cleanly: drop/recreate the schema in that demo DB, then re-run `alembic upgrade head` followed by `python -m app.seed_demo --confirm-demo`.

---

## Security, Limitations & Remaining Deployment Blockers

- **Single-process in-memory rate limiting**: Both `auth_rate_limiter` and `integration_rate_limiter` store sliding-window timestamps per worker process. Scaling horizontally across multiple Uvicorn workers or PaaS containers requires backing them with shared Redis before relying on them for distributed brute-force/enumeration protection.
- **Database & Phone Parser Caveats**:
  - `backend/requirements.txt` includes `psycopg[binary]>=3.2,<4.0` for PostgreSQL (`postgres://` / `postgresql+psycopg://`), and historical Alembic migrations were updated to dialect-portable booleans (`sa.true()` / `sa.false()`), **however** `psycopg` driver connectivity and live PostgreSQL/MySQL concurrent transactions have not yet been executed in this local workspace. Run `alembic upgrade head` + `/api/v1/health/db` on your target PostgreSQL/MySQL database before go-live.
  - Phone normalization (`app/core/phone.py`) uses deterministic country prefix parsing rather than Google `libphonenumber` metadata because offline packaging prevented installing `phonenumbers`; verify non-listed country rules or swap in `phonenumbers` inside `app/core/phone.py` if expanding internationally beyond explicit `+CC...` E.164 inputs.
- **Payment Gateway Scope**: Only Razorpay **TEST MODE** (`rzp_test_*`) backend order creation, payment signature verification, and webhook reconciliation are implemented (`rzp_live_*` keys are rejected). Moving to real money requires PCI/compliance review, frontend Checkout UI wiring if self-serve booking is added, and live-mode credential opt-in.
- **Token storage & expiry handling (`localStorage` vs `HttpOnly` cookies)**: Because the backend issues Bearer JWTs from `POST /api/v1/auth/login`, the frontend stores short-lived `access_token` and expiry in `localStorage` and enforces CSP via `frontend/vercel.json`. Moving to `HttpOnly; Secure; SameSite=Lax` refresh cookies is recommended before commercial client onboarding.
- **Clinic discovery & soft deactivation**: Active clinic `doctor` accounts can view clinic appointments without patient phone exposure on doctor appointment DTOs/queue views; soft-deactivated records do not have self-serve reactivation endpoints yet.

---

## Screenshots & Portfolio Walkthrough

For client demonstrations, see [Portfolio Showcase & 5-Minute Demo Script](docs/PORTFOLIO_SHOWCASE.md).

Core screens available when running locally with seeded `.example` demo data (`uvicorn` + `vite`):
- **Interactive Swagger UI** (`/docs`) — 47 documented endpoints across 11 tags with Bearer JWT & `X-Clinic-API-Key` authorization.
- **OPD Queue Board** (`/queue`) — Doctor-grouped today's queue, atomic token badges, one-click Check In / Start Consultation / Complete, Walk-In Quick Book modal, and cash/UPI/card payment modal.
- **Appointments & Patient Directory** (`/appointments`, `/patients`) — Clinic-local calendar filter, paginated patient search, and shared-family phone confirmation workflow.
- **Clinic Settings & Integrations** (`/settings`) — Clinic `default_country_code` configuration, scoped `vx_live_*` API key rotation, and encrypted outbound HMAC webhook controls.

*(Local screenshot capture via headless Chromium against localhost preview was skipped during sandboxed automated runs because loopback TCP calls from subprocess browsers are disabled inside the sandbox; screenshots can be captured cleanly on a standard workstation using non-production `.example` demo data.)*

---

## Documentation

- [Portfolio Showcase & Demo Script](docs/PORTFOLIO_SHOWCASE.md) — 60-second client pitch, architecture summary, 9 core backend capabilities, 3 client use cases, and 5-minute walkthrough.
- [n8n & WhatsApp Integration Guide](docs/N8N_WHATSAPP_INTEGRATION.md) — API keys, idempotent booking, HMAC webhook verification, and workflow design.
- [Deployment Guide](DEPLOYMENT.md) — Low-cost **PostgreSQL (Neon/Render) + FastAPI (Render) + Vercel** and **Railway (MySQL) + Vercel** deployment guides, backups, and cost notes.
- [Future AI Architecture (Not Implemented)](docs/AI_ARCHITECTURE.md) — Planned RAG, pre-retrieval tenant authorization, human-approved scheduling assistance, and free local dev architecture.

---

## Deployment Checklist

1. Set `APP_ENV=production`, `APP_DEBUG=false`, a cryptographically random `JWT_SECRET_KEY` (32+ bytes), `INTEGRATION_ENCRYPTION_KEY`, and your PostgreSQL (`postgresql://...`) or MySQL `DATABASE_URL` in backend environment variables.
2. Restrict `CORS_ALLOWED_ORIGINS` to exact HTTPS frontend origins and keep `ENABLE_API_DOCS_IN_PROD=false` unless deliberately exposing portfolio `/docs`.
3. From `backend/`, run `alembic upgrade head` against the target database and verify `/api/v1/health/db`.
4. From the `frontend/` directory, build `frontend/dist/` with `VITE_API_BASE_URL=https://your-api.example/api/v1 npm run build` and deploy with SPA rewrites (`frontend/vercel.json`).
5. From `backend/`, run FastAPI behind TLS/HTTPS using Uvicorn (`uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`).
