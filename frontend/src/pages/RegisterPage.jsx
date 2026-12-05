import { useState } from "react";
import { Link, Navigate, useNavigate } from "react-router-dom";
import { Button } from "../components/ui/Button";
import { ErrorAlert } from "../components/ui/Feedback";
import { Input } from "../components/ui/FormFields";
import { useAuth } from "../context/AuthContext";
import { AuthLayout } from "../layouts/AuthLayout";
import { validateEmail } from "../utils/validators";

export function RegisterPage() {
  const { isAuthenticated, register } = useAuth();
  const navigate = useNavigate();

  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fieldErrors, setFieldErrors] = useState({});
  const [submitError, setSubmitError] = useState(null);
  const [submitting, setSubmitting] = useState(false);

  if (isAuthenticated) {
    return <Navigate to="/" replace />;
  }

  const handleSubmit = async (event) => {
    event.preventDefault();
    setSubmitError(null);

    const errors = {};
    if (!fullName.trim()) errors.full_name = "Full name is required.";
    const emailError = validateEmail(email);
    if (emailError) errors.email = emailError;
    if (!password || password.length < 8) {
      errors.password = "Password must be at least 8 characters.";
    } else if (password.length > 128) {
      errors.password = "Password must be 128 characters or fewer.";
    }

    if (Object.keys(errors).length > 0) {
      setFieldErrors(errors);
      return;
    }

    setFieldErrors({});
    setSubmitting(true);
    try {
      await register({
        full_name: fullName.trim(),
        email: email.trim(),
        password,
      });
      navigate("/clinics/select", { replace: true });
    } catch (err) {
      if (err?.fieldErrors) {
        setFieldErrors(err.fieldErrors);
      }
      setSubmitError(err?.message || "Unable to register account.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <AuthLayout
      title="Create your staff account"
      subtitle="Register to create a clinic or join an existing clinic team."
    >
      <form onSubmit={handleSubmit} noValidate className="space-y-4">
        {submitError ? (
          <ErrorAlert
            message={submitError}
            onDismiss={() => setSubmitError(null)}
          />
        ) : null}

        <Input
          label="Full name"
          type="text"
          autoComplete="name"
          required
          placeholder="Dr. Maya Patel"
          value={fullName}
          onChange={(e) => setFullName(e.target.value)}
          error={fieldErrors.full_name}
        />

        <Input
          label="Work email"
          type="email"
          autoComplete="email"
          required
          placeholder="maya@clinic.org"
          value={email}
          onChange={(e) => setEmail(e.target.value)}
          error={fieldErrors.email}
        />

        <Input
          label="Password"
          type="password"
          autoComplete="new-password"
          required
          placeholder="Minimum 8 characters"
          hint="Use 8 to 128 characters."
          value={password}
          onChange={(e) => setPassword(e.target.value)}
          error={fieldErrors.password}
        />

        <Button type="submit" loading={submitting} className="w-full">
          Create account
        </Button>

        <p className="text-xs text-slate-500 text-center pt-1">
          Already have an account?{" "}
          <Link
            to="/login"
            className="font-medium text-teal-700 hover:text-teal-800"
          >
            Sign in
          </Link>
        </p>
      </form>
    </AuthLayout>
  );
}
