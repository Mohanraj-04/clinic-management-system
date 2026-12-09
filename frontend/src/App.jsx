import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "./context/AuthContext";
import { ClinicProvider } from "./context/ClinicContext";
import { ToastProvider } from "./context/ToastContext";
import { AppShell } from "./layouts/AppShell";
import { AppointmentsPage } from "./pages/AppointmentsPage";
import { ClinicSelectPage } from "./pages/ClinicSelectPage";
import { DashboardPage } from "./pages/DashboardPage";
import { DoctorDetailPage } from "./pages/DoctorDetailPage";
import { DoctorsPage } from "./pages/DoctorsPage";
import { LoginPage } from "./pages/LoginPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PatientsPage } from "./pages/PatientsPage";
import { QueuePage } from "./pages/QueuePage";
import { RegisterPage } from "./pages/RegisterPage";
import { SettingsPage } from "./pages/SettingsPage";
import { ClinicRoute, ProtectedRoute } from "./routes/RouteGuards";

export default function App() {
  return (
    <BrowserRouter>
      <ToastProvider>
        <AuthProvider>
          <ClinicProvider>
            <Routes>
              <Route path="/login" element={<LoginPage />} />
              <Route path="/register" element={<RegisterPage />} />

              <Route element={<ProtectedRoute />}>
                <Route path="/clinics/select" element={<ClinicSelectPage />} />

                <Route element={<ClinicRoute />}>
                  <Route element={<AppShell />}>
                    <Route path="/" element={<DashboardPage />} />
                    <Route path="/queue" element={<QueuePage />} />
                    <Route path="/appointments" element={<AppointmentsPage />} />
                    <Route path="/patients" element={<PatientsPage />} />
                    <Route path="/doctors" element={<DoctorsPage />} />
                    <Route
                      path="/doctors/:doctorId"
                      element={<DoctorDetailPage />}
                    />
                    <Route path="/settings" element={<SettingsPage />} />
                  </Route>
                </Route>
              </Route>

              <Route path="*" element={<NotFoundPage />} />
            </Routes>
          </ClinicProvider>
        </AuthProvider>
      </ToastProvider>
    </BrowserRouter>
  );
}
