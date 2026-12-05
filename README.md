# Clinic Management System

Multi-tenant clinic appointment and front-desk management application built with **FastAPI**, **SQLAlchemy 2**, **MySQL**, and **Alembic** on the backend, and **React**, **Vite**, and **Tailwind CSS** on the frontend.

> **Status**: Full-stack implementation (demonstration / pre-production build — automated tests and live local integration checks passed, but not production-hardened or clinically validated). Review the security limitations and deployment checklist before public hosting.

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

### Backend
- Python 3.13
- FastAPI & Uvicorn
- Pydantic v2 & Pydantic Settings
- SQLAlchemy 2 & PyMySQL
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
- `CORS_ALLOWED_ORIGINS` (comma-separated frontend origins, defaults to `http://localhost:5173,http://127.0.0.1:5173`)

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

## Security & API Limitations

- **Token storage**: Because the backend issues Bearer JWTs from `POST /api/v1/auth/login` rather than `HttpOnly` refresh/session cookies, the frontend stores the short-lived `access_token` and expiry timestamp in `localStorage`, strips it on logout or `401` responses, and never logs tokens to the console. For public production deployments, avoid untrusted third-party scripts (strict CSP) or migrate token transport to `HttpOnly`, `Secure`, `SameSite` cookies.
- **CORS**: `backend/app/main.py` enables `CORSMiddleware` scoped strictly to `settings.cors_origins` (`CORS_ALLOWED_ORIGINS`) with `allow_credentials=False` and explicit `Authorization` / `Content-Type` headers. Set `CORS_ALLOWED_ORIGINS` to your deployed frontend origin(s) in production.
- **Clinic discovery gap**: The backend API currently exposes `POST /api/v1/clinics` and `GET /api/v1/clinics/{clinic_id}` (no global `GET /api/v1/clinics` listing of a user's memberships). First-time members joining an existing clinic connect once via its numeric Clinic ID; connected workspaces are remembered per user in the browser.
- **Reactivation**: Deactivated clinic members, patients, doctors, and clinics are soft-deactivated and excluded from default list endpoints; reactivation endpoints are not implemented in the backend API.

---

## Deployment Checklist

1. Set `APP_ENV=production`, `APP_DEBUG=false`, a cryptographically random `JWT_SECRET_KEY` (32+ bytes), and production MySQL credentials in backend environment variables.
2. Restrict `CORS_ALLOWED_ORIGINS` to exact HTTPS frontend origins.
3. From `backend/`, run `alembic upgrade head` against the production MySQL database.
4. From the `frontend/` directory, build the production frontend bundle (VITE_API_BASE_URL=https://api.yourdomain.com/api/v1 npm run build) and serve `frontend/dist/` over HTTPS (configuring SPA fallback to `index.html`).
5. From `backend/`, run FastAPI behind TLS/HTTPS using an ASGI process manager (`uvicorn app.main:app --host 0.0.0.0 --port 8000`).
