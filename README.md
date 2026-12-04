# Clinic Management System

Multi-tenant clinic appointment and front-desk management backend built with **FastAPI**, **SQLAlchemy 2**, **MySQL**, and **Alembic**.

> **Status**: Backend MVP (early development / demonstration build — not production-hardened or clinically validated).

---

## Architecture

Modular monolith inside `backend/app/`:

- `models/` — SQLAlchemy 2 ORM models (`Clinic`, `User`, `ClinicMembership`, `Patient`, `Doctor`, `DoctorAvailability`, `DoctorTimeOff`, `Appointment`).
- `schemas/` — Pydantic v2 request/response schemas with strict validation (`extra="forbid"`).
- `services/` — Business logic, transaction management, row-level concurrency locking (`SELECT ... FOR UPDATE`), and domain exceptions decoupled from HTTP.
- `dependencies/` — Reusable JWT authentication (`get_current_user`) and clinic-scoped RBAC (`get_current_clinic_membership`, `require_clinic_roles`).
- `routers/` — Versioned `/api/v1` FastAPI endpoints (`health`, `auth`, `clinics`, `clinic_members`, `patients`, `doctors`, `doctor_schedules`, `appointments`).
- `alembic/` — Schema migrations chained under `backend/alembic/versions/`.
- `tests/` — Isolated SQLite in-memory test suites with foreign keys enabled and Alembic schema parity.

---

## Implemented Features

- **Authentication**: User registration (Argon2 password hashing via `pwdlib`), JWT HS256 login, and `/api/v1/auth/me`.
- **Clinics & Multi-Tenant RBAC**: Clinic creation (atomic creator `owner` membership, configurable IANA `timezone` defaulting to `Asia/Kolkata`), retrieval, partial updates (timezone changes allowed only while no availability, time-off, or appointment records exist), and soft deactivation; clinic-scoped roles (`owner`, `admin`, `doctor`, `receptionist`).
- **Membership Management**: List active members, add existing users by normalized email, update roles with last-owner and privilege-escalation safeguards, and deactivate memberships.
- **Patient Management**: Clinic-scoped patient records (create, list, retrieve, update, soft deactivation) with strict cross-clinic isolation.
- **Doctor Management & Availability**: Clinic-scoped doctor profiles linked to active `doctor` memberships, weekly recurring clinic-local working hours (multiple periods/day, overlap prevention), and full-day/multi-day clinic-local time-off entries.
- **Appointment Scheduling**: Clinic-scoped booking, clinic-local calendar date & status filtering/pagination (`date`, `doctor_id`, `patient_id`, `status`, `limit`, `offset`), rescheduling, lifecycle status transitions (`scheduled`, `confirmed`, `checked_in`, `completed`, `cancelled`, `no_show`), cancellation slot release, and MySQL InnoDB locking (`Doctor -> Clinic (shared) -> Patient / Schedule / Appointment`) to prevent overlapping double-bookings.

### Timezone & Concurrency Notes

- **Timezone policy**: Each `Clinic` stores a validated IANA `timezone` identifier (default `Asia/Kolkata`). Doctor weekly availability (`start_time`, `end_time`) and time-off (`start_date`, `end_date`) represent **clinic-local** wall-clock times/calendar dates, and `GET /appointments?date=YYYY-MM-DD` filters by the clinic-local calendar day (including 23h/25h DST days). Appointment `starts_at`/`ends_at` payloads require explicit timezone offsets, are stored and compared for conflicts in UTC, and must stay within a single clinic-local calendar day (appointments spanning local midnight, including ending at `00:00:00`, are rejected with `409`).
- **Concurrency & SQLite test limitation**: Automated tests run against isolated in-memory SQLite (`StaticPool`, `PRAGMA foreign_keys=ON`), where SQLAlchemy compiles `.with_for_update()` / `LOCK IN SHARE MODE` as a no-op. MySQL InnoDB row locking (`SELECT ... FOR UPDATE` / `LOCK IN SHARE MODE`) for concurrent ownership changes, timezone updates, and appointment bookings should additionally be verified against a live MySQL instance using two concurrent transactions (`READ COMMITTED` or `REPEATABLE READ`).

---

## Technology Stack

- Python 3.13
- FastAPI & Uvicorn
- Pydantic v2 & Pydantic Settings
- SQLAlchemy 2 & PyMySQL
- Alembic
- `pwdlib[argon2]` & `PyJWT`
- Pytest & HTTPX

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

Copy the example template and set local values in `backend/.env` (never commit `.env`):

```bash
cp .env.example .env
```

Required / supported environment variable names (see `backend/.env.example` for placeholders):
- `APP_NAME`
- `APP_ENV`
- `APP_DEBUG`
- `DB_HOST`
- `DB_PORT`
- `DB_USER`
- `DB_PASSWORD`
- `DB_NAME`
- `JWT_SECRET_KEY` (must be at least 32 bytes)
- `JWT_ACCESS_TOKEN_EXPIRE_MINUTES`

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

```bash
uvicorn app.main:app --reload
```

- API base: `http://127.0.0.1:8000`
- Interactive Swagger UI: `http://127.0.0.1:8000/docs`

### 5. Run automated tests

```bash
cd backend
pytest -v
```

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
