import { useCallback, useEffect, useMemo, useState } from "react";
import { RefreshCw, Stethoscope, UserPlus } from "lucide-react";
import {
  checkInAppointment,
  completeAppointment,
  getTodayQueue,
  startConsultation,
} from "../../api/appointments";
import { listDoctors } from "../../api/doctors";
import { useClinic } from "../../context/ClinicContext";
import { useToast } from "../../context/ToastContext";
import { formatCalendarDate } from "../../utils/datetime";
import {
  canManageAppointments,
  canTransitionAppointment,
} from "../../utils/permissions";
import { AppointmentDetailModal } from "../appointments/AppointmentDetailModal";
import { AppointmentFormModal } from "../appointments/AppointmentFormModal";
import { Button } from "../ui/Button";
import { Card, CardHeader } from "../ui/Card";
import { EmptyState, ErrorAlert, LoadingState } from "../ui/Feedback";
import { PaymentCollectionModal } from "./PaymentCollectionModal";
import { QueueRow } from "./QueueRow";
import { WalkInQuickBookModal } from "./WalkInQuickBookModal";

const POLL_INTERVAL_MS = 12000;

export function QueueBoard() {
  const { clinicId, clinicTimezone, membership, role } = useClinic();
  const { showToast } = useToast();
  const isManagement = canManageAppointments(role);

  const [queueData, setQueueData] = useState(null);
  const [doctors, setDoctors] = useState([]);
  const [doctorFilter, setDoctorFilter] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState(null);
  const [busyActionId, setBusyActionId] = useState(null);

  const [walkInOpen, setWalkInOpen] = useState(false);
  const [paymentItem, setPaymentItem] = useState(null);
  const [selectedAppt, setSelectedAppt] = useState(null);
  const [rescheduleAppt, setRescheduleAppt] = useState(null);

  const anyModalOpen = Boolean(
    walkInOpen || paymentItem || selectedAppt || rescheduleAppt
  );

  const loadDirectory = useCallback(async () => {
    if (!clinicId) return;
    try {
      const docs = await listDoctors(clinicId);
      setDoctors(docs);
    } catch {
      // Directory is auxiliary; main queue load reports critical errors
    }
  }, [clinicId]);

  const loadQueue = useCallback(
    async ({ silent = false } = {}) => {
      if (!clinicId) return;
      if (!silent && !queueData) {
        setLoading(true);
      } else {
        setRefreshing(true);
      }
      setError(null);
      try {
        const res = await getTodayQueue(
          clinicId,
          doctorFilter ? { doctor_id: Number(doctorFilter) } : {}
        );
        setQueueData(res);
      } catch (err) {
        setError(err?.message || "Failed to load today's OPD queue.");
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [clinicId, doctorFilter]
  );

  useEffect(() => {
    loadDirectory();
  }, [loadDirectory]);

  useEffect(() => {
    loadQueue();
  }, [loadQueue]);

  useEffect(() => {
    if (!clinicId || anyModalOpen) return undefined;
    const timer = window.setInterval(() => {
      loadQueue({ silent: true });
    }, POLL_INTERVAL_MS);
    return () => window.clearInterval(timer);
  }, [clinicId, anyModalOpen, loadQueue]);

  const patientMap = useMemo(() => {
    const map = new Map();
    for (const group of queueData?.groups || []) {
      for (const item of group.items || []) {
        if (item.patient) {
          map.set(item.patient.id, item.patient);
        }
      }
    }
    return map;
  }, [queueData]);
  const doctorMap = useMemo(
    () => new Map(doctors.map((d) => [d.id, d])),
    [doctors]
  );

  const runQueueMutation = async (appointmentId, actionFn, successMsg) => {
    if (busyActionId) return;
    setBusyActionId(appointmentId);
    setError(null);
    try {
      await actionFn(clinicId, appointmentId);
      showToast(successMsg);
      await loadQueue({ silent: true });
    } catch (err) {
      setError(err?.message || "Could not update queue appointment.");
    } finally {
      setBusyActionId(null);
    }
  };

  const summary = queueData?.summary;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex flex-wrap items-center gap-3">
          <select
            aria-label="Filter queue by doctor"
            value={doctorFilter}
            onChange={(e) => setDoctorFilter(e.target.value)}
            className="h-9 px-3 text-sm bg-white border border-slate-200 rounded-md text-slate-800 focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
          >
            <option value="">All attending doctors</option>
            {doctors.map((d) => (
              <option key={d.id} value={d.id}>
                {d.user?.full_name || `Doctor #${d.id}`}
              </option>
            ))}
          </select>

          <span className="inline-flex items-center gap-1.5 text-xs text-slate-500">
            <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse" />
            Live auto-refresh (12s)
            {queueData?.service_date
              ? ` · ${formatCalendarDate(queueData.service_date)} (${clinicTimezone})`
              : ""}
          </span>
        </div>

        <div className="flex items-center gap-2">
          <Button
            variant="secondary"
            size="sm"
            loading={refreshing}
            onClick={() => loadQueue({ silent: true })}
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh
          </Button>
          {isManagement ? (
            <Button size="sm" onClick={() => setWalkInOpen(true)}>
              <UserPlus className="w-3.5 h-3.5" />
              Walk-In Patient
            </Button>
          ) : null}
        </div>
      </div>

      {error ? (
        <ErrorAlert message={error} onDismiss={() => setError(null)} />
      ) : null}

      {summary ? (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
          <Card className="p-3.5">
            <p className="text-[11px] font-medium text-slate-500">Booked</p>
            <p className="text-xl font-semibold text-slate-900 mt-1 tabular-nums">
              {summary.booked}
            </p>
          </Card>
          <Card className="p-3.5">
            <p className="text-[11px] font-medium text-slate-500">Checked In</p>
            <p className="text-xl font-semibold text-amber-700 mt-1 tabular-nums">
              {summary.checked_in}
            </p>
          </Card>
          <Card className="p-3.5">
            <p className="text-[11px] font-medium text-slate-500">
              In Consultation
            </p>
            <p className="text-xl font-semibold text-teal-700 mt-1 tabular-nums">
              {summary.in_consultation}
            </p>
          </Card>
          <Card className="p-3.5">
            <p className="text-[11px] font-medium text-slate-500">Completed</p>
            <p className="text-xl font-semibold text-emerald-700 mt-1 tabular-nums">
              {summary.completed}
            </p>
          </Card>
          <Card className="p-3.5">
            <p className="text-[11px] font-medium text-slate-500">Unpaid Fees</p>
            <p className="text-xl font-semibold text-slate-900 mt-1 tabular-nums">
              {summary.unpaid_count}
            </p>
          </Card>
          <Card className="p-3.5">
            <p className="text-[11px] font-medium text-slate-500">
              Collected Today
            </p>
            <p className="text-xl font-semibold text-emerald-700 mt-1 tabular-nums">
              ₹{Number(summary.collected_fee_total ?? 0).toFixed(2)}
            </p>
          </Card>
        </div>
      ) : null}

      {loading ? (
        <LoadingState label="Loading today's OPD queue..." />
      ) : !queueData || queueData.groups.length === 0 ? (
        <Card>
          <EmptyState
            icon={Stethoscope}
            title="No patients in today's OPD queue"
            description="Walk-in registrations, WhatsApp bookings, and dashboard appointments scheduled for today appear here in token order."
            action={
              isManagement ? (
                <Button size="sm" onClick={() => setWalkInOpen(true)}>
                  <UserPlus className="w-3.5 h-3.5" />
                  Book walk-in patient
                </Button>
              ) : null
            }
          />
        </Card>
      ) : (
        <div className="space-y-5">
          {queueData.groups.map((group) => {
            const fullDoctor = doctorMap.get(group.doctor.id);
            return (
              <Card key={group.doctor.id}>
                <CardHeader
                  title={group.doctor.full_name}
                  description={`${group.doctor.specialty || "General"} · ${group.items.length} ${group.items.length === 1 ? "patient" : "patients"}`}
                />
                <div className="divide-y divide-slate-200">
                  {group.items.map((item) => {
                    const canAct = canTransitionAppointment(
                      role,
                      fullDoctor?.clinic_membership_id,
                      membership?.id
                    );
                    return (
                      <QueueRow
                        key={item.appointment.id}
                        item={item}
                        clinicTimezone={clinicTimezone}
                        canTransition={canAct}
                        canCollectPayment={isManagement}
                        busyActionId={busyActionId}
                        onCheckIn={(appt) =>
                          runQueueMutation(
                            appt.id,
                            checkInAppointment,
                            "Patient checked in."
                          )
                        }
                        onStartConsultation={(appt) =>
                          runQueueMutation(
                            appt.id,
                            startConsultation,
                            "Consultation started."
                          )
                        }
                        onComplete={(appt) =>
                          runQueueMutation(
                            appt.id,
                            completeAppointment,
                            "Consultation marked completed."
                          )
                        }
                        onOpenPayment={(rowItem) => setPaymentItem(rowItem)}
                        onOpenDetails={(appt) => setSelectedAppt(appt)}
                      />
                    );
                  })}
                </div>
              </Card>
            );
          })}
        </div>
      )}

      <WalkInQuickBookModal
        open={walkInOpen}
        onClose={() => setWalkInOpen(false)}
        onBooked={() => {
          loadDirectory();
          loadQueue({ silent: true });
        }}
        doctors={doctors}
      />

      <PaymentCollectionModal
        open={Boolean(paymentItem)}
        queueItem={paymentItem}
        onClose={() => setPaymentItem(null)}
        onCollected={() => loadQueue({ silent: true })}
      />

      <AppointmentDetailModal
        open={Boolean(selectedAppt)}
        appointment={selectedAppt}
        onClose={() => setSelectedAppt(null)}
        onUpdated={(updated) => {
          setSelectedAppt(updated);
          loadQueue({ silent: true });
        }}
        onOpenReschedule={(appt) => setRescheduleAppt(appt)}
        patientMap={patientMap}
        doctorMap={doctorMap}
      />

      <AppointmentFormModal
        open={Boolean(rescheduleAppt)}
        initialAppointment={rescheduleAppt}
        onClose={() => setRescheduleAppt(null)}
        onSaved={() => loadQueue({ silent: true })}
        doctors={doctors}
      />
    </div>
  );
}
