import { useMemo, useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import {
  ArrowRight,
  Building2,
  LogOut,
  Plus,
  RefreshCw,
  Trash2,
  Info,
} from "lucide-react";
import { RoleBadge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, CardHeader } from "../components/ui/Card";
import { EmptyState, ErrorAlert, LoadingState } from "../components/ui/Feedback";
import { Input, Select, Textarea } from "../components/ui/FormFields";
import { useAuth } from "../context/AuthContext";
import { useClinic } from "../context/ClinicContext";
import { useToast } from "../context/ToastContext";
import { getSupportedTimezones } from "../utils/datetime";
import {
  slugifyName,
  validateClinicSlug,
  validateEmail,
  validateIanaTimeZone,
  validatePhoneOptional,
} from "../utils/validators";

function resolveSafeRedirectTarget(from) {
  if (!from || typeof from.pathname !== "string") return "/";
  const path = from.pathname.startsWith("/") ? from.pathname : "/";
  if (path === "/clinics/select") return "/";
  return `${path}${from.search || ""}${from.hash || ""}`;
}

export function ClinicSelectPage() {
  const { user, logout } = useAuth();
  const {
    availableClinics,
    isLoadingAvailableClinics,
    availableClinicsError,
    refreshAvailableClinics,
    rememberedClinics,
    selectClinic,
    createAndSelectClinic,
    forgetClinic,
    clinicError,
    clearClinicError,
  } = useClinic();
  const { showToast } = useToast();
  const navigate = useNavigate();
  const location = useLocation();
  const returnToPath = resolveSafeRedirectTarget(location.state?.from);

  const timezones = useMemo(() => getSupportedTimezones(), []);
  const availableClinicIds = useMemo(
    () => new Set(availableClinics.map((c) => c.id)),
    [availableClinics]
  );
  const recentOnlyClinics = useMemo(
    () => rememberedClinics.filter((c) => !availableClinicIds.has(c.id)),
    [availableClinicIds, rememberedClinics]
  );

  // Connect existing clinic by ID
  const [joinId, setJoinId] = useState("");
  const [joinError, setJoinError] = useState(null);
  const [joiningId, setJoiningId] = useState(null);
  const [joiningSource, setJoiningSource] = useState(null);

  // Create new clinic
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugTouched, setSlugTouched] = useState(false);
  const [timezone, setTimezone] = useState("Asia/Kolkata");
  const [defaultCountryCode, setDefaultCountryCode] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [address, setAddress] = useState("");
  const [createErrors, setCreateErrors] = useState({});
  const [createSubmitError, setCreateSubmitError] = useState(null);
  const [creating, setCreating] = useState(false);

  const handleOpenClinic = async (clinicId, source = "list") => {
    setJoinError(null);
    clearClinicError();
    setJoiningId(clinicId);
    setJoiningSource(source);
    try {
      await selectClinic(Number(clinicId));
      navigate(returnToPath, { replace: true });
    } catch (err) {
      setJoinError(err?.message || "Unable to open clinic.");
    } finally {
      setJoiningId(null);
      setJoiningSource(null);
    }
  };

  const handleJoinSubmit = async (event) => {
    event.preventDefault();
    const numeric = Number(joinId);
    if (!joinId.trim() || !Number.isInteger(numeric) || numeric <= 0) {
      setJoinError("Enter a valid positive numeric Clinic ID.");
      return;
    }
    await handleOpenClinic(numeric, "manual");
  };

  const handleNameChange = (value) => {
    setName(value);
    if (!slugTouched) {
      setSlug(slugifyName(value));
    }
  };

  const handleCreateSubmit = async (event) => {
    event.preventDefault();
    setCreateSubmitError(null);

    const errors = {};
    if (!name.trim()) errors.name = "Clinic name is required.";
    const slugErr = validateClinicSlug(slug);
    if (slugErr) errors.slug = slugErr;
    const tzErr = validateIanaTimeZone(timezone);
    if (tzErr) errors.timezone = tzErr;
    if (email.trim()) {
      const emailErr = validateEmail(email);
      if (emailErr) errors.email = emailErr;
    }
    const phoneErr = validatePhoneOptional(phone);
    if (phoneErr) errors.phone = phoneErr;

    if (Object.keys(errors).length > 0) {
      setCreateErrors(errors);
      return;
    }

    setCreateErrors({});
    setCreating(true);
    try {
      const created = await createAndSelectClinic({
        name: name.trim(),
        slug: slug.trim().toLowerCase(),
        timezone: timezone.trim(),
        default_country_code: defaultCountryCode || null,
        email: email.trim() || null,
        phone: phone.trim() || null,
        address: address.trim() || null,
      });
      showToast(`Clinic "${created.name}" created.`);
      navigate(returnToPath, { replace: true });
    } catch (err) {
      if (err?.fieldErrors) {
        setCreateErrors(err.fieldErrors);
      }
      setCreateSubmitError(err?.message || "Unable to create clinic.");
    } finally {
      setCreating(false);
    }
  };

  return (
    <div className="min-h-screen bg-[#F7F8FA] flex flex-col">
      <header className="h-14 bg-white border-b border-slate-200 px-4 sm:px-8 flex items-center justify-between">
        <div className="flex items-center gap-2.5">
          <div className="w-7 h-7 rounded-md bg-teal-700 text-white flex items-center justify-center">
            <Building2 className="w-4 h-4" />
          </div>
          <span className="text-sm font-semibold text-slate-900">
            Valoxis Clinic OS
          </span>
        </div>

        <div className="flex items-center gap-4">
          <div className="text-right hidden sm:block">
            <p className="text-xs font-medium text-slate-900">
              {user?.full_name}
            </p>
            <p className="text-[11px] text-slate-500">{user?.email}</p>
          </div>
          <Button
            variant="secondary"
            size="sm"
            onClick={() => {
              logout();
              navigate("/login");
            }}
          >
            <LogOut className="w-3.5 h-3.5" />
            Sign out
          </Button>
        </div>
      </header>

      <main className="flex-1 max-w-5xl w-full mx-auto px-4 sm:px-8 py-8 space-y-6">
        <div>
          <h1 className="text-xl font-semibold text-slate-900 tracking-tight">
            Select a clinic workspace
          </h1>
          <p className="text-sm text-slate-500 mt-1">
            Open an existing clinic you belong to or register a new clinic.
          </p>
        </div>

        {clinicError ? (
          <ErrorAlert message={clinicError} onDismiss={clearClinicError} />
        ) : null}

        <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
          <div className="lg:col-span-6 space-y-6">
            <Card>
              <CardHeader
                title="Your clinics"
                description="Active clinics linked to your account across all sessions."
                action={
                  <Button
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={() => refreshAvailableClinics()}
                    disabled={isLoadingAvailableClinics}
                  >
                    <RefreshCw
                      className={`w-3.5 h-3.5 ${
                        isLoadingAvailableClinics ? "animate-spin" : ""
                      }`}
                    />
                    Refresh
                  </Button>
                }
              />
              {availableClinicsError ? (
                <div className="p-4">
                  <ErrorAlert message={availableClinicsError} />
                </div>
              ) : isLoadingAvailableClinics && availableClinics.length === 0 ? (
                <LoadingState label="Loading your clinic memberships..." />
              ) : availableClinics.length === 0 ? (
                <EmptyState
                  icon={Building2}
                  title="No active clinics yet"
                  description="Create your first clinic workspace or enter a Clinic ID below if an admin invited you."
                />
              ) : (
                <div className="divide-y divide-slate-200">
                  {availableClinics.map((item) => (
                    <div
                      key={item.id}
                      className="px-5 py-3.5 flex items-center justify-between gap-3 hover:bg-slate-50/70 transition-colors"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <p className="text-sm font-medium text-slate-900 truncate">
                            {item.name}
                          </p>
                          {item.role ? <RoleBadge role={item.role} /> : null}
                        </div>
                        <p className="text-xs text-slate-500 mt-0.5 tabular-nums">
                          ID #{item.id} · {item.slug} · {item.timezone}
                        </p>
                      </div>
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={joiningId !== null}
                        loading={joiningSource === "list" && joiningId === item.id}
                        onClick={() => handleOpenClinic(item.id, "list")}
                      >
                        Open
                        <ArrowRight className="w-3.5 h-3.5" />
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            {recentOnlyClinics.length > 0 ? (
              <Card>
                <CardHeader
                  title="Recent browser shortcuts"
                  description="Saved workspaces previously opened in this browser."
                />
                <div className="divide-y divide-slate-200">
                  {recentOnlyClinics.map((item) => (
                    <div
                      key={item.id}
                      className="px-5 py-3.5 flex items-center justify-between gap-3 hover:bg-slate-50/70 transition-colors"
                    >
                      <div className="min-w-0">
                        <div className="flex items-center gap-2">
                          <p className="text-sm font-medium text-slate-900 truncate">
                            {item.name}
                          </p>
                          {item.role ? <RoleBadge role={item.role} /> : null}
                        </div>
                        <p className="text-xs text-slate-500 mt-0.5 tabular-nums">
                          ID #{item.id} · {item.slug} · {item.timezone}
                        </p>
                      </div>
                      <div className="flex items-center gap-1.5 shrink-0">
                        <Button
                          variant="secondary"
                          size="sm"
                          disabled={joiningId !== null}
                          loading={
                            joiningSource === "list" && joiningId === item.id
                          }
                          onClick={() => handleOpenClinic(item.id, "list")}
                        >
                          Open
                          <ArrowRight className="w-3.5 h-3.5" />
                        </Button>
                        <button
                          type="button"
                          onClick={() => forgetClinic(item.id)}
                          title="Remove from saved list"
                          aria-label={`Remove ${item.name} from saved clinics`}
                          className="p-1.5 text-slate-400 hover:text-rose-600 rounded hover:bg-rose-50 transition-colors"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>
                  ))}
                </div>
              </Card>
            ) : null}

            <Card>
              <CardHeader
                title="Open clinic by ID"
                description="If an owner or admin added you to a clinic, enter its Clinic ID."
              />
              <form
                onSubmit={handleJoinSubmit}
                noValidate
                className="p-5 space-y-4"
              >
                {joinError ? (
                  <ErrorAlert
                    message={joinError}
                    onDismiss={() => setJoinError(null)}
                  />
                ) : null}

                <Input
                  label="Clinic ID"
                  type="number"
                  min={1}
                  required
                  placeholder="e.g. 1"
                  value={joinId}
                  onChange={(e) => setJoinId(e.target.value)}
                />

                <div className="flex items-start gap-2 text-xs text-slate-500 bg-slate-50 border border-slate-200/80 rounded-md px-3 py-2.5">
                  <Info className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
                  <span>
                    The backend verifies your active clinic membership directly
                    when opening a clinic by ID.
                  </span>
                </div>

                <Button
                  type="submit"
                  variant="secondary"
                  disabled={joiningId !== null && joiningSource !== "manual"}
                  loading={joiningSource === "manual" && joiningId !== null}
                >
                  Connect clinic
                  <ArrowRight className="w-3.5 h-3.5" />
                </Button>
              </form>
            </Card>
          </div>

          <div className="lg:col-span-6">
            <Card>
              <CardHeader
                title="Create a new clinic"
                description="You will automatically be assigned as the clinic owner."
              />
              <form
                onSubmit={handleCreateSubmit}
                noValidate
                className="p-5 space-y-4"
              >
                {createSubmitError ? (
                  <ErrorAlert
                    message={createSubmitError}
                    onDismiss={() => setCreateSubmitError(null)}
                  />
                ) : null}

                <Input
                  label="Clinic name"
                  required
                  placeholder="Sunrise Medical Clinic"
                  value={name}
                  onChange={(e) => handleNameChange(e.target.value)}
                  error={createErrors.name}
                />

                <Input
                  label="Clinic slug"
                  required
                  placeholder="sunrise-clinic"
                  hint="Unique lowercase identifier (letters, digits, hyphens)."
                  value={slug}
                  onChange={(e) => {
                    setSlugTouched(true);
                    setSlug(e.target.value.toLowerCase());
                  }}
                  error={createErrors.slug}
                />

                <div className="space-y-1.5">
                  <label
                    htmlFor="create-clinic-timezone"
                    className="block text-xs font-medium text-slate-700"
                  >
                    Clinic timezone <span className="text-rose-600">*</span>
                  </label>
                  <input
                    id="create-clinic-timezone"
                    list="iana-timezones"
                    value={timezone}
                    onChange={(e) => setTimezone(e.target.value)}
                    placeholder="Asia/Kolkata"
                    className="w-full h-9 px-3 text-sm bg-white text-slate-900 border border-slate-200 hover:border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
                  />
                  <datalist id="iana-timezones">
                    {timezones.map((tz) => (
                      <option key={tz} value={tz} />
                    ))}
                  </datalist>
                  {createErrors.timezone ? (
                    <p className="text-xs text-rose-600">
                      {createErrors.timezone}
                    </p>
                  ) : (
                    <p className="text-xs text-slate-500">
                      Exact IANA timezone identifier (e.g. Asia/Kolkata,
                      America/New_York).
                    </p>
                  )}
                </div>

                <Select
                  label="Default phone country code"
                  value={defaultCountryCode}
                  onChange={(e) => setDefaultCountryCode(e.target.value)}
                  error={createErrors.default_country_code}
                  hint="Optional ISO code for normalizing national 10-digit phones (leave blank to require +country code)."
                >
                  <option value="">None (require +country code)</option>
                  <option value="IN">IN — India (+91)</option>
                  <option value="US">US — United States (+1)</option>
                  <option value="CA">CA — Canada (+1)</option>
                  <option value="GB">GB — United Kingdom (+44)</option>
                  <option value="SG">SG — Singapore (+65)</option>
                  <option value="AE">AE — UAE (+971)</option>
                  <option value="AU">AU — Australia (+61)</option>
                  <option value="DE">DE — Germany (+49)</option>
                </Select>

                <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                  <Input
                    label="Clinic email"
                    type="email"
                    placeholder="desk@clinic.org"
                    value={email}
                    onChange={(e) => setEmail(e.target.value)}
                    error={createErrors.email}
                  />
                  <Input
                    label="Phone"
                    type="tel"
                    placeholder="+91 98765 43210"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    error={createErrors.phone}
                  />
                </div>

                <Textarea
                  label="Address"
                  rows={2}
                  placeholder="Street address, suite, city"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  error={createErrors.address}
                />

                <Button type="submit" loading={creating} className="w-full">
                  <Plus className="w-4 h-4" />
                  Create clinic workspace
                </Button>
              </form>
            </Card>
          </div>
        </div>
      </main>
    </div>
  );
}
