import { useState } from "react";
import { Link, Navigate, useLocation, useNavigate } from "react-router-dom";
import { Button } from "../components/ui/Button";
import { ErrorAlert } from "../components/ui/Feedback";
import { Input } from "../components/ui/FormFields";
import { useAuth } from "../context/AuthContext";
import { AuthLayout } from "../layouts/AuthLayout";
import { validateEmail } from "../utils/validators";

function getSafeRedirectTarget(fromLocation) {
  const pathname = fromLocation?.pathname;
  if (
    typeof pathname !== "string" ||
    !pathname.startsWith("/") ||
    pathname.startsWith("//") ||
    pathname.includes("\\")
  ) {
    return "/";
  }
  const search = typeof fromLocation?.search === "string" ? fromLocation.search : "";
  return `${pathname}${search}`;
}

export function LoginPage() {
  const { isAuthenticated, login, sessionNotice, clearSessionNotice } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const fromPath = getSafeRedirectTarget(location.state?.from);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitError, setSubmitError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  if (isAuthenticated) {
    return <Navigate to={fromPath} replace />;
  }

  const handleSubmit = async (event) => {
    event.preventDefault();
    setSubmitError(null);
    clearSessionNotice();

    const errors = {};
    const emailError = validateEmail(email);
    if (emailError) errors.email = emailError;
    if (!password) errors.password = "Password is required.";

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return;
    }

    setFieldErrors({});
    setSubmitting(true);
    try {
      await login({ email: email.trim(), password });
      navigate(fromPath, { replace: true });
    } catch (err) {
      if (err?.fieldErrors) setFieldErrors(err.fieldErrors);
      setSubmitError(err?.message || "Unable to sign in.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title="Sign in to your workspace"
      subtitle="Enter your clinic staff credentials to continue."
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        {sessionNotice ? (
          <ErrorAlert message={sessionNotice} onDismiss={clearSessionNotice} />
        ) : null}
        {submitError ? (
          <ErrorAlert
            message={submitError}
            onDismiss={() => setSubmitError(null)}
          />
        ) : null}

        <Input
          label="Work email"
          type="email"
          autoComplete="email"
          required
          placeholder="you@clinic.org"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          error={fieldErrors.email}
        />

        <Input
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          placeholder="Enter your password"
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={fieldErrors.password}
        />

        <Button type="submit" loading={submitting} className="w-full">
          Sign in
        </Button>

        <p className="text-xs text-slate-500 text-center pt-1">
          New clinic administrator or practitioner?{" "}
          <Link
            to="/register"
            className="font-medium text-teal-700 hover:text-teal-800"
          >
            Create an account
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
