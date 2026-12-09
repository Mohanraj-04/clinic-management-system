# Valoxis Clinic OS — Deployment Guide

This guide documents how to deploy **Valoxis Clinic OS** using **Railway** (FastAPI + MySQL) OR a **₹0/Low-Cost PostgreSQL stack** (**Render Web Service** + **Neon/Render Managed PostgreSQL**) paired with **Vercel** (React + Vite frontend).

> **Note**: This document describes deployment setup steps only. Following this guide does not mean the application has already been deployed live or certified as production-ready; verify `alembic upgrade head`, `/api/v1/health/db`, and concurrent row-locking behavior against your provisioned DB before live traffic.

---

## 1. Architecture Overview

```text
User Browser (HTTPS)
   │
   ▼
Vercel Edge / Static CDN (frontend/dist)
   │  VITE_API_BASE_URL=https://your-backend.up.railway.app/api/v1
   │  Authorization: Bearer <JWT>
   ▼
Railway FastAPI Service (backend/, 0.0.0.0:$PORT)
   │  Private Network (mysql.railway.internal:3306)
   ▼
Railway Managed MySQL Database
```

Why this architecture works well for a first production deployment:
- **Frontend on Vercel**: Static assets load globally from a CDN, and `frontend/vercel.json` rewrites SPA routes (such as `/appointments` or `/patients`) to `/index.html` so direct browser refreshes do not return 404 errors.
- **Backend + MySQL on Railway**: Both run in the same Railway project so FastAPI can reach MySQL over Railway's private network instead of exposing your database directly on the public internet.

---

## 2. Prerequisites

