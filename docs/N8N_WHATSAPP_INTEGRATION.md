# Valoxis Clinic OS — n8n & WhatsApp Business Cloud Integration Guide

> **Status & Scope Notice**: Valoxis Clinic OS provides the multi-tenant Integration REST API (`/api/v1/integrations/*`), idempotent booking, and signed outbound webhooks documented here. External n8n workflow nodes and Meta WhatsApp Business Cloud API credentials are **not** provisioned inside this repository — clinic administrators configure those in their own n8n instance and Meta Developer Portal.

---

## 1. Architecture Overview

1. **Inbound Automation (WhatsApp -> n8n -> Valoxis API)**:
   - A patient messages your clinic's WhatsApp Business number.
   - Meta Cloud API delivers the webhook to your n8n workflow.
   - n8n queries **Valoxis Clinic OS** (`/api/v1/integrations/*`) using a scoped `X-Clinic-API-Key` header to check doctor availability, look up/register the patient by phone, and book an appointment idempotently (`Idempotency-Key`).
2. **Outbound Notifications (Valoxis -> n8n -> WhatsApp)**:
   - When an appointment is created, updated, or cancelled, Valoxis dispatches an HTTPS `POST` webhook signed with HMAC-SHA256 (`X-Valoxis-Signature` + `X-Valoxis-Timestamp`) to the clinic's configured webhook URL.
   - n8n verifies the signature, deduplicates by `event_id`, and sends a formatted WhatsApp confirmation or status update back to the patient.

---

## 2. Authentication & Scoped Clinic API Keys

1. Sign in as a clinic **Owner** or **Admin** and open **Settings & Team**.
2. Under **Clinic API Keys (n8n / WhatsApp Integrations)**, click **Create API key**.
3. Copy the `vx_live_...` secret immediately — Valoxis stores only a SHA-256 hash and cannot reveal it again.
4. Configure n8n HTTP Request credentials to send:
   - Header: `X-Clinic-API-Key: vx_live_<your_key>`
   - Principle of least privilege scopes:
     - `availability:read` — read clinic doctors and open slots
     - `patients:read` — look up patient by phone
     - `patients:write` — register walk-in/WhatsApp patient records
     - `appointments:write` — book and cancel appointments
     - `appointments:read` — read clinic appointment status/tokens

Never reuse one clinic's key across tenants — every API key is strictly bound to one `clinic_id`.

---

## 3. Inbound n8n Endpoints Reference

Base URL: `<YOUR_BACKEND_ORIGIN>/api/v1/integrations`

### 3.1 Doctor Availability & Slots

```bash
curl -s \
  -H "X-Clinic-API-Key: vx_live_<YOUR_KEY>" \
  "https://api.yourdomain.com/api/v1/integrations/availability?date=2026-12-15"
```

Optional query params:
- `doctor_id`: integer doctor ID inside the API key's clinic
- `date`: clinic-local date (`YYYY-MM-DD`) to compute open 30/configurable-minute booking intervals excluding time-off and overlapping active appointments.

### 3.2 Phone Number Normalization & Lookup

Valoxis normalizes phone digits consistently across formats (`+91 98765-43210` matches `9876543210` stored in clinic patients):

```bash
curl -s \
  -H "X-Clinic-API-Key: vx_live_<YOUR_KEY>" \
  "https://api.yourdomain.com/api/v1/integrations/patients/by-phone?phone=%2B919876543210"
```

- Returns `200 OK` with `{ id, clinic_id, full_name, phone, is_active }`, or `404` if not yet registered in that clinic.

### 3.3 Minimal Patient Registration

If `by-phone` returns `404`, create the patient record cleanly:

```bash
curl -s -X POST \
  -H "Content-Type: application/json" \
  -H "X-Clinic-API-Key: vx_live_<YOUR_KEY>" \
  -d '{"full_name":"Arjun Sharma","phone":"+91 98765 43210"}' \
  "https://api.yourdomain.com/api/v1/integrations/patients"
```

