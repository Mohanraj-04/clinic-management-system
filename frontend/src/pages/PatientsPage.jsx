import { useCallback, useEffect, useRef, useState } from "react";
import {
  Calendar,
  Edit3,
  Eye,
  Plus,
  Search,
  UserX,
  Users,
} from "lucide-react";
import { listAppointments } from "../api/appointments";
import { listDoctors } from "../api/doctors";
import {
  createPatient,
  deactivatePatient,
  getPatient,
  searchPatients,
  updatePatient,
} from "../api/patients";
import { AppointmentStatusBadge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { ConfirmDialog } from "../components/ui/ConfirmDialog";
import {
  EmptyState,
  ErrorAlert,
  LoadingState,
  PageHeader,
} from "../components/ui/Feedback";
import { Input } from "../components/ui/FormFields";
import { Modal } from "../components/ui/Modal";
import { useClinic } from "../context/ClinicContext";
import { useToast } from "../context/ToastContext";
import {
  formatCalendarDate,
  formatZonedDateTime,
  getTodayInTimeZone,
} from "../utils/datetime";
import {
  canEditPatient,
  canManagePatients,
  isOwnerOrAdmin,
} from "../utils/permissions";
import {
  validateDateOfBirthOptional,
  validateEmail,
  validatePhoneOptional,
} from "../utils/validators";

export function PatientsPage() {
  const { clinicId, clinicTimezone, role } = useClinic();
  const { showToast } = useToast();

  const canCreate = canManagePatients(role);
  const canEdit = canEditPatient(role);
  const canAuthorizeSharedPhone = canManagePatients(role);
  const canDeactivate = isOwnerOrAdmin(role);

  const PAGE_SIZE = 25;
  const [patients, setPatients] = useState([]);
  const [totalPatients, setTotalPatients] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [search, setSearch] = useState("");

  // Create / Edit modal state
  const [formOpen, setFormOpen] = useState(false);
  const [editingPatient, setEditingPatient] = useState(null);
  const [fullName, setFullName] = useState("");
  const [email, setEmail] = useState("");
  const [phone, setPhone] = useState("");
  const [dob, setDob] = useState("");
  const [formErrors, setFormErrors] = useState({});
  const [submitError, setSubmitError] = useState(null);
  const [allowSharedPhone, setAllowSharedPhone] = useState(false);
  const [sharedPhoneCandidates, setSharedPhoneCandidates] = useState([]);
  const [saving, setSaving] = useState(false);

  // Patient Detail modal
  const [detailPatient, setDetailPatient] = useState(null);
  const [detailAppointments, setDetailAppointments] = useState([]);
  const [doctorsMap, setDoctorsMap] = useState(() => new Map());
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState(null);
  const detailReqIdRef = useRef(0);

  // Deactivate dialog
  const [deactivateTarget, setDeactivateTarget] = useState(null);
  const [deactivating, setDeactivating] = useState(false);
  const [deactivateError, setDeactivateError] = useState(null);

  const loadPatients = useCallback(async () => {
    if (!clinicId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await searchPatients(clinicId, {
        q: search.trim() || undefined,
        limit: PAGE_SIZE,
        offset,
      });
      setPatients(data?.items || []);
      setTotalPatients(data?.total ?? 0);
    } catch (err) {
      setError(err?.message || "Failed to load patients.");
    } finally {
      setLoading(false);
    }
  }, [clinicId, search, offset]);

  useEffect(() => {
    loadPatients();
  }, [loadPatients]);

  const openCreateModal = () => {
    setEditingPatient(null);
    setFullName("");
    setEmail("");
    setPhone("");
    setDob("");
    setFormErrors({});
    setSubmitError(null);
    setAllowSharedPhone(false);
    setSharedPhoneCandidates([]);
    setFormOpen(true);
  };

  const openEditModal = (patient) => {
    setEditingPatient(patient);
    setFullName(patient.full_name || "");
    setEmail(patient.email || "");
    setPhone(patient.phone || "");
    setDob(patient.date_of_birth || "");
    setFormErrors({});
    setSubmitError(null);
    setAllowSharedPhone(false);
    setSharedPhoneCandidates([]);
    setFormOpen(true);
  };

  const openDetailModal = async (patient) => {
    const reqId = ++detailReqIdRef.current;
    setDetailPatient(patient);
    setDetailAppointments([]);
    setDetailError(null);
    setLoadingDetail(true);
    try {
      const [freshPatient, appts, docsList] = await Promise.all([
        getPatient(clinicId, patient.id),
        listAppointments(clinicId, {
          patient_id: patient.id,
          order: "desc",
          limit: 25,
        }),
        listDoctors(clinicId).catch(() => []),
      ]);
      if (detailReqIdRef.current !== reqId) return;
      setDetailPatient(freshPatient);
      setDetailAppointments(appts.items || []);
      if (Array.isArray(docsList) && docsList.length > 0) {
        setDoctorsMap(new Map(docsList.map((d) => [d.id, d])));
      }
    } catch (err) {
      if (detailReqIdRef.current !== reqId) return;
      setDetailError(err?.message || "Unable to load patient details.");
    } finally {
      if (detailReqIdRef.current === reqId) {
        setLoadingDetail(false);
      }
    }
  };

  const handleSubmitForm = async (event) => {
    event.preventDefault();
    setSubmitError(null);

    const errors = {};
    if (!fullName.trim()) errors.full_name = "Full name is required.";
    if (email.trim()) {
      const emailErr = validateEmail(email);
      if (emailErr) errors.email = emailErr;
    }
    const phoneErr = validatePhoneOptional(phone);
    if (phoneErr) errors.phone = phoneErr;
    const dobErr = validateDateOfBirthOptional(dob, clinicTimezone);
    if (dobErr) errors.date_of_birth = dobErr;

    if (Object.keys(errors).length > 0) {
      setFormErrors(errors);
      return;
    }

    const trimmedPhone = phone.trim() || null;
    const origPhone = editingPatient?.phone ? editingPatient.phone.trim() : null;
    const phoneChanged = !editingPatient || trimmedPhone !== origPhone;
    const payload = {
      full_name: fullName.trim(),
      email: email.trim() || null,
      date_of_birth: dob || null,
    };
    if (phoneChanged) {
      payload.phone = trimmedPhone;
    }
    if (canAuthorizeSharedPhone && (!editingPatient || phoneChanged) && allowSharedPhone) {
      payload.allow_shared_phone_create = true;
    }

    setFormErrors({});
    setSaving(true);
    try {
      if (editingPatient) {
        await updatePatient(clinicId, editingPatient.id, payload);
        showToast("Patient record updated.");
      } else {
        await createPatient(clinicId, payload);
        showToast("Patient added to clinic.");
      }
      setFormOpen(false);
      await loadPatients();
    } catch (err) {
      if (err?.fieldErrors) setFormErrors(err.fieldErrors);
      if (
        err?.status === 409 &&
        err?.code === "SHARED_PHONE_CONFIRMATION_REQUIRED"
      ) {
        setSharedPhoneCandidates(err.candidates || []);
      }
      setSubmitError(err?.message || "Unable to save patient record.");
    } finally {
      setSaving(false);
    }
  };

  const handleConfirmDeactivate = async () => {
    if (!deactivateTarget) return;
    setDeactivateError(null);
    setDeactivating(true);
    try {
      await deactivatePatient(clinicId, deactivateTarget.id);
      setDeactivateTarget(null);
      await loadPatients();
      showToast("Patient deactivated.");
    } catch (err) {
      setDeactivateError(err?.message || "Failed to deactivate patient.");
    } finally {
      setDeactivating(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Patients"
        subtitle="Active patient directory scoped to this clinic."
        actions={
          canCreate ? (
            <Button size="sm" onClick={openCreateModal}>
              <Plus className="w-3.5 h-3.5" />
              Add patient
            </Button>
          ) : null
        }
      />

      {error ? (
        <ErrorAlert message={error} onDismiss={() => setError(null)} />
      ) : null}

      <Card>
        <div className="px-5 py-3.5 border-b border-slate-200 flex flex-col sm:flex-row sm:items-center justify-between gap-3">
          <div className="relative max-w-sm w-full">
            <Search className="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2 pointer-events-none" />
            <input
              type="search"
              aria-label="Search patients"
              placeholder="Search by name, email, phone, or ID..."
              value={search}
              onChange={(e) => {
                setSearch(e.target.value);
                setOffset(0);
              }}
              className="w-full h-9 pl-9 pr-3 text-sm bg-white text-slate-900 placeholder:text-slate-400 border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
            />
          </div>
          <span className="text-xs text-slate-500 tabular-nums">
            Showing {patients.length === 0 ? 0 : offset + 1}–
            {offset + patients.length} of {totalPatients} active patients
          </span>
        </div>

        {loading ? (
          <LoadingState label="Loading patients..." />
        ) : patients.length === 0 ? (
          <EmptyState
            icon={Users}
            title={
              search.trim()
                ? "No matching patients"
                : "No patients registered yet"
            }
            description={
              search.trim()
                ? "Try clearing or adjusting your search query."
                : "Add your first patient record to start booking appointments."
            }
            action={
              !search.trim() && canCreate ? (
                <Button size="sm" onClick={openCreateModal}>
                  <Plus className="w-3.5 h-3.5" />
                  Add patient
                </Button>
              ) : null
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  <th className="py-2.5 px-5">Patient</th>
                  <th className="py-2.5 px-3">Email</th>
                  <th className="py-2.5 px-3">Phone</th>
                  <th className="py-2.5 px-3">Date of birth</th>
                  <th className="py-2.5 px-5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 text-sm">
                {patients.map((patient) => (
                  <tr key={patient.id} className="hover:bg-slate-50/70">
                    <td className="py-3 px-5">
                      <button
                        type="button"
                        onClick={() => openDetailModal(patient)}
                        className="font-medium text-slate-900 hover:text-teal-700 text-left"
                      >
                        {patient.full_name}
                      </button>
                      <p className="text-xs text-slate-500 tabular-nums">
                        ID #{patient.id}
                      </p>
                    </td>
                    <td className="py-3 px-3 text-slate-600">
                      {patient.email || "—"}
                    </td>
                    <td className="py-3 px-3 text-slate-600 tabular-nums">
                      {patient.phone || "—"}
                    </td>
                    <td className="py-3 px-3 text-slate-600 tabular-nums">
                      {patient.date_of_birth
                        ? formatCalendarDate(patient.date_of_birth)
                        : "—"}
                    </td>
                    <td className="py-3 px-5 text-right">
                      <div className="inline-flex items-center gap-1">
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() => openDetailModal(patient)}
                        >
                          <Eye className="w-3.5 h-3.5" />
                          Details
                        </Button>
                        {canEdit ? (
                          <Button
                            variant="ghost"
                            size="xs"
                            onClick={() => openEditModal(patient)}
                          >
                            <Edit3 className="w-3.5 h-3.5" />
                            Edit
                          </Button>
                        ) : null}
                        {canDeactivate ? (
                          <Button
                            variant="ghost"
                            size="xs"
                            className="text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                            onClick={() => {
                              setDeactivateError(null);
                              setDeactivateTarget(patient);
                            }}
                          >
                            <UserX className="w-3.5 h-3.5" />
                            Deactivate
                          </Button>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            {totalPatients > PAGE_SIZE ? (
              <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-between gap-3">
                <span className="text-xs text-slate-500 tabular-nums">
                  Page {Math.floor(offset / PAGE_SIZE) + 1} of{" "}
                  {Math.max(1, Math.ceil(totalPatients / PAGE_SIZE))}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="xs"
                    disabled={offset === 0}
                    onClick={() =>
                      setOffset((prev) => Math.max(0, prev - PAGE_SIZE))
                    }
                  >
                    Previous
                  </Button>
                  <Button
                    variant="secondary"
                    size="xs"
                    disabled={offset + PAGE_SIZE >= totalPatients}
                    onClick={() => setOffset((prev) => prev + PAGE_SIZE)}
                  >
                    Next
                  </Button>
                </div>
              </div>
            ) : null}
          </div>
        )}
      </Card>

      {/* Add / Edit Patient Modal */}
      <Modal
        open={formOpen}
        onClose={() => {
          if (!saving) setFormOpen(false);
        }}
        title={editingPatient ? "Edit patient" : "Add new patient"}
        description={
          editingPatient
            ? `Update demographic details for ${editingPatient.full_name}.`
            : "Register a patient profile inside this clinic."
        }
        size="sm"
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setFormOpen(false)}
              disabled={saving}
            >
              Cancel
            </Button>
            <Button type="submit" form="patient-form" loading={saving}>
              {editingPatient ? "Save changes" : "Create patient"}
            </Button>
          </>
        }
      >
        <form
          id="patient-form"
          onSubmit={handleSubmitForm}
          noValidate
          className="space-y-4"
        >
          {submitError ? (
            <ErrorAlert
              message={submitError}
              onDismiss={() => setSubmitError(null)}
            />
          ) : null}

          <Input
            label="Full name"
            required
            placeholder="Alex Rivera"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            error={formErrors.full_name}
          />

          <Input
            label="Email"
            type="email"
            placeholder="alex@example.com"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            error={formErrors.email}
          />

          <Input
            label="Phone number"
            type="tel"
            placeholder="+91 98765 43210"
            hint="Use +country code for international numbers or local 10 digits."
            value={phone}
            onChange={(e) => {
              setPhone(e.target.value);
              setAllowSharedPhone(false);
              setSharedPhoneCandidates([]);
            }}
            error={formErrors.phone}
          />

          {sharedPhoneCandidates.length > 0 ? (
            <div className="rounded-md border border-amber-200 bg-amber-50 p-3 space-y-2 text-xs text-amber-900">
              <p className="font-medium">
                Existing patient(s) already use this phone number:
              </p>
              <ul className="list-disc pl-4 space-y-0.5">
                {sharedPhoneCandidates.map((candidate) => (
                  <li key={candidate.id}>
                    {candidate.full_name} (ID #{candidate.id})
                  </li>
                ))}
              </ul>
              {canAuthorizeSharedPhone ? (
                <label className="flex items-center gap-2 font-medium cursor-pointer pt-1">
                  <input
                    type="checkbox"
                    checked={allowSharedPhone}
                    onChange={(e) => setAllowSharedPhone(e.target.checked)}
                  />
                  Confirm sharing this phone with existing family member(s)
                </label>
              ) : (
                <p className="font-medium text-amber-800 pt-1">
                  Only clinic owners, admins, or receptionists can assign a shared
                  family phone number.
                </p>
              )}
            </div>
          ) : null}

          <Input
            label="Date of birth"
            type="date"
            min="1900-01-01"
            max={getTodayInTimeZone(clinicTimezone)}
            value={dob}
            onChange={(e) => setDob(e.target.value)}
            error={formErrors.date_of_birth}
          />
        </form>
      </Modal>

      {/* Patient Detail Modal */}
      <Modal
        open={Boolean(detailPatient)}
        onClose={() => {
          detailReqIdRef.current += 1;
          setDetailPatient(null);
        }}
        title={detailPatient?.full_name || "Patient details"}
        description={
          detailPatient ? `Patient ID #${detailPatient.id}` : undefined
        }
        size="md"
        footer={
          <>
            {detailPatient && canEdit ? (
              <Button
                variant="secondary"
                onClick={() => {
                  const target = detailPatient;
                  detailReqIdRef.current += 1;
                  setDetailPatient(null);
                  openEditModal(target);
                }}
              >
                Edit patient
              </Button>
            ) : null}
            <Button
              onClick={() => {
                detailReqIdRef.current += 1;
                setDetailPatient(null);
              }}
            >
              Close
            </Button>
          </>
        }
      >
        {detailPatient ? (
          <div className="space-y-5">
            {detailError ? (
              <ErrorAlert
                message={detailError}
                onDismiss={() => setDetailError(null)}
              />
            ) : null}

            <dl className="grid grid-cols-1 sm:grid-cols-2 gap-3 text-sm bg-slate-50 border border-slate-200 rounded-md p-4">
              <div>
                <dt className="text-xs text-slate-500">Email</dt>
                <dd className="text-slate-900 font-medium mt-0.5">
                  {detailPatient.email || "—"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Phone</dt>
                <dd className="text-slate-900 font-medium mt-0.5 tabular-nums">
                  {detailPatient.phone || "—"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Date of birth</dt>
                <dd className="text-slate-900 font-medium mt-0.5 tabular-nums">
                  {detailPatient.date_of_birth
                    ? formatCalendarDate(detailPatient.date_of_birth)
                    : "—"}
                </dd>
              </div>
              <div>
                <dt className="text-xs text-slate-500">Created</dt>
                <dd className="text-slate-900 font-medium mt-0.5 tabular-nums">
                  {formatZonedDateTime(
                    detailPatient.created_at,
                    clinicTimezone
                  )}
                </dd>
              </div>
            </dl>

            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-500 mb-2">
                Appointment history
              </h3>
              {loadingDetail ? (
                <LoadingState label="Loading appointments..." />
              ) : detailAppointments.length === 0 ? (
                <div className="py-6 text-center text-xs text-slate-500 border border-dashed border-slate-200 rounded-md flex flex-col items-center gap-1.5">
                  <Calendar className="w-4 h-4 text-slate-400" />
                  <span>No appointments found for this patient.</span>
                </div>
              ) : (
                <div className="border border-slate-200 rounded-md divide-y divide-slate-200">
                  {detailAppointments.map((appt) => (
                    <div
                      key={appt.id}
                      className="px-3.5 py-2.5 flex items-center justify-between gap-3 text-xs"
                    >
                      <div>
                        <p className="font-medium text-slate-900 tabular-nums">
                          {formatZonedDateTime(appt.starts_at, clinicTimezone)}
                        </p>
                        <p className="text-slate-500">
                          {doctorsMap.get(appt.doctor_id)?.user?.full_name ||
                            `Doctor #${appt.doctor_id}`}
                          {appt.reason ? ` · ${appt.reason}` : ""}
                        </p>
                      </div>
                      <AppointmentStatusBadge status={appt.status} />
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        ) : null}
      </Modal>

      {/* Deactivate Confirmation */}
      <ConfirmDialog
        open={Boolean(deactivateTarget)}
        onClose={() => setDeactivateTarget(null)}
        onConfirm={handleConfirmDeactivate}
        loading={deactivating}
        error={deactivateError}
        title="Deactivate patient"
        confirmLabel="Deactivate patient"
        message={
          deactivateTarget
            ? `Deactivate ${deactivateTarget.full_name}? Historical appointments remain intact, but new appointments cannot be booked for an inactive patient.`
            : ""
        }
      />
    </div>
  );
}
