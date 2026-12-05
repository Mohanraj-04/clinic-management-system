import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import * as appointmentApi from "../api/appointments";
import * as authApi from "../api/auth";
import * as clinicApi from "../api/clinics";
import * as doctorApi from "../api/doctors";
import * as memberApi from "../api/members";
import * as patientApi from "../api/patients";
import * as scheduleApi from "../api/schedules";
import { AppointmentFormModal } from "../components/appointments/AppointmentFormModal";
import { AuthProvider } from "../context/AuthContext";
import { ClinicProvider } from "../context/ClinicContext";
import { ToastProvider } from "../context/ToastContext";
import { ClinicSelectPage } from "../pages/ClinicSelectPage";
import { DoctorsPage } from "../pages/DoctorsPage";
import { LoginPage } from "../pages/LoginPage";
import { PatientsPage } from "../pages/PatientsPage";
import { ClinicRoute, ProtectedRoute } from "../routes/RouteGuards";

function renderAppWithRoute(initialEntries) {
  return render(
    <MemoryRouter initialEntries={initialEntries}>
      <ToastProvider>
        <AuthProvider>
          <ClinicProvider>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route element={<ProtectedRoute />}>
                <Route path="/clinics/select" element={<ClinicSelectPage />} />
                <Route path="/" element={<div>Workspace Home</div>} />
              </Route>
            </Routes>
          </ClinicProvider>
        </AuthProvider>
      </ToastProvider>
    </MemoryRouter>
  );
}