- GitHub account with access to [Mohanraj-04/clinic-management-system](https://github.com/Mohanraj-04/clinic-management-system) (`main` branch).
- Verified clean working tree and passing backend/frontend tests locally.
- [Railway](https://railway.com) account for FastAPI + MySQL.
- [Vercel](https://vercel.com) account for the React + Vite frontend.
- Local `mysqldump` and `mysql` client tools (only needed for manual backups/restores).

---

## 3. Railway Account Setup

1. Sign up or log in to [Railway](https://railway.com) with your GitHub account.
2. Connect GitHub repository permissions for `Mohanraj-04/clinic-management-system`.
3. Create **one Railway Project** (for example, `valoxis-clinic-prod`) that will contain two services:
   - Service 1: **MySQL** (managed database)
   - Service 2: **Backend API** (FastAPI from `backend/`)

---

## 4. MySQL Provisioning on Railway

1. Inside your Railway project, click **+ Create** -> **Database** -> **Add MySQL**.
2. Keep the MySQL service **private** (do **not** enable public TCP proxy unless you temporarily need to run an external backup/migration tool, and disable it afterward).
3. Do **not** copy local development/QA test data (`clinic_db`) into production. Start production with an empty schema migrated cleanly by Alembic.
4. Railway exposes MySQL variables inside the database service (including `MYSQL_URL`, `MYSQLHOST`, `MYSQLPORT`, `MYSQLUSER`, `MYSQLPASSWORD`, `MYSQLDATABASE`). Reference these securely from the FastAPI service using Railway variable references.

---

## 5. Backend Deployment on Railway (Dashboard Setup)

Configure the Railway backend service directly in the **Railway Dashboard** (this repository intentionally omits legacy `railway.toml` Config-as-Code so Dashboard settings act as the single source of truth):

1. Inside the same Railway project, click **+ Create** -> **GitHub Repo** -> select `Mohanraj-04/clinic-management-system`.
2. Open **Backend Service -> Settings** in the Railway dashboard and configure:
   - **Root Directory**: `backend`
   - **Branch**: `main`
   - **Pre-deploy Command**: `alembic upgrade head`
   - **Start Command**: `sh -c 'uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}'`
   - **Health-check Path**: `/api/v1/health`
3. Confirm `backend/.python-version` (`3.13`) is present so Railway installs the matching Python runtime.
4. Why these settings matter:
   - `0.0.0.0` binds FastAPI to all container network interfaces, and `${PORT:-8000}` adapts to Railway's dynamic `PORT`.
   - `/api/v1/health` gives Railway a lightweight liveness probe without querying MySQL on every interval, while `/api/v1/health/db` lets you verify MySQL connectivity explicitly after deployment.

---

## 6. Backend Environment Variables

Set these variables under **Backend Service -> Variables** on Railway (see `backend/.env.production.example` for a template; never commit real secrets):

| Variable | Example / Placeholder Value | Purpose |
| --- | --- | --- |
| `APP_NAME` | `Valoxis Clinic OS API` | FastAPI application title |
| `APP_ENV` | `production` | Enables strict production safety checks and disables `/docs`, `/redoc`, and `/openapi.json` by default |
| `ENABLE_API_DOCS_IN_PROD` | `false` | Optional toggle (`true` exposes Swagger/ReDoc on portfolio deployments without disabling production guards) |
| `APP_DEBUG` | `false` | Must be `false` in production (enforced at startup) |
| `DATABASE_URL` | `postgresql://...` or `${{MySQL.MYSQL_URL}}` | Automatically normalized to `postgresql+psycopg://` or `mysql+pymysql://` |
| `JWT_SECRET_KEY` | `<48+ random chars>` | Signs and verifies Bearer JWTs (production rejects placeholders or secrets under 32 bytes) |
| `JWT_ACCESS_TOKEN_EXPIRE_MINUTES` | `30` | Access token lifetime in minutes |
| `CORS_ALLOWED_ORIGINS` | `https://your-app.vercel.app` | Exact allowed frontend origin(s), comma-separated, never `*` |
| `TRUST_PROXY_HEADERS` | `true` | Set `true` behind Render/Railway's reverse proxy so rate limiting reads client IP from `X-Forwarded-For` |
| `RATE_LIMIT_ENABLED` | `true` | Enables sliding-window rate limiting on auth & integration routes (single-process memory) |
| `AUTH_RATE_LIMIT_REQUESTS` | `30` | Maximum auth requests per client IP per window |
| `INTEGRATION_RATE_LIMIT_REQUESTS` | `60` | Maximum `/api/v1/integrations/*` requests per `(clinic, key, IP)` per window |
| `REQUEST_MAX_BODY_BYTES` | `1048576` | Rejects HTTP request bodies exceeding this byte size with `413` |
| `INTEGRATION_ENCRYPTION_KEY` | `<32+ random chars>` | Required in production to Fernet-encrypt clinic webhook signing secrets |
| `RAZORPAY_KEY_ID` | `rzp_test_...` | Optional Razorpay **TEST MODE** key (`rzp_live_*` is blocked by settings validation) |
| `RAZORPAY_KEY_SECRET` | `<test-secret>` | Razorpay TEST MODE key secret for Checkout HMAC-SHA256 verification |
| `RAZORPAY_WEBHOOK_SECRET` | `<webhook-secret>` | Secret for verifying `X-Razorpay-Signature` on `POST /api/v1/webhooks/razorpay` |
| `WEBHOOK_TIMEOUT_SECONDS` | `5` | Bounded HTTP timeout per outbound webhook attempt |
| `WEBHOOK_MAX_ATTEMPTS` | `2` | Maximum delivery attempts on transient webhook errors |
| `WEBHOOK_ALLOW_HTTP_IN_DEV` | `false` | Always keep `false` in production so outbound webhooks require HTTPS |

Generate a fresh `JWT_SECRET_KEY` locally without saving it into Git files:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

### Important Note on `DATABASE_URL` vs `DB_*`
`backend/app/core/config.py` supports both discrete variables (`DB_HOST`, `DB_PORT`, `DB_USER`, `DB_PASSWORD`, `DB_NAME`) and `DATABASE_URL` / `MYSQL_URL`. In Railway production, leave discrete `DB_*` unset and set `DATABASE_URL=${{MySQL.MYSQL_URL}}` so Railway resolves the private internal hostname (`mysql.railway.internal`) automatically.

---

## 7. Alembic Migration Commands

When **Pre-deploy Command** is set to `alembic upgrade head` in the Railway backend service dashboard (Section 5), Railway executes Alembic schema migrations automatically before switching traffic to a new deployment.

If you need to inspect or run migrations manually using the Railway CLI against the linked production environment (from `backend/`):

```bash
cd backend
railway run alembic current
railway run alembic heads
railway run alembic upgrade head
```

Never run production `DATABASE_URL` migrations from your local machine unless you have verified the active Railway project/environment (`railway status`) and confirmed you are not pointing at local `clinic_db`.

---

## 8. Vercel Setup (Frontend)

1. Log in to [Vercel](https://vercel.com) with GitHub and click **Add New... -> Project**.
2. Import `Mohanraj-04/clinic-management-system`.
3. Configure **Build & Development Settings**:
   - **Root Directory**: `frontend`
   - **Framework Preset**: `Vite`
   - **Install Command**: `npm ci`
   - **Build Command**: `npm run build`
   - **Output Directory**: `dist`
4. Ensure `frontend/vercel.json` is present with security response headers (CSP, `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy`, `Permissions-Policy`) and SPA rewrites:

   ```json
   {
     "$schema": "https://openapi.vercel.sh/vercel.json",
     "headers": [
       {
         "source": "/(.*)",
         "headers": [
           {
             "key": "Content-Security-Policy",
             "value": "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com data:; img-src 'self' data: blob:; connect-src 'self' https:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'; upgrade-insecure-requests"
           },
           {
             "key": "X-Content-Type-Options",
             "value": "nosniff"
           },
           {
             "key": "X-Frame-Options",
             "value": "DENY"
           },
           {
             "key": "Referrer-Policy",
             "value": "strict-origin-when-cross-origin"
           },
           {
             "key": "Permissions-Policy",
             "value": "camera=(), microphone=(), geolocation=()"
           }
         ]
       }
     ],
     "rewrites": [
       {
         "source": "/(.*)",
         "destination": "/index.html"
       }
     ]
   }
   ```

   This enforces browser security headers and prevents 404 errors when refreshing React Router routes like `/appointments`, `/patients`, or `/doctors/1`.

---

## 9. Frontend Environment Variables

In Vercel -> **Project Settings -> Environment Variables** (see `frontend/.env.production.example`), add:

| Variable | Example Value | Scope |
| --- | --- | --- |
| `VITE_API_BASE_URL` | `https://your-backend.up.railway.app/api/v1` | Production (and Preview if pointing to staging API) |

Security rule: **Never** store database passwords, `JWT_SECRET_KEY`, or private API keys in `VITE_*` variables. Anything prefixed with `VITE_` is embedded into public browser JavaScript at build time.

---

## 10. CORS Configuration

1. Deploy the Vercel frontend first (or note its final `https://your-frontend.vercel.app` or custom domain URL).
2. In Railway **Backend Service -> Variables**, set:

   ```text
   CORS_ALLOWED_ORIGINS=https://your-frontend.vercel.app
   ```

   - Do **not** include a trailing slash (`/`).
   - Do **not** use `*` (`Settings` rejects `*` in production).
   - To allow multiple origins (such as a custom domain plus Vercel domain), comma-separate them:
     `https://app.yourdomain.com,https://your-frontend.vercel.app`
3. Redeploy the Railway backend after changing `CORS_ALLOWED_ORIGINS` so FastAPI reloads the allowlist.
4. Redeploy Vercel after setting or changing `VITE_API_BASE_URL` because Vite embeds `VITE_*` values during `npm run build`.

---

## 11. Health-Check Verification

FastAPI exposes two health-check endpoints under `/api/v1`:
- **`/api/v1/health`**: Fast application liveness check (`status`, `service`, `environment`) used for Railway's continuous health-check probe.
- **`/api/v1/health/db`**: Database connectivity check running `SELECT 1` against MySQL (`200 OK` when connected, `503 Service Unavailable` without leaking credentials if unreachable).

After both deployments finish, verify both endpoints using `curl` (replace the placeholder domain with your Railway backend domain):

```bash
curl -i https://your-backend.up.railway.app/api/v1/health
curl -i https://your-backend.up.railway.app/api/v1/health/db
```

Expected responses:
- `/api/v1/health` -> `HTTP/2 200`, `{"status":"ok","service":"Valoxis Clinic OS API","environment":"production"}`
- `/api/v1/health/db` -> `HTTP/2 200`, `{"status":"ok","database":"connected","detail":"Database connection succeeded."}`

Then open your Vercel URL in an incognito browser window and verify:
1. Direct refresh on `/login` and `/appointments` works without Vercel 404 errors.
2. Registering a test clinic user, creating a clinic, adding a patient, creating a doctor profile, configuring availability, and booking an appointment all return `200`/`201` with zero CORS errors in DevTools Console.

---

## 12. Domain and HTTPS Setup

- **Vercel** and **Railway** automatically issue and renew TLS certificates for default `.vercel.app` and `.up.railway.app` domains.
- To connect custom domains (for example `app.yourdomain.com` on Vercel and `api.yourdomain.com` on Railway):
  1. Add `app.yourdomain.com` in Vercel -> **Settings -> Domains** and create the `CNAME` / `A` DNS record at your registrar.
  2. Add `api.yourdomain.com` in Railway -> **Backend Service -> Settings -> Networking -> Custom Domain** and add the `CNAME` record.
  3. Update `VITE_API_BASE_URL=https://api.yourdomain.com/api/v1` in Vercel and redeploy Vercel.
  4. Update `CORS_ALLOWED_ORIGINS=https://app.yourdomain.com` in Railway and redeploy Railway.

---

## 13. Backup and Restore Instructions

Use layered backup mechanisms and clearly distinguish platform volume snapshots, binary-log recovery, and logical SQL exports:

### 13.1 Railway Scheduled Volume Backups
- Enable **Scheduled Volume Backups** in your Railway MySQL service settings.
- Volume backups capture block-level snapshots of Railway's persistent MySQL disk on the schedule supported by your Railway plan.

### 13.2 MySQL Point-in-Time Recovery (PITR)
- **Point-in-time recovery (PITR)** restores data up to a chosen timestamp between snapshots by replaying MySQL binary logs (`binlog`) on top of a baseline backup.
- Verify in Railway's MySQL documentation and your service configuration whether binary logging and automated PITR are supported and enabled before relying on timestamp-level recovery.

### 13.3 Manual Logical Backups (`mysqldump`)
Use `--single-transaction` for consistent InnoDB logical SQL exports without locking clinic traffic. Never store `.sql` backups inside the Git repository.

```bash
mkdir -p ~/backups
mysqldump \
  --host=<MYSQLHOST> \
  --port=<MYSQLPORT> \
  --user=<MYSQLUSER> \
  --password \
  --single-transaction \
  --routines \
  --triggers \
  <MYSQLDATABASE> > ~/backups/valoxis_clinic_$(date +%Y%m%d_%H%M%S).sql
```

If running `mysqldump` from outside Railway, enable Railway's MySQL TCP proxy only for the duration of the backup and disable public TCP access immediately afterward.

### 13.4 Safe Restore Testing
**Always test restores against a separate staging or temporary test database—never overwrite production or local `clinic_db` without a verified pre-restore backup:**

```bash
mysql \
  --host=<STAGING_DB_HOST> \
  --port=<STAGING_DB_PORT> \
  --user=<STAGING_DB_USER> \
  --password \
  <STAGING_DB_NAME> < ~/backups/valoxis_clinic_YYYYMMDD_HHMMSS.sql
```

---

## 14. Troubleshooting

| Symptom | Likely Cause | Fix |
| --- | --- | --- |
| Backend crashes at startup with `ValueError` | `APP_ENV=production` validation caught `APP_DEBUG=true`, weak/missing `JWT_SECRET_KEY`, missing DB config, or wildcard CORS | Fix variables in Railway -> Variables and redeploy |
| Browser shows `Unable to reach the clinic API server` or CORS error | `VITE_API_BASE_URL` missing/wrong, or `CORS_ALLOWED_ORIGINS` does not match Vercel URL exactly | Match exact `https://...` origin (no trailing `/`), then redeploy |
| Refreshing `/patients` on Vercel returns 404 | `frontend/vercel.json` rewrite missing or Vercel Root Directory not set to `frontend` | Ensure Root Directory is `frontend` and `frontend/vercel.json` exists |
| `/api/v1/health/db` returns `503` | Wrong `DATABASE_URL`, MySQL still booting, or missing `MYSQL_URL` link | Verify `DATABASE_URL=${{MySQL.MYSQL_URL}}` in Railway backend variables |
| Database tables missing (`500` on login/register) | Migrations did not run | Check Railway Pre-deploy logs for `alembic upgrade head` |

---

## 15. Rollback Procedure

1. **Application code rollback (Railway & Vercel)**:
   - On **Railway**: Open Backend Service -> **Deployments**, select the previous healthy deployment, and click **Redeploy / Rollback**.
   - On **Vercel**: Open **Deployments**, select the previous working deployment, and click **Promote to Production** (instant rollback).
2. **Database schema rollback (use caution)**:
   - Prefer forward-fix migrations over `alembic downgrade` in production to avoid dropping columns or data.
   - If a migration genuinely must be reverted before traffic uses it, restore from your pre-deploy MySQL backup or run `alembic downgrade -1` after verifying data safety.

---

## 16. Estimated Ongoing Service Costs & Free-Hosting Constraints

Check official pricing pages before activating any plan, as free-tier quotas and resource limits change frequently:

- **Railway** ([Railway Pricing](https://railway.com/pricing)):
  - **Trial / Free tier**: New accounts receive an initial limited trial credit; the ongoing Free plan includes a small monthly credit cap, limited volumes, and **sleeps services after inactivity** (causing cold-start latency). It is suitable for personal portfolio testing only until trial/monthly credits expire—managed MySQL containers continuously consume metered compute/volume credits when active.
  - **Hobby plan**: Starts at **$5/month**, including **$5/month** of usage credits and always-on services (no sleeping). Resources are metered per second (~$10/GB-month RAM, ~$20/vCPU-month CPU, ~$0.15/GB-month persistent volume).
  - **Pro plan**: Starts at **$20/month** for teams/higher limits.
- **Vercel** ([Vercel Pricing](https://vercel.com/pricing)):
  - **Hobby plan**: **$0/month** — strictly for **personal / non-commercial** portfolio projects only.
  - **Pro plan**: **$20/month per seat** — required for **commercial clinic/client production deployments**, team collaboration, and commercial SLA/limits.

### Low-Cost PostgreSQL Portfolio Path (Neon + Render Free Tier + Vercel Hobby)
The backend supports PostgreSQL cleanly alongside MySQL (`psycopg[binary]>=3.2,<4.0` in `backend/requirements.txt`, `postgres://`/`postgresql://` -> `postgresql+psycopg://` URL normalization in `app/core/config.py`, dialect-portable booleans `sa.true()`/`sa.false()` across all Alembic migrations, and SQLSTATE `40P01` deadlock retry detection in `app/services/clinic_membership_service.py`):
- **Database (Neon PostgreSQL)**: Provision a free **Neon** PostgreSQL database and copy its TLS connection string (`?sslmode=require`). Keep `DB_USER` and `DB_NAME` **unset** in Render so `DATABASE_URL` is used instead of discrete MySQL settings.
- **Backend Web Service (Render Free Tier)**:
  - **Root Directory**: `backend`
  - **Runtime / Python Version**: Configured via `backend/.python-version` (`3.13`), or set `PYTHON_VERSION=3.13.5` in Render Environment.
  - **Build Command**: `pip install -r requirements.txt`
  - **Migrations (Render Free Tier caveat)**: Render Free web services do **not** include Pre-Deploy Commands or interactive Shell access. Run `alembic upgrade head` either remotely against Neon's TLS URL from a trusted operator terminal/CI job **before** deploy, or prefix the Start Command (single Uvicorn worker):
    `alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}`
  - **Health Check Path**: `/api/v1/health`
  - **Required Production Env Vars**: `APP_ENV=production`, `APP_DEBUG=false`, `DATABASE_URL`, `JWT_SECRET_KEY`, `CORS_ALLOWED_ORIGINS` (exact HTTPS Vercel origin), `TRUST_PROXY_HEADERS=true`, `WEBHOOK_ENCRYPTION_ENABLED=true`, and `INTEGRATION_ENCRYPTION_KEY`.
  - Note: Render Free web services spin down after inactivity (cold-start latency on first request); upgrading to Starter removes cold starts.
- **Frontend (Vercel Hobby)**:
  - Keep **Root Directory** = `frontend`, `VITE_API_BASE_URL=https://<your-render-service>.onrender.com/api/v1`, and verify `frontend/vercel.json` CSP/SPA rewrites.
- **Important Pre-Launch Verification**: Live `psycopg` connection pooling and two-transaction PostgreSQL `FOR UPDATE` row locking were **not** executed locally in the offline SQLite test sandbox; verify `alembic upgrade head`, `GET /api/v1/health/db`, and concurrent booking tests directly on the target PostgreSQL instance after deployment.

---

## 17. Future Self-Hosted VPS Deployment Path (Separate From Railway/Vercel)

When outgrowing PaaS hosting or deploying onto a dedicated client VPS (for example, Ubuntu 24.04 LTS on DigitalOcean, Hetzner, or AWS EC2), keep that setup separate from Railway/Vercel:

1. **Server & SSH hardening**:
   - Create a non-root `deploy` user with `sudo`, configure SSH key-only authentication (`PasswordAuthentication no`), and enable UFW (`ufw allow OpenSSH`, `ufw allow 'Nginx Full'`, `ufw enable` — never expose MySQL port `3306` or Uvicorn port `8000` publicly).
2. **Database**:
   - Install MySQL 8+ bound only to `127.0.0.1`, create a dedicated least-privilege MySQL user for `clinic_db`, and schedule automated `mysqldump` backups to off-server encrypted storage.
3. **Backend systemd service** (`/etc/systemd/system/valoxis-api.service`):
   - Run `uvicorn app.main:app --host 127.0.0.1 --port 8000` from `/opt/valoxis/backend` using a dedicated `.venv`, loading secrets from a `0600` environment file (`/etc/valoxis/api.env`) outside Git.
4. **Frontend build & Nginx reverse proxy**:
   Run the production build **inside the `frontend/` directory**, then copy the resulting `frontend/dist/` files to `/var/www/valoxis-frontend`:

   ```bash
   cd frontend
   npm ci
   VITE_API_BASE_URL=https://api.yourdomain.com/api/v1 npm run build
   ```

   Configure Nginx (`/etc/nginx/sites-available/valoxis-clinic`) to serve static assets with SPA fallback and proxy `/api/` requests to Uvicorn:

   ```nginx
   server {
       listen 80;
       server_name app.yourdomain.com;

       root /var/www/valoxis-frontend;
       index index.html;

       location / {
           try_files $uri $uri/ /index.html;
       }

       location /api/ {
           proxy_pass http://127.0.0.1:8000;
           proxy_set_header Host $host;
           proxy_set_header X-Real-IP $remote_addr;
           proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
           proxy_set_header X-Forwarded-Proto $scheme;
       }
   }
   ```

5. **HTTPS**:
   - Issue and auto-renew Let's Encrypt TLS certificates with Certbot (`certbot --nginx -d app.yourdomain.com -d api.yourdomain.com`).
6. **Optional Docker packaging later**:
   - Docker is **not** required for the initial Railway/Vercel deployment. Once moving to a multi-server VPS or container orchestrator, a multi-stage `Dockerfile` can package `backend/` cleanly alongside `alembic upgrade head`.