### 3.4 Idempotent Appointment Booking (`Idempotency-Key`)

Pass a unique **Idempotency-Key** header derived from the WhatsApp event/message ID (e.g., `wa_${message_id}`):

```bash
curl -s -X POST \
  -H "Content-Type: application/json" \
  -H "X-Clinic-API-Key: vx_live_<YOUR_KEY>" \
  -H "Idempotency-Key: wa_wamid_HBgMOTE5ODc2NTQzMjEw" \
  -d '{
    "patient_id": 42,
    "doctor_id": 7,
    "starts_at": "2026-12-15T05:00:00+00:00",
    "ends_at": "2026-12-15T05:30:00+00:00",
    "reason": "WhatsApp booking: consultation",
    "fee_amount": "500.00"
  }' \
  "https://api.yourdomain.com/api/v1/integrations/appointments"
```

- **Replay Guarantee**: Retrying with the exact same `Idempotency-Key` and identical payload returns the stored JSON (`token_number`, `status: "booked"`, `source: "whatsapp"`) **without** double-booking or firing a duplicate outbound webhook.
- **Conflict Guarantee**: Reusing the same `Idempotency-Key` with a altered payload returns `409 Conflict`.

### 3.5 Reading & Cancelling Appointments

```bash
# Get appointment details & token
curl -s \
  -H "X-Clinic-API-Key: vx_live_<YOUR_KEY>" \
  "https://api.yourdomain.com/api/v1/integrations/appointments/125"

# Cancel appointment & dispatch appointment.cancelled webhook
curl -s -X POST \
  -H "X-Clinic-API-Key: vx_live_<YOUR_KEY>" \
  "https://api.yourdomain.com/api/v1/integrations/appointments/125/cancel"
```

---

## 4. Outbound Webhook Contract & HMAC Verification

Valoxis emits HTTPS `POST` webhooks for:
- `appointment.created`
- `appointment.status_updated`
- `appointment.cancelled`
- `webhook.test` (triggered from Settings -> Integrations)

### Headers Sent by Valoxis

- `Content-Type: application/json`
- `X-Valoxis-Timestamp`: Unix epoch seconds string
- `X-Valoxis-Signature`: `sha256=<hex_digest>` computed over `f"{timestamp}.{raw_body}"`
- `X-Valoxis-Event`: Event name
- `X-Valoxis-Event-Id`: Unique event ID (`evt_...`)

### Example JSON Payload

```json
{
  "event": "appointment.created",
  "event_id": "evt_91c2a7e5c3b1497d814f9033bb44a112",
  "occurred_at": "2026-12-15T04:12:00.123456+00:00",
  "clinic_id": 1,
  "clinic_timezone": "Asia/Kolkata",
  "appointment_id": 125,
  "token_number": 4,
  "service_date": "2026-12-15",
  "patient": {
    "name": "Arjun Sharma",
    "phone": "+91 98765 43210"
  },
  "doctor": {
    "name": "Dr. Aditi Rao",
    "specialization": "General Medicine"
  },
  "scheduled_at": "2026-12-15T05:00:00+00:00",
  "status": "booked",
  "source": "whatsapp",
  "fee_amount": "500.00",
  "payment_status": "unpaid",
  "payment_mode": "none"
}
```

For `appointment.status_updated`, an additional `"changes": { "previous_status": "...", "new_status": "..." }` object is included.

### Verifying the HMAC Signature in n8n (Code Node — JavaScript)

