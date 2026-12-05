import { Navigate, Outlet, useLocation } from "react-router-dom";
import { LoadingState } from "../components/ui/Feedback";
import { useAuth } from "../context/AuthContext";
import { useClinic } from "../context/ClinicContext";

export function ProtectedRoute() {
  const { isAuthenticated, isInitializing } = useAuth();
  const location = useLocation();

  if (isInitializing) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F7F8FA]">
        <LoadingState label="Verifying session..." />
      </div>
    );
  }

  if (!isAuthenticated) {
    return <Navigate to="/login" state={{ from: location }} replace />;
  }

  return <Outlet />;
}

export function ClinicRoute() {
  const { clinic, isLoadingClinic } = useClinic();
  const location = useLocation();

  if (isLoadingClinic && !clinic) {
    return (
      <div className="min-h-screen flex items-center justify-center bg-[#F7F8FA]">
        <LoadingState label="Loading clinic workspace..." />
      </div>
    );
  }

  if (!clinic) {
    return <Navigate to="/clinics/select" state={{ from: location }} replace />;
  }

  return <Outlet />;
}