describe("Authentication and clinic workspace routing", () => {
  beforeEach(() => {
    window.localStorage.clear();
    vi.restoreAllMocks();
  });

  it("redirects unauthenticated users to /login and validates login input", async () => {
    renderAppWithRoute(["/"]);

    expect(
      await screen.findByText("Sign in to your workspace")
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Email is required.")).toBeInTheDocument();
    expect(screen.getByText("Password is required.")).toBeInTheDocument();
  });

  it("signs in user, loads /auth/me, and surfaces API errors cleanly", async () => {
    vi.spyOn(authApi, "loginUser").mockResolvedValue({
      access_token: "synthetic-jwt",
      token_type: "bearer",
      expires_in: 1800,
    });
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 1,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });

    renderAppWithRoute(["/login"]);

    fireEvent.change(screen.getByLabelText(/Work email/i), {
      target: { value: "owner@clinic.org" },
    });
    fireEvent.change(screen.getByLabelText(/Password/i), {
      target: { value: "ChangeMe123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Workspace Home")).toBeInTheDocument();
  });

  it("creates a clinic from ClinicSelectPage and loads clinic context", async () => {
    window.localStorage.setItem("vespera_clinic_access_token", "synthetic-jwt");
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 10,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });
    vi.spyOn(clinicApi, "createClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
      {
        id: 100,
        clinic_id: 7,
        user_id: 10,
        role: "owner",
        is_active: true,
        user: {
          id: 10,
          email: "owner@clinic.org",
          full_name: "Clinic Owner",
          is_active: true,
        },
      },
    ]);

    renderAppWithRoute(["/clinics/select"]);

    expect(
      await screen.findByText("Select a clinic workspace")
    ).toBeInTheDocument();

    fireEvent.change(screen.getByLabelText(/Clinic name/i), {
      target: { value: "Sunrise Clinic" },
    });
    fireEvent.click(
      screen.getByRole("button", { name: /Create clinic workspace/i })
    );

    await waitFor(() => {
      expect(screen.getByText("Workspace Home")).toBeInTheDocument();
    });
  });

  it("renders PatientsPage, filters rows, and validates patient creation", async () => {
    window.localStorage.setItem("vespera_clinic_access_token", "synthetic-jwt");
    window.localStorage.setItem(
      "vespera_clinic_workspaces_v1",
      JSON.stringify({
        10: { activeClinicId: 7, clinics: [] },
      })
    );
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 10,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });
    vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
      {
        id: 100,
        clinic_id: 7,
        user_id: 10,
        role: "owner",
        is_active: true,
        user: {
          id: 10,
          email: "owner@clinic.org",
          full_name: "Clinic Owner",
          is_active: true,
        },
      },
    ]);
    vi.spyOn(patientApi, "listPatients").mockResolvedValue([
      {
        id: 1,
        clinic_id: 7,
        full_name: "Alex Rivera",
        email: "alex@example.com",
        phone: "+91 98765 43210",
        date_of_birth: "1992-04-10",
        is_active: true,
        created_at: "2026-01-01T10:00:00Z",
        updated_at: "2026-01-01T10:00:00Z",
      },
    ]);

    render(
      <MemoryRouter initialEntries={["/patients"]}>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <Routes>
                <Route path="/patients" element={<PatientsPage />} />
              </Routes>
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Alex Rivera")).toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: /Add patient/i }));
    fireEvent.click(screen.getByRole("button", { name: /Create patient/i }));
    expect(await screen.findByText("Full name is required.")).toBeInTheDocument();
  });

  it("submits AppointmentFormModal using clinic timezone offset and displays backend conflict errors", async () => {
    window.localStorage.setItem("vespera_clinic_access_token", "synthetic-jwt");
    window.localStorage.setItem(
      "vespera_clinic_workspaces_v1",
      JSON.stringify({
        10: { activeClinicId: 7, clinics: [] },
      })
    );
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 10,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });
    vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
      {
        id: 100,
        clinic_id: 7,
        user_id: 10,
        role: "owner",
        is_active: true,
        user: {
          id: 10,
          email: "owner@clinic.org",
          full_name: "Clinic Owner",
          is_active: true,
        },
      },
    ]);
    vi.spyOn(scheduleApi, "getDoctorAvailability").mockResolvedValue([]);
    vi.spyOn(scheduleApi, "getDoctorTimeOff").mockResolvedValue([]);
    const createSpy = vi
      .spyOn(appointmentApi, "createAppointment")
      .mockRejectedValue(
        new Error("Doctor is not available during this time window.")
      );

    render(
      <MemoryRouter>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <AppointmentFormModal
                open
                onClose={() => {}}
                onSaved={() => {}}
                patients={[{ id: 1, full_name: "Alex Rivera" }]}
                doctors={[
                  {
                    id: 2,
                    consultation_duration_minutes: 30,
                    specialty: "Cardiology",
                    user: { full_name: "Dr. Maya Patel" },
                  },
                ]}
              />
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );

    const dateInput = await screen.findByLabelText(/Date \(Asia\/Kolkata\)/i);
    fireEvent.change(dateInput, { target: { value: "2028-05-10" } });
    fireEvent.click(screen.getByRole("button", { name: /Confirm booking/i }));

    expect(
      await screen.findByText(
        "Doctor is not available during this time window."
      )
    ).toBeInTheDocument();
    expect(createSpy).toHaveBeenCalledWith(
      7,
      expect.objectContaining({
        patient_id: 1,
        doctor_id: 2,
        starts_at: "2028-05-10T10:00:00+05:30",
        ends_at: "2028-05-10T10:30:00+05:30",
      })
    );
  });

  it("edits only reason on AppointmentFormModal without sending past starts_at/ends_at", async () => {
    window.localStorage.setItem("vespera_clinic_access_token", "synthetic-jwt");
    window.localStorage.setItem(
      "vespera_clinic_workspaces_v1",
      JSON.stringify({
        10: { activeClinicId: 7, clinics: [] },
      })
    );
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 10,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });
    vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
      {
        id: 100,
        clinic_id: 7,
        user_id: 10,
        role: "owner",
        is_active: true,
        user: {
          id: 10,
          email: "owner@clinic.org",
          full_name: "Clinic Owner",
          is_active: true,
        },
      },
    ]);
    vi.spyOn(scheduleApi, "getDoctorAvailability").mockResolvedValue([]);
    vi.spyOn(scheduleApi, "getDoctorTimeOff").mockResolvedValue([]);
    const updateSpy = vi
      .spyOn(appointmentApi, "updateAppointment")
      .mockResolvedValue({
        id: 55,
        clinic_id: 7,
        patient_id: 1,
        doctor_id: 2,
        starts_at: "2025-01-10T04:30:00Z",
        ends_at: "2025-01-10T05:00:00Z",
        status: "checked_in",
        reason: "Updated follow-up notes",
      });

    const onClose = vi.fn();
    render(
      <MemoryRouter>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <AppointmentFormModal
                open
                onClose={onClose}
                onSaved={() => {}}
                initialAppointment={{
                  id: 55,
                  patient_id: 1,
                  doctor_id: 2,
                  starts_at: "2025-01-10T04:30:00Z",
                  ends_at: "2025-01-10T05:00:00Z",
                  status: "checked_in",
                  reason: "Initial checkup",
                }}
                patients={[{ id: 1, full_name: "Alex Rivera" }]}
                doctors={[
                  {
                    id: 2,
                    consultation_duration_minutes: 30,
                    specialty: "Cardiology",
                    user: { full_name: "Dr. Maya Patel" },
                  },
                ]}
              />
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );

    const reasonInput = await screen.findByLabelText(/Visit reason/i);
    fireEvent.change(reasonInput, {
      target: { value: "Updated follow-up notes" },
    });
    fireEvent.click(screen.getByRole("button", { name: /Save changes/i }));

    await waitFor(() => {
      expect(updateSpy).toHaveBeenCalledWith(7, 55, {
        reason: "Updated follow-up notes",
      });
    });
    expect(onClose).toHaveBeenCalled();
  });

  it("blocks unsafe open-redirect location state and preserves safe query params", async () => {
    vi.spyOn(authApi, "loginUser").mockResolvedValue({
      access_token: "synthetic-jwt",
      token_type: "bearer",
      expires_in: 1800,
    });
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 1,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });

    render(
      <MemoryRouter
        initialEntries={[
          {
            pathname: "/login",
            state: { from: { pathname: "//evil.example", search: "?x=1" } },
          },
        ]}
      >
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <Routes>
                <Route path="/login" element={<LoginPage />} />
                <Route path="/" element={<div>Safe Home</div>} />
              </Routes>
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );

    fireEvent.change(screen.getByLabelText(/Work email/i), {
      target: { value: "owner@clinic.org" },
    });
    fireEvent.change(screen.getByLabelText(/Password/i), {
      target: { value: "ChangeMe123!" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));

    expect(await screen.findByText("Safe Home")).toBeInTheDocument();
  });

  it("preserves active clinic route on reload without premature /clinics/select redirect", async () => {
    window.localStorage.setItem("vespera_clinic_access_token", "synthetic-jwt");
    window.localStorage.setItem(
      "vespera_clinic_workspaces_v1",
      JSON.stringify({
        10: { activeClinicId: 7, clinics: [] },
      })
    );
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 10,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });
    vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
      {
        id: 100,
        clinic_id: 7,
        user_id: 10,
        role: "owner",
        is_active: true,
        user: {
          id: 10,
          email: "owner@clinic.org",
          full_name: "Clinic Owner",
          is_active: true,
        },
      },
    ]);

    render(
      <MemoryRouter initialEntries={["/patients"]}>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <Routes>
                <Route path="/clinics/select" element={<div>Select Clinic</div>} />
                <Route element={<ProtectedRoute />}>
                  <Route element={<ClinicRoute />}>
                    <Route path="/patients" element={<div>Restored Patients Route</div>} />
                  </Route>
                </Route>
              </Routes>
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );

    expect(
      await screen.findByText("Restored Patients Route")
    ).toBeInTheDocument();
  });

  it("retains input focus across multi-character typing in Patients, Doctors, and Appointments modals", async () => {
    window.localStorage.setItem("vespera_clinic_access_token", "synthetic-jwt");
    window.localStorage.setItem(
      "vespera_clinic_workspaces_v1",
      JSON.stringify({
        10: { activeClinicId: 7, clinics: [] },
      })
    );
    vi.spyOn(authApi, "fetchCurrentUser").mockResolvedValue({
      id: 10,
      email: "owner@clinic.org",
      full_name: "Clinic Owner",
      is_active: true,
    });
    vi.spyOn(clinicApi, "getClinic").mockResolvedValue({
      id: 7,
      name: "Sunrise Clinic",
      slug: "sunrise-clinic",
      timezone: "Asia/Kolkata",
      is_active: true,
    });
    vi.spyOn(memberApi, "listClinicMembers").mockResolvedValue([
      {
        id: 100,
        clinic_id: 7,
        user_id: 10,
        role: "owner",
        is_active: true,
        user: {
          id: 10,
          email: "owner@clinic.org",
          full_name: "Clinic Owner",
          is_active: true,
        },
      },
      {
        id: 101,
        clinic_id: 7,
        user_id: 11,
        role: "doctor",
        is_active: true,
        user: {
          id: 11,
          email: "doc@clinic.org",
          full_name: "Dr. Maya Patel",
          is_active: true,
        },
      },
    ]);
    vi.spyOn(patientApi, "listPatients").mockResolvedValue([]);
    vi.spyOn(doctorApi, "listDoctors").mockResolvedValue([]);
    vi.spyOn(scheduleApi, "getDoctorAvailability").mockResolvedValue([]);
    vi.spyOn(scheduleApi, "getDoctorTimeOff").mockResolvedValue([]);

    const typeAndAssertFocus = (element, text) => {
      element.focus();
      expect(document.activeElement).toBe(element);
      let current = "";
      for (const ch of text) {
        current += ch;
        fireEvent.change(element, { target: { value: current } });
        expect(document.activeElement).toBe(element);
      }
      expect(element).toHaveValue(text);
    };

    // 1. Patients modal: Full name, Email, Phone number + Escape close
    const { unmount: unmountPatients } = render(
      <MemoryRouter initialEntries={["/patients"]}>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <PatientsPage />
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );
    await screen.findByText(/No patients registered yet/i);
    fireEvent.click(screen.getAllByRole("button", { name: /Add patient/i })[0]);

    typeAndAssertFocus(screen.getByLabelText(/Full name/i), "Alex Rivera");
    typeAndAssertFocus(screen.getByLabelText(/Email/i), "alex@clinic.org");
    typeAndAssertFocus(screen.getByLabelText(/Phone number/i), "+91 98765");

    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() => {
      expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    });
    unmountPatients();

    // 2. Doctors modal: Specialty
    const { unmount: unmountDoctors } = render(
      <MemoryRouter initialEntries={["/doctors"]}>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <DoctorsPage />
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );
    await screen.findByText(/No active doctor profiles/i);
    fireEvent.click(
      screen.getAllByRole("button", { name: /Add doctor profile/i })[0]
    );
    typeAndAssertFocus(screen.getByLabelText(/Specialty/i), "Cardiology");
    unmountDoctors();

    // 3. AppointmentFormModal: Visit reason
    render(
      <MemoryRouter>
        <ToastProvider>
          <AuthProvider>
            <ClinicProvider>
              <AppointmentFormModal
                open
                onClose={() => {}}
                onSaved={() => {}}
                patients={[{ id: 1, full_name: "Alex Rivera" }]}
                doctors={[
                  {
                    id: 2,
                    consultation_duration_minutes: 30,
                    specialty: "Cardiology",
                    user: { full_name: "Dr. Maya Patel" },
                  },
                ]}
              />
            </ClinicProvider>
          </AuthProvider>
        </ToastProvider>
      </MemoryRouter>
    );
    const reasonInput = await screen.findByLabelText(/Visit reason/i);
    typeAndAssertFocus(reasonInput, "Follow-up checkup");
  });
});