```javascript
const crypto = require("crypto");

// Ensure your n8n Webhook node captures raw body bytes/string in `rawBody`
const rawBody = $json.rawBody;
const headers = $input.first().json.headers || {};
const ts = headers["x-valoxis-timestamp"];
const sigHeader = headers["x-valoxis-signature"];
const webhookSecret = $env.VALOXIS_WEBHOOK_SECRET; // stored in n8n env/credentials, never hardcoded

if (!ts || !sigHeader || !webhookSecret) {
  throw new Error("Missing webhook verification headers or secret.");
}

// Replay protection: reject timestamps older than 5 minutes
const nowSec = Math.floor(Date.now() / 1000);
if (Math.abs(nowSec - Number(ts)) > 300) {
  throw new Error("Stale Valoxis webhook timestamp.");
}

const signedPayload = `${ts}.${rawBody}`;
const expected =
  "sha256=" +
  crypto.createHmac("sha256", webhookSecret).update(signedPayload, "utf8").digest("hex");

const a = Buffer.from(expected, "utf8");
const b = Buffer.from(sigHeader, "utf8");
if (a.length !== b.length || !crypto.timingSafeEqual(a, b)) {
  throw new Error("Invalid Valoxis HMAC signature.");
}

return $input.all();
```

---

## 5. Deduplication, Retries & Delivery Semantics

- **n8n Consumer Deduplication**: Always cache `event_id` (e.g., in Redis / n8n static data / database) with a 24-hour TTL so transient network retries never send two WhatsApp messages to a patient.
- **Outbound Delivery Behaviour**: Valoxis enforces strict HTTPS (in production), blocks private/loopback/link-local metadata IPs (SSRF protection), disables HTTP redirects (`follow_redirects=False`), uses a bounded timeout (`WEBHOOK_TIMEOUT_SECONDS=5`), retries transient 5xx/network failures (`WEBHOOK_MAX_ATTEMPTS=2`), and records sanitized `last_status_code` and `last_error` in the clinic record.
- **MVP Queueing Limitation**: Webhooks currently execute inside FastAPI post-commit `BackgroundTasks` rather than a persistent broker (Redis/Celery/SQS). A server crash mid-delivery will not automatically resume in-flight jobs; verify critical notifications or add a durable outbox worker before high-volume scaling.

---

## 6. Recommended n8n WhatsApp Workflows

### Workflow A: Conversational WhatsApp Booking
1. **Webhook Trigger**: Receives WhatsApp Cloud API incoming message (`from`, `text`, `wamid`).
2. **Lookup Patient**: `GET /api/v1/integrations/patients/by-phone?phone={{from}}`.
3. **Branch / Create**: If `404`, ask patient name via WhatsApp prompt, then `POST /api/v1/integrations/patients`.
4. **Fetch Slots**: `GET /api/v1/integrations/availability?date={{selected_date}}` and present interactive list options.
5. **Confirm & Book**: `POST /api/v1/integrations/appointments` with `Idempotency-Key: wa_{{wamid}}`.
6. **Reply**: Confirm `Token #{{token_number}}`, slot time in `clinic_timezone`, and doctor name.

### Workflow B: Outbound Token & Status Notifications
1. **Webhook Trigger**: Receives `POST` from Valoxis (`appointment.created`, `appointment.status_updated`, `appointment.cancelled`).
2. **Verify Signature**: Run HMAC-SHA256 & 300s timestamp check (Section 4).
3. **Deduplicate**: Check `event_id` store.
4. **Route & Send WhatsApp Template**:
   - `appointment.created`: *"Confirmed! Token #{{token_number}} with {{doctor.name}} on {{service_date}}."*
   - `appointment.status_updated` (`checked_in` / `in_consultation`): *"You are checked in for Token #{{token_number}}."*
   - `appointment.cancelled`: *"Your appointment (#{{appointment_id}}) has been cancelled."*

---

## 7. Security & Privacy Checklist

- Set a strong production `INTEGRATION_ENCRYPTION_KEY` in Railway/host secrets so clinic webhook signing secrets are encrypted at rest with Fernet.
- Store Meta WhatsApp tokens, phone number IDs, `vx_live_*` keys, and `whsec_*` secrets **exclusively** inside n8n Credentials / secret managers — never commit them to Git.
- Use approved Meta WhatsApp Business template messages for clinic-initiated notifications and avoid putting sensitive clinical diagnoses inside unencrypted notification text.
