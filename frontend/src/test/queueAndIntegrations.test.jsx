import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import * as appointmentApi from "../api/appointments";
import * as authApi from "../api/auth";
import * as clinicApi from "../api/clinics";
import * as doctorApi from "../api/doctors";
import * as integrationApi from "../api/integrations";
import * as memberApi from "../api/members";
import * as patientApi from "../api/patients";
import { AuthProvider } from "../context/AuthContext";
import { ClinicProvider } from "../context/ClinicContext";
import { ToastProvider } from "../context/ToastContext";
import { AppointmentDetailModal } from "../components/appointments/AppointmentDetailModal";
import { WalkInQuickBookModal } from "../components/queue/WalkInQuickBookModal";
import { LoginPage } from "../pages/LoginPage";
import { AppointmentsPage } from "../pages/AppointmentsPage";
import { ClinicSelectPage } from "../pages/ClinicSelectPage";
import { PatientsPage } from "../pages/PatientsPage";
import { QueuePage } from "../pages/QueuePage";
import { SettingsPage } from "../pages/SettingsPage";

function seedAuthenticatedClinic({ userId = 10, clinicId = 5, role = "owner" }) {
  window.localStorage.setItem("valoxis_clinic_access_token", "synthetic-jwt");
  window.localStorage.setItem(
    "valoxis_clinic_workspaces_v1",
    JSON.stringify({
      [userId]: { activeClinicId: clinicId, clinics: [] },
    })
  );
  vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
    id: userId,
    email: `${role}@valoxis.example`,
    full_name: `Test ${role}`,
    is_active: true,
  });
  vi.spyOn(clinicApi, "listUserClinics").mockResolvedValue([]);
  vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
    id: clinicId,
    name: "Valoxis Care Clinic",
    slug: "valoxis-care",
    timezone: "Asia/Kolkata",
    email: "desk@valoxis.example",
    phone: "+91 98765 00000",
    address: "Indiranagar, Bengaluru",
    is_active: true,
  });
  vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
    {
      id: 201,
      clinic_id: clinicId,
      user_id: userId,
      role,
      is_active: true,
      user: {
        id: userId,
        email: `${role}@valoxis.example`,
        full_name: `Test ${role}`,
        is_active: true,
      },
    },
  ]);
}

function renderClinicRoute(element) {
  return render(
    <MemoryRouter>
      <ToastProvider>
        <AuthProvider>
          <ClinicProvider>
            <Routes>
              <Route path="*" element={element} />
            </Routes>
          </ClinicProvider>
        </AuthProvider>
      </ToastProvider>
    </MemoryRouter>
  );
}

