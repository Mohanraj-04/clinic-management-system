import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  CalendarClock,
  Edit3,
  Info,
  Plus,
  Stethoscope,
  UserX,
} from "lucide-react";
import {
  createDoctor,
  deactivateDoctor,
  listDoctors,
  updateDoctor,
} from "../api/doctors";
import { listClinicMembers } from "../api/members";
import { Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import { ConfirmDialog } from "../components/ui/ConfirmDialog";
import {
  EmptyState,
  ErrorAlert,
  LoadingState,
  PageHeader,
} from "../components/ui/Feedback";
import { Input, Select } from "../components/ui/FormFields";
import { Modal } from "../components/ui/Modal";
import { useClinic } from "../context/ClinicContext";
import { useToast } from "../context/ToastContext";
import { CLINIC_ROLES, isOwnerOrAdmin } from "../utils/permissions";

export function DoctorsPage() {
  const { clinicId, role } = useClinic();
  const { showToast } = useToast();
  const canManage = isOwnerOrAdmin(role);

  const [doctors, setDoctors] = useState([]);
  const [members, setMembers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Create / Edit modal
  const [formOpen, setFormOpen] = useState(false);
  const [editingDoctor, setEditingDoctor] = useState(null);
  const [selectedMembershipId, setSelectedMembershipId] = useState("");
  const [specialty, setSpecialty] = useState("");
  const [durationMinutes, setDurationMinutes] = useState("30");
  const [formErrors, setFormErrors] = useState({});
  const [submitError, setSubmitError] = useState(null);
  const [saving, setSaving] = useState(false);

  // Deactivate dialog
  const [deactivateTarget, setDeactivateTarget] = useState(null);
  const [deactivating, setDeactivating] = useState(false);
  const [deactivateError, setDeactivateError] = useState(null);

  const loadData = useCallback(async () => {
    if (!clinicId) return;
    setLoading(true);
    setError(null);
    try {
      const [doctorsData, membersData] = await Promise.all([
        listDoctors(clinicId),
        listClinicMembers(clinicId),
      ]);
      setDoctors(doctorsData);
      setMembers(membersData);
    } catch (err) {
      setError(err?.message || "Failed to load clinic doctors.");
    } finally {
      setLoading(false);
    }
  }, [clinicId]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const eligibleMemberships = useMemo(() => {
    const takenIds = new Set(doctors.map((d) => d.clinic_membership_id));
    return members.filter(
      (m) => m.role === CLINIC_ROLES.DOCTOR && !takenIds.has(m.id)
    );
  }, [doctors, members]);

  const openCreateModal = () => {
    setEditingDoctor(null);
    setSelectedMembershipId(
      eligibleMemberships[0] ? String(eligibleMemberships[0].id) : ""
    );
    setSpecialty("");
    setDurationMinutes("30");
    setFormErrors({});
    setSubmitError(null);
    setFormOpen(true);
  };

  const openEditModal = (doctor) => {
    setEditingDoctor(doctor);
    setSelectedMembershipId(String(doctor.clinic_membership_id));
    setSpecialty(doctor.specialty || "");
    setDurationMinutes(String(doctor.consultation_duration_minutes || 30));
    setFormErrors({});
    setSubmitError(null);
    setFormOpen(true);
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setSubmitError(null);

    const errors = {};
    if (!editingDoctor && !selectedMembershipId) {
      errors.clinic_membership_id = "Select an eligible doctor membership.";
    }
    const parsedDuration = Number(durationMinutes);
    if (
      !Number.isInteger(parsedDuration) ||
      parsedDuration < 5 ||
      parsedDuration > 480
    ) {
      errors.consultation_duration_minutes =
        "Consultation duration must be between 5 and 480 minutes.";
    }
    if (specialty.trim().length > 150) {
      errors.specialty = "Specialty must be 150 characters or fewer.";
    }

    if (Object.keys(errors).length > 0) {
      setFormErrors(errors);
      return;
    }

    setFormErrors({});
    setSaving(true);
    try {
      if (editingDoctor) {
        await updateDoctor(clinicId, editingDoctor.id, {
          specialty: specialty.trim() || null,
          consultation_duration_minutes: parsedDuration,
        });
        showToast("Doctor profile updated.");
      } else {
        await createDoctor(clinicId, {
          clinic_membership_id: Number(selectedMembershipId),
          specialty: specialty.trim() || null,
          consultation_duration_minutes: parsedDuration,
        });
        showToast("Doctor profile created.");
      }
      setFormOpen(false);
      await loadData();
    } catch (err) {
      if (err?.fieldErrors) setFormErrors(err.fieldErrors);
      setSubmitError(err?.message || "Unable to save doctor profile.");
    } finally {
      setSaving(false);
    }
  };

  const handleConfirmDeactivate = async () => {
    if (!deactivateTarget) return;
    setDeactivateError(null);
    setDeactivating(true);
    try {
      await deactivateDoctor(clinicId, deactivateTarget.id);
      setDeactivateTarget(null);
      await loadData();
      showToast("Doctor deactivated.");
    } catch (err) {
      setDeactivateError(err?.message || "Failed to deactivate doctor.");
    } finally {
      setDeactivating(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Doctors"
        subtitle="Active practitioner profiles, consultation lengths, and clinic schedules."
        actions={
          canManage ? (
            <Button size="sm" disabled={loading} onClick={openCreateModal}>
              <Plus className="w-3.5 h-3.5" />
              Add doctor profile
            </Button>
          ) : null
        }
      />

      {error ? (
        <ErrorAlert message={error} onDismiss={() => setError(null)} />
      ) : null}

      <Card>
        {loading ? (
          <LoadingState label="Loading doctors..." />
        ) : doctors.length === 0 ? (
          <EmptyState
            icon={Stethoscope}
            title="No active doctor profiles"
            description="Create a doctor profile from an active clinic member with the Doctor role."
            action={
              canManage ? (
                <Button size="sm" onClick={openCreateModal}>
                  <Plus className="w-3.5 h-3.5" />
                  Add doctor profile
                </Button>
              ) : null
            }
          />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  <th className="py-2.5 px-5">Doctor</th>
                  <th className="py-2.5 px-3">Specialty</th>
                  <th className="py-2.5 px-3">Default slot</th>
                  <th className="py-2.5 px-3">Membership</th>
                  <th className="py-2.5 px-5 text-right">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200 text-sm">
                {doctors.map((doctor) => (
                  <tr key={doctor.id} className="hover:bg-slate-50/70">
                    <td className="py-3 px-5">
                      <Link
                        to={`/doctors/${doctor.id}`}
                        className="font-medium text-slate-900 hover:text-teal-700"
                      >
                        {doctor.user.full_name}
                      </Link>
                      <p className="text-xs text-slate-500">
                        {doctor.user.email} · Doctor #{doctor.id}
                      </p>
                    </td>
                    <td className="py-3 px-3 text-slate-700">
                      {doctor.specialty ? (
                        doctor.specialty
                      ) : (
                        <span className="text-slate-400">General</span>
                      )}
                    </td>
                    <td className="py-3 px-3 tabular-nums">
                      <Badge variant="neutral">
                        {doctor.consultation_duration_minutes} min
                      </Badge>
                    </td>
                    <td className="py-3 px-3 text-xs text-slate-500 tabular-nums">
                      Member #{doctor.clinic_membership_id}
                    </td>
                    <td className="py-3 px-5 text-right">
                      <div className="inline-flex items-center gap-1">
                        <Link to={`/doctors/${doctor.id}`}>
                          <Button variant="secondary" size="xs">
                            <CalendarClock className="w-3.5 h-3.5" />
                            Schedule &amp; hours
                          </Button>
                        </Link>
                        {canManage ? (
                          <>
                            <Button
                              variant="ghost"
                              size="xs"
                              onClick={() => openEditModal(doctor)}
                            >
                              <Edit3 className="w-3.5 h-3.5" />
                              Edit
                            </Button>
                            <Button
                              variant="ghost"
                              size="xs"
                              className="text-rose-700 hover:bg-rose-50 hover:text-rose-800"
                              onClick={() => {
                                setDeactivateError(null);
                                setDeactivateTarget(doctor);
                              }}
                            >
                              <UserX className="w-3.5 h-3.5" />
                              Deactivate
                            </Button>
                          </>
                        ) : null}
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Add / Edit Doctor Modal */}
      <Modal
        open={formOpen}
        onClose={() => {
          if (!saving) setFormOpen(false);
        }}
        title={
          editingDoctor ? "Edit doctor profile" : "Create doctor profile"
        }
        description={
          editingDoctor
            ? `Update clinical profile details for ${editingDoctor.user.full_name}.`
            : "Link a clinic member with the Doctor role to a practitioner profile."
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
            {(editingDoctor || eligibleMemberships.length > 0) ? (
              <Button type="submit" form="doctor-form" loading={saving}>
                {editingDoctor ? "Save changes" : "Create doctor"}
              </Button>
            ) : null}
          </>
        }
      >
        <form
          id="doctor-form"
          onSubmit={handleSubmit}
          noValidate
          className="space-y-4"
        >
          {submitError ? (
            <ErrorAlert
              message={submitError}
              onDismiss={() => setSubmitError(null)}
            />
          ) : null}

          {!editingDoctor ? (
            eligibleMemberships.length === 0 ? (
              <div className="flex items-start gap-2.5 text-xs text-slate-700 bg-slate-50 border border-slate-200 rounded-md p-3.5">
                <Info className="w-4 h-4 text-teal-700 shrink-0 mt-0.5" />
                <div className="space-y-2">
                  <p>
                    No unassigned active members with the{" "}
                    <strong>Doctor</strong> role are available in this clinic.
                  </p>
                  <p className="text-slate-500">
                    Add a member with role <code>doctor</code> (or promote an
                    existing member) in{" "}
                    <Link
                      to="/settings"
                      className="text-teal-700 font-medium underline"
                    >
                      Settings &amp; Team
                    </Link>{" "}
                    first.
                  </p>
                </div>
              </div>
            ) : (
              <Select
                label="Clinic membership (Doctor role)"
                required
                value={selectedMembershipId}
                onChange={(e) => setSelectedMembershipId(e.target.value)}
                error={formErrors.clinic_membership_id}
              >
                {eligibleMemberships.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.user.full_name} ({m.user.email}) — Member #{m.id}
                  </option>
                ))}
              </Select>
            )
          ) : null}

          {(editingDoctor || eligibleMemberships.length > 0) ? (
            <>
              <Input
                label="Specialty"
                placeholder="General Medicine, Pediatrics, Cardiology..."
                value={specialty}
                onChange={(e) => setSpecialty(e.target.value)}
                error={formErrors.specialty}
              />

              <Input
                label="Default consultation duration (minutes)"
                type="number"
                min={5}
                max={480}
                required
                hint="Allowed range: 5 to 480 minutes."
                value={durationMinutes}
                onChange={(e) => setDurationMinutes(e.target.value)}
                error={formErrors.consultation_duration_minutes}
              />
            </>
          ) : null}
        </form>
      </Modal>

      <ConfirmDialog
        open={Boolean(deactivateTarget)}
        onClose={() => setDeactivateTarget(null)}
        onConfirm={handleConfirmDeactivate}
        loading={deactivating}
        error={deactivateError}
        title="Deactivate doctor profile"
        confirmLabel="Deactivate doctor"
        message={
          deactivateTarget
            ? `Deactivate Dr. ${deactivateTarget.user.full_name}? Existing appointments remain intact for status updates or cancellation, while new bookings will be blocked.`
            : ""
        }
      />
    </div>
  );
}
