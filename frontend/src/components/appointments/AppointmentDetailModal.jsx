import { useEffect, useState } from "react";
import { Calendar, Edit3, IndianRupee, XCircle } from "lucide-react";
import {
  cancelAppointment,
  updateAppointmentStatus,
} from "../../api/appointments";
import { getDoctor } from "../../api/doctors";
import { PaymentCollectionModal } from "../queue/PaymentCollectionModal";
import { AppointmentStatusBadge, PaymentStatusBadge, SourceBadge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { ConfirmDialog } from "../ui/ConfirmDialog";
import { ErrorAlert } from "../ui/Feedback";
import { Modal } from "../ui/Modal";
import { useClinic } from "../../context/ClinicContext";
import { useToast } from "../../context/ToastContext";
import {
  formatZonedDate,
  formatZonedDateTime,
  formatZonedTime,
} from "../../utils/datetime";
import {
  canManageAppointments,
  canTransitionAppointment,
} from "../../utils/permissions";

const STATUS_TRANSITIONS = {
  booked: [
    { value: "checked_in", label: "Check in" },
    { value: "no_show", label: "Mark no-show" },
  ],
  checked_in: [
    { value: "in_consultation", label: "Start consultation" },
  ],
  in_consultation: [
    { value: "completed", label: "Mark completed" },
  ],
  completed: [],
  cancelled: [],
  no_show: [],
};

const TERMINAL_STATUSES = new Set(["completed", "cancelled", "no_show"]);

export function AppointmentDetailModal({
  appointment,
  open,
  onClose,
  onUpdated,
  onOpenReschedule,
  patientMap,
  doctorMap,
}) {
  const { clinicId, clinicTimezone, membership, role } = useClinic();
  const { showToast } = useToast();

  const [resolvedDoctor, setResolvedDoctor] = useState(null);
  const [actionError, setActionError] = useState(null);
  const [transitioningStatus, setTransitioningStatus] = useState(null);
  const [cancelConfirmOpen, setCancelConfirmOpen] = useState(false);
  const [cancelling, setCancelling] = useState(false);
  const [cancelError, setCancelError] = useState(null);
  const [paymentModalOpen, setPaymentModalOpen] = useState(false);

  useEffect(() => {
    setActionError(null);
    if (!open || !appointment) {
      setResolvedDoctor(null);
      setPaymentModalOpen(false);
      return;
    }

    const fromMap = doctorMap.get(appointment.doctor_id);
    if (fromMap) {
      setResolvedDoctor(fromMap);
      return;
    }

    // Preserve status/cancel inspection if the doctor profile was later deactivated
    let active = true;
    getDoctor(clinicId, appointment.doctor_id)
      .then((doc) => {
        if (active) setResolvedDoctor(doc);
      })
      .catch(() => {
        if (active) setResolvedDoctor(null);
      });
    return () => {
      active = false;
    };
  }, [open, appointment, clinicId, doctorMap]);

  if (!appointment) return null;

  const patient = patientMap.get(appointment.patient_id);
  const isTerminal = TERMINAL_STATUSES.has(appointment.status);
  const nextTransitions = STATUS_TRANSITIONS[appointment.status] || [];
  const canTransition = canTransitionAppointment(
    role,
    resolvedDoctor?.clinic_membership_id,
    membership?.id
  );
  const canEdit = canManageAppointments(role) && !isTerminal;
  const canCancel =
    canTransition && ["booked", "checked_in"].includes(appointment.status);
  const canCollectPayment =
    canManageAppointments(role) &&
    !["cancelled", "no_show"].includes(appointment.status) &&
    appointment.payment_status === "unpaid";

  const handleStatusChange = async (targetStatus) => {
    setActionError(null);
    setTransitioningStatus(targetStatus);
    try {
      const updated = await updateAppointmentStatus(
        clinicId,
        appointment.id,
        targetStatus
      );
      showToast(`Appointment status updated to ${targetStatus.replace("_", " ")}.`);
      onUpdated(updated);
    } catch (err) {
      setActionError(err?.message || "Failed to transition status.");
    } finally {
      setTransitioningStatus(null);
    }
  };

  const handleConfirmCancel = async () => {
    setCancelError(null);
    setCancelling(true);
    try {
      const updated = await cancelAppointment(clinicId, appointment.id);
      setCancelConfirmOpen(false);
      showToast("Appointment cancelled and time slot released.");
      onUpdated(updated);
    } catch (err) {
      setCancelError(err?.message || "Failed to cancel appointment.");
    } finally {
      setCancelling(false);
    }
  };

  return (
    <>
      <Modal
        open={open}
        onClose={onClose}
        title={`Appointment #${appointment.id}`}
        description={`${formatZonedDate(appointment.starts_at, clinicTimezone)} (${clinicTimezone})`}
        size="md"
        footer={
          <>
            {canEdit ? (
              <Button
                variant="secondary"
                onClick={() => {
                  onClose();
                  onOpenReschedule(appointment);
                }}
              >
                <Edit3 className="w-3.5 h-3.5" />
                Reschedule / edit
              </Button>
            ) : null}
            <Button onClick={onClose}>Close</Button>
          </>
        }
      >
        <div className="space-y-5">
          {actionError ? (
            <ErrorAlert
              message={actionError}
              onDismiss={() => setActionError(null)}
            />
          ) : null}

          <div className="flex flex-wrap items-center justify-between gap-2 bg-slate-50 border border-slate-200 rounded-md px-4 py-3">
            <div className="flex items-center gap-2.5">
              <Calendar className="w-4 h-4 text-teal-700" />
              <div className="text-sm font-medium text-slate-900 tabular-nums">
                {formatZonedTime(appointment.starts_at, clinicTimezone)} –{" "}
                {formatZonedTime(appointment.ends_at, clinicTimezone)}
              </div>
              {appointment.token_number != null ? (
                <span className="inline-flex items-center px-2 py-0.5 rounded bg-teal-700 text-white text-xs font-semibold tabular-nums">
                  Token #{appointment.token_number}
                </span>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <SourceBadge source={appointment.source} />
              <AppointmentStatusBadge status={appointment.status} />
            </div>
          </div>

          <dl className="grid grid-cols-1 sm:grid-cols-2 gap-4 text-sm">
            <div>
              <dt className="text-xs text-slate-500">Patient</dt>
              <dd className="font-medium text-slate-900 mt-0.5">
                {patient?.full_name ||
                  appointment.patient_name ||
                  `Patient #${appointment.patient_id}`}
              </dd>
              {patient?.phone || patient?.email ? (
                <dd className="text-xs text-slate-500">
                  {patient.phone || patient.email}
                </dd>
              ) : null}
            </div>
            <div>
              <dt className="text-xs text-slate-500">Doctor</dt>
              <dd className="font-medium text-slate-900 mt-0.5">
                {resolvedDoctor?.user?.full_name ||
                  appointment.doctor_name ||
                  `Doctor #${appointment.doctor_id}`}
              </dd>
              {resolvedDoctor ? (
                <dd className="text-xs text-slate-500">
                  {resolvedDoctor.specialty || "General"}
                  {!resolvedDoctor.is_active ? " · Inactive doctor" : ""}
                </dd>
              ) : null}
            </div>
            <div>
              <dt className="text-xs text-slate-500">Consultation fee</dt>
              <dd className="mt-0.5 flex items-center gap-2">
                <span className="font-semibold text-slate-900 tabular-nums">
                  ₹{Number(appointment.fee_amount ?? 0).toFixed(2)}
                </span>
                <PaymentStatusBadge
                  status={appointment.payment_status}
                  mode={appointment.payment_mode}
                />
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Visit reason / notes</dt>
              <dd className="text-slate-800 mt-0.5">
                {appointment.reason || "No notes recorded."}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Created at</dt>
              <dd className="text-xs text-slate-700 mt-0.5 tabular-nums">
                {formatZonedDateTime(appointment.created_at, clinicTimezone)}
              </dd>
            </div>
            <div>
              <dt className="text-xs text-slate-500">Last updated</dt>
              <dd className="text-xs text-slate-700 mt-0.5 tabular-nums">
                {formatZonedDateTime(appointment.updated_at, clinicTimezone)}
              </dd>
            </div>
          </dl>

          {(!isTerminal && (canTransition || canCollectPayment)) ||
          canCollectPayment ? (
            <div className="pt-4 border-t border-slate-200 space-y-3">
              <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">
                Workflow actions
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {canTransition
                  ? nextTransitions.map((item) => (
                      <Button
                        key={item.value}
                        variant="secondary"
                        size="sm"
                        loading={transitioningStatus === item.value}
                        disabled={transitioningStatus !== null}
                        onClick={() => handleStatusChange(item.value)}
                      >
                        {item.label}
                      </Button>
                    ))
                  : null}
                {canCollectPayment ? (
                  <Button
                    variant="secondary"
                    size="sm"
                    disabled={transitioningStatus !== null}
                    onClick={() => setPaymentModalOpen(true)}
                  >
                    <IndianRupee className="w-3.5 h-3.5" />
                    Collect fee
                  </Button>
                ) : null}
                {canCancel ? (
                  <Button
                    variant="dangerOutline"
                    size="sm"
                    disabled={transitioningStatus !== null}
                    onClick={() => {
                      setCancelError(null);
                      setCancelConfirmOpen(true);
                    }}
                  >
                    <XCircle className="w-3.5 h-3.5" />
                    Cancel appointment
                  </Button>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      </Modal>

      <PaymentCollectionModal
        open={paymentModalOpen}
        appointment={appointment}
        patientName={
          patient?.full_name ||
          appointment.patient_name ||
          `Patient #${appointment.patient_id}`
        }
        doctorName={
          resolvedDoctor?.user?.full_name ||
          appointment.doctor_name ||
          `Doctor #${appointment.doctor_id}`
        }
        onClose={() => setPaymentModalOpen(false)}
        onCollected={(updated) => {
          setPaymentModalOpen(false);
          onUpdated(updated);
        }}
      />

      <ConfirmDialog
        open={cancelConfirmOpen}
        onClose={() => setCancelConfirmOpen(false)}
        onConfirm={handleConfirmCancel}
        loading={cancelling}
        error={cancelError}
        title="Cancel appointment"
        confirmLabel="Yes, cancel appointment"
        message={`Cancel appointment #${appointment.id} at ${formatZonedTime(appointment.starts_at, clinicTimezone)}? The scheduled time slot will immediately be released for other bookings.`}
      />
    </>
  );
}