describe("Valoxis Clinic OS OPD Queue, Walk-In, Payment & Integrations UI", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
    Object.assign(navigator, {
      clipboard: { writeText: vi.fn().mockResolvedValue(undefined) },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("renders Valoxis Clinic OS branding on LoginPage", async () => {
    renderClinicRoute(<LoginPage />);
    expect(await screen.findByText("Valoxis Clinic OS")).toBeInTheDocument();
  });

  it("renders QueuePage grouped by doctor, runs check-in / payment / walk-in flows, and polls every 12s", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    vi.spyOn(patientApi, "searchPatients").mockResolvedValue({
      items: [{ id: 101, full_name: "Arjun Sharma", phone: "+919876543210" }],
      total: 1,
      limit: 25,
      offset: 0,
    });
    vi.spyOn(doctorApi, "listDoctors").mockResolvedValue([
      {
        id: 301,
        clinic_membership_id: 999,
        specialty: "General Medicine",
        consultation_duration_minutes: 20,
        user: { full_name: "Dr. Aditi Rao" },
      },
    ]);

    const today = new Date().toISOString().slice(0, 10);
    const futureStart = new Date(Date.now() + 3600 * 1000).toISOString();
    const futureEnd = new Date(Date.now() + 5400 * 1000).toISOString();

    const queueMock = vi
      .spyOn(appointmentApi, "getTodayQueue")
      .mockResolvedValue({
        clinic_id: 5,
        clinic_timezone: "Asia/Kolkata",
        service_date: today,
        summary: {
          total: 2,
          booked: 1,
          checked_in: 1,
          in_consultation: 0,
          completed: 0,
          cancelled: 0,
          no_show: 0,
          unpaid_count: 1,
          paid_count: 1,
          collected_fee_total: "500.00",
        },
        groups: [
          {
            doctor: {
              id: 301,
              full_name: "Dr. Aditi Rao",
              specialty: "General Medicine",
            },
            items: [
              {
                appointment: {
                  id: 701,
                  clinic_id: 5,
                  patient_id: 101,
                  doctor_id: 301,
                  starts_at: futureStart,
                  ends_at: futureEnd,
                  status: "booked",
                  token_number: 1,
                  service_date: today,
                  source: "whatsapp",
                  fee_amount: "500.00",
                  payment_status: "unpaid",
                  payment_mode: "none",
                },
                patient: {
                  id: 101,
                  full_name: "Arjun Sharma",
                  phone: "+919876543210",
                },
                doctor: {
                  id: 301,
                  full_name: "Dr. Aditi Rao",
                  specialty: "General Medicine",
                },
              },
              {
                appointment: {
                  id: 702,
                  clinic_id: 5,
                  patient_id: 102,
                  doctor_id: 301,
                  starts_at: futureStart,
                  ends_at: futureEnd,
                  status: "checked_in",
                  token_number: 2,
                  service_date: today,
                  source: "walk_in",
                  fee_amount: "500.00",
                  payment_status: "paid",
                  payment_mode: "upi",
                },
                patient: {
                  id: 102,
                  full_name: "Kavya Nair",
                  phone: "+919000011111",
                },
                doctor: {
                  id: 301,
                  full_name: "Dr. Aditi Rao",
                  specialty: "General Medicine",
                },
              },
            ],
          },
        ],
        items: [],
      });

    const checkInSpy = vi
      .spyOn(appointmentApi, "checkInAppointment")
      .mockResolvedValue({ id: 701, status: "checked_in" });
    const collectSpy = vi
      .spyOn(appointmentApi, "collectAppointmentPayment")
      .mockResolvedValue({
        id: 701,
        fee_amount: "650.00",
        payment_status: "paid",
        payment_mode: "cash",
      });
    const walkInSpy = vi
      .spyOn(appointmentApi, "walkInAppointment")
      .mockResolvedValue({ id: 703, token_number: 3 });

    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderClinicRoute(<QueuePage />);

    expect(await screen.findByText("Arjun Sharma")).toBeInTheDocument();
    expect(screen.getByText("#1")).toBeInTheDocument();
    expect(screen.getByText("#2")).toBeInTheDocument();
    expect(screen.getByText("WhatsApp")).toBeInTheDocument();
    expect(screen.getByText("Walk-In")).toBeInTheDocument();
    expect(screen.getAllByText("₹500.00").length).toBeGreaterThanOrEqual(2);

    // Check In row action
    fireEvent.click(screen.getByRole("button", { name: /Check In/i }));
    await waitFor(() => expect(checkInSpy).toHaveBeenCalledWith(5, 701));

    // Payment collection modal
    fireEvent.click(screen.getByRole("button", { name: /Collect Fee/i }));
    expect(
      await screen.findByText("Record Consultation Payment")
    ).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText(/Fee amount/i), {
      target: { value: "650" },
    });
    fireEvent.change(screen.getByLabelText(/Payment mode/i), {
      target: { value: "cash" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Confirm payment/i }));
    await waitFor(() =>
      expect(collectSpy).toHaveBeenCalledWith(5, 701, {
        fee_amount: "650.00",
        payment_mode: "cash",
      })
    );

    // Walk-in booking validation + submit
    fireEvent.click(screen.getByRole("button", { name: /Walk-In Patient/i }));
    expect(
      await screen.findByText("Quick Walk-In Registration & Token")
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Issue walk-in token/i }));
    expect(
      await screen.findByText("Patient full name is required.")
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Patient full name/i), {
      target: { value: "Rohan Mehta" },
    });
    fireEvent.change(screen.getByLabelText(/Phone number/i), {
      target: { value: "+91 98111 22233" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Issue walk-in token/i }));
    await waitFor(() => expect(walkInSpy).toHaveBeenCalled());

    const callsBeforePoll = queueMock.mock.calls.length;
    await vi.advanceTimersByTimeAsync(12100);
    expect(queueMock.mock.calls.length).toBeGreaterThan(callsBeforePoll);
  });

  it("enforces RBAC on QueuePage for doctor role (hides walk-in and fee collection)", async () => {
    seedAuthenticatedClinic({ role: "doctor" });
    vi.spyOn(patientApi, "searchPatients").mockResolvedValue({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    vi.spyOn(doctorApi, "listDoctors").mockResolvedValue([
      {
        id: 301,
        clinic_membership_id: 201,
        specialty: "General Medicine",
        user: { full_name: "Test doctor" },
      },
    ]);
    const futureStart = new Date(Date.now() + 3600 * 1000).toISOString();
    const futureEnd = new Date(Date.now() + 5400 * 1000).toISOString();
    vi.spyOn(appointmentApi, "getTodayQueue").mockResolvedValue({
      clinic_id: 5,
      clinic_timezone: "Asia/Kolkata",
      service_date: "2026-12-08",
      summary: {
        total: 1,
        booked: 0,
        checked_in: 1,
        in_consultation: 0,
        completed: 0,
        cancelled: 0,
        no_show: 0,
        unpaid_count: 1,
        paid_count: 0,
        collected_fee_total: "0.00",
      },
      groups: [
        {
          doctor: { id: 301, full_name: "Test doctor", specialty: "General Medicine" },
          items: [
            {
              appointment: {
                id: 801,
                clinic_id: 5,
                patient_id: 1,
                doctor_id: 301,
                starts_at: futureStart,
                ends_at: futureEnd,
                status: "checked_in",
                token_number: 1,
                source: "dashboard",
                fee_amount: "400.00",
                payment_status: "unpaid",
                payment_mode: "none",
              },
              patient: { id: 1, full_name: "Meera Patel", phone: "+919000000001" },
              doctor: { id: 301, full_name: "Test doctor", specialty: "General Medicine" },
            },
          ],
        },
      ],
      items: [],
    });

    vi.useFakeTimers({ shouldAdvanceTime: true });
    renderClinicRoute(<QueuePage />);
    expect(await screen.findByText("Meera Patel")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Start Consult/i })
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Walk-In Patient/i })).toBeNull();
    expect(screen.queryByRole("button", { name: /Collect Fee/i })).toBeNull();
  });

  it("renders IntegrationsSection for owner only, reveals created key once, revokes key, saves and tests webhook", async () => {
    seedAuthenticatedClinic({ role: "owner" });
    vi.spyOn(integrationApi, "getClinicIntegrations").mockResolvedValue({
      api_keys: [
        {
          id: 11,
          clinic_id: 5,
          name: "Existing Bot",
          key_prefix: "vx_live_old12345",
          scopes: ["availability:read"],
          is_active: true,
          last_used_at: null,
        },
      ],
      webhook: {
        webhook_url: "https://n8n.example.org/webhook/valoxis",
        webhook_enabled: true,
        has_secret: true,
        last_status_code: 200,
        last_error: null,
        last_attempted_at: "2026-12-08T10:00:00+00:00",
        last_succeeded_at: "2026-12-08T10:00:00+00:00",
      },
    });
    const createKeySpy = vi
      .spyOn(integrationApi, "createApiKey")
      .mockResolvedValue({
        api_key: "vx_live_synthetic_once_secret_abc123",
        key: {
          id: 12,
          clinic_id: 5,
          name: "New n8n Key",
          key_prefix: "vx_live_synthetic",
          scopes: ["appointments:write"],
          is_active: true,
          last_used_at: null,
        },
      });
    const revokeSpy = vi
      .spyOn(integrationApi, "revokeApiKey")
      .mockResolvedValue({ id: 11, is_active: false });
    const updateWebhookSpy = vi
      .spyOn(integrationApi, "updateClinicWebhook")
      .mockResolvedValue({
        webhook_url: "https://n8n.example.org/webhook/valoxis-v2",
        webhook_enabled: true,
        has_secret: true,
        generated_secret: "whsec_synthetic_one_time_secret",
      });
    const testWebhookSpy = vi
      .spyOn(integrationApi, "testClinicWebhook")
      .mockResolvedValue({
        event_id: "evt_test_1",
        event: "webhook.test",
        ok: true,
        status_code: 200,
        error: null,
      });

    renderClinicRoute(<SettingsPage />);

    expect(
      await screen.findByText("Clinic API Keys (n8n / WhatsApp Integrations)")
    ).toBeInTheDocument();
    expect(screen.getByText("Existing Bot")).toBeInTheDocument();

    // Create new API key & reveal secret once
    fireEvent.click(screen.getByRole("button", { name: /Create API key/i }));
    fireEvent.change(screen.getByLabelText(/Key label/i), {
      target: { value: "New n8n Key" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Generate key/i }));
    await waitFor(() => expect(createKeySpy).toHaveBeenCalled());
    expect(
      await screen.findByText("vx_live_synthetic_once_secret_abc123")
    ).toBeInTheDocument();

    // Copy secret button
    fireEvent.click(screen.getByRole("button", { name: /^Copy$/i }));
    expect(navigator.clipboard.writeText).toHaveBeenCalledWith(
      "vx_live_synthetic_once_secret_abc123"
    );

    // Revoke newest key (index 0 -> id 12)
    fireEvent.click(screen.getAllByRole("button", { name: /Revoke/i })[0]);
    fireEvent.click(screen.getByRole("button", { name: /^Revoke key$/i }));
    await waitFor(() => expect(revokeSpy).toHaveBeenCalledWith(5, 12));

    // Save webhook + rotate secret + test delivery
    fireEvent.change(screen.getByLabelText(/Webhook destination URL/i), {
      target: { value: "https://n8n.example.org/webhook/valoxis-v2" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save webhook settings/i }));
    await waitFor(() => expect(updateWebhookSpy).toHaveBeenCalled());
    expect(
      await screen.findByText("whsec_synthetic_one_time_secret")
    ).toBeInTheDocument();

    fireEvent.click(
      screen.getByRole("button", { name: /Test webhook delivery/i })
    );
    await waitFor(() => expect(testWebhookSpy).toHaveBeenCalledWith(5));
    expect(await screen.findByText(/Delivered \(HTTP 200\)/i)).toBeInTheDocument();
  });

  it("hides IntegrationsSection from non-admin roles on SettingsPage", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    const spy = vi.spyOn(integrationApi, "getClinicIntegrations");

    renderClinicRoute(<SettingsPage />);
    expect(await screen.findByText("Clinic profile")).toBeInTheDocument();
    expect(
      screen.queryByText("Clinic API Keys (n8n / WhatsApp Integrations)")
    ).toBeNull();
    expect(spy).not.toHaveBeenCalled();
  });

  it("supports paginated PatientsPage searchPatients and 409 shared-phone confirmation", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    const searchSpy = vi
      .spyOn(patientApi, "searchPatients")
      .mockResolvedValueOnce({
        items: Array.from({ length: 25 }, (_, i) => ({
          id: i + 1,
          full_name: `Patient ${i + 1}`,
          email: null,
          phone: "+919876543210",
          date_of_birth: null,
          is_active: true,
        })),
        total: 26,
        limit: 25,
        offset: 0,
      })
      .mockResolvedValueOnce({
        items: [
          {
            id: 26,
            full_name: "Patient 26",
            email: null,
            phone: "+919876543211",
            date_of_birth: null,
            is_active: true,
          },
        ],
        total: 26,
        limit: 25,
        offset: 25,
      })
      .mockResolvedValue({
        items: [],
        total: 27,
        limit: 25,
        offset: 25,
      });

    const createSpy = vi
      .spyOn(patientApi, "createPatient")
      .mockRejectedValueOnce({
        status: 409,
        code: "SHARED_PHONE_CONFIRMATION_REQUIRED",
        candidates: [{ id: 1, full_name: "Patient 1", birth_year: 1990 }],
        message: "Phone already belongs to an existing active patient.",
      })
      .mockResolvedValueOnce({
        id: 27,
        full_name: "Asha Family",
        phone: "+919876543210",
        is_active: true,
      });

    renderClinicRoute(<PatientsPage />);
    expect(await screen.findByText("Patient 1")).toBeInTheDocument();
    expect(screen.getByText(/Page 1 of 2/i)).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Next$/i }));
    expect(await screen.findByText("Patient 26")).toBeInTheDocument();
    expect(searchSpy).toHaveBeenLastCalledWith(
      5,
      expect.objectContaining({ limit: 25, offset: 25 })
    );

    fireEvent.click(screen.getByRole("button", { name: /Add patient/i }));
    fireEvent.change(screen.getByLabelText(/Full name/i), {
      target: { value: "Asha Family" },
    });
    fireEvent.change(screen.getByLabelText(/Phone number/i), {
      target: { value: "+91 98765 43210" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Create patient/i }));

    expect(
      await screen.findByText(/Existing patient\(s\) already use this phone number/i)
    ).toBeInTheDocument();
    fireEvent.click(
      screen.getByLabelText(/Confirm sharing this phone with existing family member/i)
    );
    fireEvent.click(screen.getByRole("button", { name: /Create patient/i }));

    await waitFor(() => expect(createSpy).toHaveBeenCalledTimes(2));
    expect(createSpy).toHaveBeenLastCalledWith(
      5,
      expect.objectContaining({
        full_name: "Asha Family",
        allow_shared_phone_create: true,
      })
    );
  });

  it("handles 409 family candidates on WalkInQuickBookModal (select existing and create family member)", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    vi.spyOn(patientApi, "searchPatients").mockResolvedValue({
      items: [],
      total: 0,
      limit: 25,
      offset: 0,
    });
    vi.spyOn(doctorApi, "listDoctors").mockResolvedValue([
      {
        id: 301,
        clinic_membership_id: 999,
        specialty: "General Medicine",
        consultation_duration_minutes: 20,
        user: { full_name: "Dr. Aditi Rao" },
      },
    ]);
    vi.spyOn(appointmentApi, "getTodayQueue").mockResolvedValue({
      clinic_id: 5,
      clinic_timezone: "Asia/Kolkata",
      service_date: "2026-12-08",
      summary: {
        total: 0,
        booked: 0,
        checked_in: 0,
        in_consultation: 0,
        completed: 0,
        cancelled: 0,
        no_show: 0,
        unpaid_count: 0,
        paid_count: 0,
        collected_fee_total: "0.00",
      },
      groups: [],
      items: [],
    });

    const walkInSpy = vi
      .spyOn(appointmentApi, "walkInAppointment")
      .mockRejectedValueOnce({
        status: 409,
        code: "SHARED_PHONE_CONFIRMATION_REQUIRED",
        candidates: [{ id: 101, full_name: "Arjun Sharma", birth_year: 1988 }],
        message: "Phone already belongs to Arjun Sharma.",
      })
      .mockResolvedValueOnce({ id: 999, token_number: 2 });

    renderClinicRoute(<QueuePage />);
    await screen.findByText(/No patients in today's OPD queue/i);

    fireEvent.click(screen.getByRole("button", { name: /Book walk-in patient/i }));
    fireEvent.change(screen.getByLabelText(/Patient full name/i), {
      target: { value: "Riya Sharma" },
    });
    fireEvent.change(screen.getByLabelText(/Phone number/i), {
      target: { value: "+91 98765 43210" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Issue walk-in token/i }));

    expect(
      await screen.findByRole("button", { name: /Book for Arjun Sharma/i })
    ).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Create family member/i }));

    await waitFor(() => expect(walkInSpy).toHaveBeenCalledTimes(2));
    expect(walkInSpy).toHaveBeenLastCalledWith(
      5,
      expect.objectContaining({
        patient_full_name: "Riya Sharma",
        allow_shared_phone_create: true,
      })
    );
  });

  it("omits unchanged phone when editing a patient and shows doctor RBAC guidance on shared phone 409", async () => {
    seedAuthenticatedClinic({ role: "doctor" });
    vi.spyOn(patientApi, "searchPatients").mockResolvedValue({
      items: [
        {
          id: 1,
          full_name: "Shared Patient",
          email: "shared@example.com",
          phone: "+91 98765 43210",
          date_of_birth: null,
          is_active: true,
        },
      ],
      total: 1,
      limit: 25,
      offset: 0,
    });
    const updateSpy = vi
      .spyOn(patientApi, "updatePatient")
      .mockResolvedValueOnce({
        id: 1,
        full_name: "Shared Patient Updated",
        phone: "+91 98765 43210",
      })
      .mockRejectedValueOnce({
        status: 409,
        code: "SHARED_PHONE_CONFIRMATION_REQUIRED",
        candidates: [{ id: 2, full_name: "Other Family" }],
        message: "Phone already belongs to another patient.",
      });

    renderClinicRoute(<PatientsPage />);
    expect(await screen.findByText("Shared Patient")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /^Edit$/i }));
    fireEvent.change(screen.getByLabelText(/Full name/i), {
      target: { value: "Shared Patient Updated" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    await waitFor(() => expect(updateSpy).toHaveBeenCalledTimes(1));
    const firstPayload = updateSpy.mock.calls[0][2];
    expect(firstPayload).not.toHaveProperty("phone");
    expect(firstPayload).not.toHaveProperty("allow_shared_phone_create");

    // Changing phone as doctor triggers 409 and shows role guidance instead of checkbox
    fireEvent.click(screen.getByRole("button", { name: /^Edit$/i }));
    fireEvent.change(screen.getByLabelText(/Phone number/i), {
      target: { value: "+91 99999 88888" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    expect(
      await screen.findByText(
        /Only clinic owners, admins, or receptionists can assign a shared family phone/i
      )
    ).toBeInTheDocument();
    expect(
      screen.queryByLabelText(/Confirm sharing this phone with existing family member/i)
    ).toBeNull();
  });

  it("exposes default_country_code selector on ClinicSelectPage and SettingsPage", async () => {
    seedAuthenticatedClinic({ role: "owner" });
    vi.spyOn(integrationApi, "getClinicIntegrations").mockResolvedValue({
      api_keys: [],
      webhook: { webhook_enabled: false, webhook_url: null, webhook_secret_configured: false },
    });
    const updateClinicSpy = vi
      .spyOn(clinicApi, "updateClinic")
      .mockResolvedValue({ id: 5, default_country_code: "IN" });

    const { unmount } = renderClinicRoute(<ClinicSelectPage />);
    expect(
      await screen.findByLabelText(/Default phone country code/i)
    ).toBeInTheDocument();
    unmount();

    renderClinicRoute(<SettingsPage />);
    expect(await screen.findByText("Clinic profile")).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Default phone country code/i), {
      target: { value: "IN" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save clinic details/i }));

    await waitFor(() => expect(updateClinicSpy).toHaveBeenCalled());
    expect(updateClinicSpy).toHaveBeenCalledWith(
      5,
      expect.objectContaining({ default_country_code: "IN" })
    );
  });

  it("supports searchable patient selection in AppointmentFormModal beyond 100 patients and renders patient_name fallback", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    vi.spyOn(doctorApi, "listDoctors").mockResolvedValue([
      {
        id: 301,
        clinic_membership_id: 999,
        specialty: "General Medicine",
        consultation_duration_minutes: 30,
        user: { full_name: "Dr. Aditi Rao" },
      },
    ]);
    const futureStart = new Date(Date.now() + 3600 * 1000).toISOString();
    const futureEnd = new Date(Date.now() + 5400 * 1000).toISOString();
    vi.spyOn(appointmentApi, "listAppointments").mockResolvedValue({
      items: [
        {
          id: 99,
          clinic_id: 5,
          patient_id: 250,
          patient_name: "Patient Beyond 100",
          doctor_id: 301,
          doctor_name: "Dr. Aditi Rao",
          starts_at: futureStart,
          ends_at: futureEnd,
          status: "booked",
          source: "dashboard",
          fee_amount: "300.00",
          payment_status: "unpaid",
          payment_mode: "none",
        },
      ],
      total: 1,
      limit: 20,
      offset: 0,
    });
    const searchSpy = vi
      .spyOn(patientApi, "searchPatients")
      .mockImplementation(async (_cid, params = {}) => {
        if (params.q === "Deepak") {
          return {
            items: [{ id: 251, full_name: "Deepak Kumar", phone: "+91 98111 00251" }],
            total: 1,
            limit: 25,
            offset: 0,
          };
        }
        return {
          items: [{ id: 1, full_name: "Initial Patient", phone: "+91 98111 00001" }],
          total: 251,
          limit: 25,
          offset: 0,
        };
      });

    renderClinicRoute(<AppointmentsPage />);
    expect(await screen.findByText("Patient Beyond 100")).toBeInTheDocument();

    // Open appointment detail modal for patient #250 not in initial directory -> renders patient_name
    fireEvent.click(screen.getByRole("button", { name: /^Manage$/i }));
    expect(screen.getAllByText("Patient Beyond 100").length).toBeGreaterThanOrEqual(2);
    fireEvent.click(screen.getByRole("button", { name: /^Close$/i }));

    // Open Book appointment modal and search dynamically for patient #251
    fireEvent.click(screen.getByRole("button", { name: /Book appointment/i }));
    fireEvent.change(screen.getByLabelText(/^Search patient$/i), {
      target: { value: "Deepak" },
    });
    expect(await screen.findByText(/Deepak Kumar/i)).toBeInTheDocument();
    expect(searchSpy).toHaveBeenCalledWith(
      5,
      expect.objectContaining({ q: "Deepak", limit: 25 })
    );
  });

  it("collects payment on unpaid completed appointments from AppointmentDetailModal, rejects blank fee, and hides cancel during in_consultation", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    const collectSpy = vi
      .spyOn(appointmentApi, "collectAppointmentPayment")
      .mockResolvedValue({
        id: 88,
        fee_amount: "450.00",
        payment_status: "paid",
        payment_mode: "upi",
      });
    const onUpdated = vi.fn();

    const completedUnpaid = {
      id: 88,
      clinic_id: 5,
      patient_id: 250,
      patient_name: "Riya Verma",
      doctor_id: 301,
      doctor_name: "Dr. Aditi Rao",
      starts_at: "2027-02-01T05:00:00Z",
      ends_at: "2027-02-01T05:30:00Z",
      status: "completed",
      source: "dashboard",
      fee_amount: "450.00",
      payment_status: "unpaid",
      payment_mode: "none",
      created_at: "2027-02-01T04:00:00Z",
      updated_at: "2027-02-01T04:00:00Z",
    };

    const { rerender } = renderClinicRoute(
      <AppointmentDetailModal
        open
        appointment={completedUnpaid}
        onClose={vi.fn()}
        onUpdated={onUpdated}
        onOpenReschedule={vi.fn()}
        patientMap={new Map()}
        doctorMap={new Map()}
      />
    );

    const collectBtn = await screen.findByRole("button", { name: /Collect fee/i });
    fireEvent.click(collectBtn);
    expect(await screen.findByText("Record Consultation Payment")).toBeInTheDocument();

    // Clearing fee amount must not silently submit 0.00
    const feeInput = screen.getByLabelText(/Fee amount/i);
    fireEvent.change(feeInput, { target: { value: "" } });
    fireEvent.click(screen.getByRole("button", { name: /Confirm payment/i }));
    expect(
      await screen.findByText(/Enter a valid fee amount between 0\.00/i)
    ).toBeInTheDocument();
    expect(collectSpy).not.toHaveBeenCalled();

    fireEvent.change(feeInput, { target: { value: "450.00" } });
    fireEvent.click(screen.getByRole("button", { name: /Confirm payment/i }));
    await waitFor(() =>
      expect(collectSpy).toHaveBeenCalledWith(5, 88, {
        fee_amount: "450.00",
        payment_mode: "upi",
      })
    );
    expect(onUpdated).toHaveBeenCalled();

    // During in_consultation, Cancel appointment must stay hidden to match backend 409 rules
    rerender(
      <MemoryRouter>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <Routes>
                <Route
                  path="*"
                  element={
                    <AppointmentDetailModal
                      open
                      appointment={{ ...completedUnpaid, status: "in_consultation" }}
                      onClose={vi.fn()}
                      onUpdated={onUpdated}
                      onOpenReschedule={vi.fn()}
                      patientMap={new Map()}
                      doctorMap={new Map()}
                    />
                  }
                />
              </Routes>
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );
    expect(await screen.findByRole("button", { name: /Mark completed/i })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Cancel appointment/i })).toBeNull();
  });

  it("rolls WalkInQuickBookModal default date across clinic midnight cleanly", async () => {
    seedAuthenticatedClinic({ role: "receptionist" });
    vi.useFakeTimers({ shouldAdvanceTime: true });
    // 18:28 UTC == 23:58 IST (Asia/Kolkata), so +5m rolls to 00:03 of next day (Dec 10)
    vi.setSystemTime(new Date("2026-12-09T18:28:00Z"));

    renderClinicRoute(
      <WalkInQuickBookModal
        open
        onClose={vi.fn()}
        onBooked={vi.fn()}
        doctors={[
          {
            id: 301,
            clinic_membership_id: 999,
            consultation_duration_minutes: 30,
            user: { full_name: "Dr. Aditi Rao" },
          },
        ]}
      />
    );

    const dateInput = await screen.findByLabelText(/Date \(Asia\/Kolkata\)/i);
    await waitFor(() => expect(dateInput).toHaveValue("2026-12-10"));
    expect(screen.getByLabelText(/Start time/i)).toHaveValue("00:03");
  });
});
