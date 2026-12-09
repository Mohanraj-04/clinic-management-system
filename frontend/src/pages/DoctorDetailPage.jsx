import { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  ArrowLeft,
  CalendarOff,
  Clock,
  Copy,
  Plus,
  Save,
  Trash2,
} from "lucide-react";
import { listAppointments } from "../api/appointments";
import { getDoctor } from "../api/doctors";
import {
  createDoctorTimeOff,
  deleteDoctorTimeOff,
  getDoctorAvailability,
  getDoctorTimeOff,
  putDoctorAvailability,
} from "../api/schedules";
import { AppointmentStatusBadge, Badge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, CardHeader } from "../components/ui/Card";
import { ConfirmDialog } from "../components/ui/ConfirmDialog";
import {
  ErrorAlert,
  LoadingState,
  PageHeader,
} from "../components/ui/Feedback";
import { Input } from "../components/ui/FormFields";
import { useClinic } from "../context/ClinicContext";
import { useToast } from "../context/ToastContext";
import {
  WEEKDAYS,
  formatCalendarDate,
  formatTime24Short,
  formatZonedDateTime,
} from "../utils/datetime";
import { canEditDoctorSchedule } from "../utils/permissions";

function buildWeeklyGridState(entries) {
  const map = new Map();
  for (const day of WEEKDAYS) {
    map.set(day.value, []);
  }
  for (const entry of entries) {
    if (!entry.is_active) continue;
    const list = map.get(entry.day_of_week) || [];
    list.push({
      start_time: formatTime24Short(entry.start_time),
      end_time: formatTime24Short(entry.end_time),
    });
    map.set(entry.day_of_week, list);
  }
  return map;
}

export function DoctorDetailPage() {
  const { doctorId } = useParams();
  const { clinicId, clinicTimezone, membership, role } = useClinic();
  const { showToast } = useToast();

  const [doctor, setDoctor] = useState(null);
  const [weeklySchedule, setWeeklySchedule] = useState(() =>
    buildWeeklyGridState([])
  );
  const [timeOffList, setTimeOffList] = useState([]);
  const [appointments, setAppointments] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const [savingSchedule, setSavingSchedule] = useState(false);
  const [scheduleDirty, setScheduleDirty] = useState(false);
  const [scheduleError, setScheduleError] = useState(null);

  // Add Time Off form
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [timeOffReason, setTimeOffReason] = useState("");
  const [addingTimeOff, setAddingTimeOff] = useState(false);
  const [timeOffError, setTimeOffError] = useState(null);

  // Delete Time Off dialog
  const [deleteTarget, setDeleteTarget] = useState(null);
  const [deletingTimeOff, setDeletingTimeOff] = useState(false);
  const [deleteTimeOffError, setDeleteTimeOffError] = useState(null);

  const loadAll = useCallback(async () => {
    if (!clinicId || !doctorId) return;
    setLoading(true);
    setError(null);
    try {
      const [docData, availData, timeOffData, apptData] =
        await Promise.all([
          getDoctor(clinicId, doctorId),
          getDoctorAvailability(clinicId, doctorId),
          getDoctorTimeOff(clinicId, doctorId),
          listAppointments(clinicId, { doctor_id: Number(doctorId), limit: 25 }),
        ]);
      setDoctor(docData);
      setWeeklySchedule(buildWeeklyGridState(availData));
      setScheduleDirty(false);
      setTimeOffList(timeOffData);
      setAppointments(apptData.items || []);
    } catch (err) {
      setError(err?.message || "Failed to load doctor details and schedule.");
    } finally {
      setLoading(false);
    }
  }, [clinicId, doctorId]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  const canEdit =
    doctor &&
    canEditDoctorSchedule(role, doctor.clinic_membership_id, membership?.id);

  const addBlock = (dayValue) => {
    setScheduleDirty(true);
    setWeeklySchedule((prev) => {
      const next = new Map(prev);
      const current = next.get(dayValue) || [];
      const last = current[current.length - 1];
      const defaultStart = last ? "14:00" : "09:00";
      const defaultEnd = last ? "17:00" : "13:00";
      next.set(dayValue, [
        ...current,
        { start_time: defaultStart, end_time: defaultEnd },
      ]);
      return next;
    });
  };

  const updateBlock = (dayValue, index, field, value) => {
    setScheduleDirty(true);
    setWeeklySchedule((prev) => {
      const next = new Map(prev);
      const current = [...(next.get(dayValue) || [])];
      current[index] = { ...current[index], [field]: value };
      next.set(dayValue, current);
      return next;
    });
  };

  const removeBlock = (dayValue, index) => {
    setScheduleDirty(true);
    setWeeklySchedule((prev) => {
      const next = new Map(prev);
      const current = (next.get(dayValue) || []).filter(
        (_, idx) => idx !== index
      );
      next.set(dayValue, current);
      return next;
    });
  };

  const copyMondayToWeekdays = () => {
    setScheduleDirty(true);
    setWeeklySchedule((prev) => {
      const next = new Map(prev);
      const mondayBlocks = (prev.get(0) || []).map((b) => ({ ...b }));
      for (const dayIdx of [1, 2, 3, 4]) {
        next.set(
          dayIdx,
          mondayBlocks.map((b) => ({ ...b }))
        );
      }
      return next;
    });
  };

  const handleSaveAvailability = async () => {
    setScheduleError(null);
    const periods = [];

    for (const day of WEEKDAYS) {
      const blocks = weeklySchedule.get(day.value) || [];
      for (const block of blocks) {
        if (!block.start_time || !block.end_time) {
          setScheduleError(
            `${day.label}: both start and end times are required.`
          );
          return;
        }
        if (block.start_time >= block.end_time) {
          setScheduleError(
            `${day.label}: start time (${block.start_time}) must be before end time (${block.end_time}).`
          );
          return;
        }
      }

      const sorted = [...blocks].sort((a, b) =>
        a.start_time.localeCompare(b.start_time)
      );
      for (let i = 0; i < sorted.length - 1; i += 1) {
        if (sorted[i].end_time > sorted[i + 1].start_time) {
          setScheduleError(
            `${day.label}: working periods overlap (${sorted[i].start_time}–${sorted[i].end_time} and ${sorted[i + 1].start_time}–${sorted[i + 1].end_time}).`
          );
          return;
        }
      }

      for (const block of sorted) {
        const formatWithSeconds = (t) =>
          t.length === 5 ? `${t}:00` : t.slice(0, 8);
        periods.push({
          day_of_week: day.value,
          start_time: formatWithSeconds(block.start_time),
          end_time: formatWithSeconds(block.end_time),
          is_active: true,
        });
      }
    }

    setSavingSchedule(true);
    try {
      const saved = await putDoctorAvailability(clinicId, doctorId, periods);
      setWeeklySchedule(buildWeeklyGridState(saved));
      setScheduleDirty(false);
      showToast("Weekly availability saved.");
    } catch (err) {
      setScheduleError(err?.message || "Unable to save weekly availability.");
    } finally {
      setSavingSchedule(false);
    }
  };

  const handleCreateTimeOff = async (event) => {
    event.preventDefault();
    setTimeOffError(null);

    if (!startDate || !endDate) {
      setTimeOffError("Both start date and end date are required.");
      return;
    }
    if (startDate > endDate) {
      setTimeOffError("Start date must be on or before end date.");
      return;
    }

    setAddingTimeOff(true);
    try {
      await createDoctorTimeOff(clinicId, doctorId, {
        start_date: startDate,
        end_date: endDate,
        reason: timeOffReason.trim() || null,
      });
      setStartDate("");
      setEndDate("");
      setTimeOffReason("");
      const updated = await getDoctorTimeOff(clinicId, doctorId);
      setTimeOffList(updated);
      showToast("Time-off range added.");
    } catch (err) {
      setTimeOffError(err?.message || "Unable to add time-off entry.");
    } finally {
      setAddingTimeOff(false);
    }
  };

  const handleConfirmDeleteTimeOff = async () => {
    if (!deleteTarget) return;
    setDeleteTimeOffError(null);
    setDeletingTimeOff(true);
    try {
      await deleteDoctorTimeOff(clinicId, doctorId, deleteTarget.id);
      setDeleteTarget(null);
      const updated = await getDoctorTimeOff(clinicId, doctorId);
      setTimeOffList(updated);
      showToast("Time-off entry removed.");
    } catch (err) {
      setDeleteTimeOffError(err?.message || "Failed to remove time-off.");
    } finally {
      setDeletingTimeOff(false);
    }
  };

  if (loading) {
    return <LoadingState label="Loading doctor schedule..." />;
  }

  if (error || !doctor) {
    return (
      <div className="space-y-4">
        <Link
          to="/doctors"
          className="inline-flex items-center gap-1.5 text-sm text-slate-600 hover:text-slate-900"
        >
          <ArrowLeft className="w-4 h-4" />
          Back to doctors
        </Link>
        <ErrorAlert message={error || "Doctor not found."} />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <div className="space-y-3">
        <Link
          to="/doctors"
          className="inline-flex items-center gap-1.5 text-xs font-medium text-slate-500 hover:text-slate-900"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          Back to doctors
        </Link>

        <PageHeader
          title={doctor.user.full_name}
          subtitle={`${doctor.specialty || "General"} · ${doctor.consultation_duration_minutes} min consultations · Member #${doctor.clinic_membership_id}`}
          actions={
            <Badge variant={doctor.is_active ? "teal" : "neutral"}>
              {doctor.is_active ? "Active" : "Inactive"}
            </Badge>
          }
        />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Weekly Availability Editor */}
        <Card className="lg:col-span-7">
          <CardHeader
            title="Weekly working hours"
            description={`Recurring clinic-local wall-clock hours in ${clinicTimezone}.`}
            action={
              canEdit ? (
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="xs"
                    onClick={copyMondayToWeekdays}
                    title="Copy Monday blocks to Tuesday–Friday"
                  >
                    <Copy className="w-3 h-3" />
                    Copy Mon to Tue–Fri
                  </Button>
                  <Button
                    size="xs"
                    loading={savingSchedule}
                    onClick={handleSaveAvailability}
                  >
                    <Save className="w-3 h-3" />
                    {scheduleDirty ? "Save changes *" : "Save hours"}
                  </Button>
                </div>
              ) : null
            }
          />
          <div className="p-5 space-y-4">
            {scheduleError ? (
              <ErrorAlert
                message={scheduleError}
                onDismiss={() => setScheduleError(null)}
              />
            ) : null}

            <div className="divide-y divide-slate-200 border border-slate-200 rounded-md">
              {WEEKDAYS.map((day) => {
                const blocks = weeklySchedule.get(day.value) || [];
                return (
                  <div
                    key={day.value}
                    className="p-3.5 flex flex-col sm:flex-row sm:items-start gap-3"
                  >
                    <div className="w-28 shrink-0 pt-1">
                      <span className="text-sm font-medium text-slate-800">
                        {day.label}
                      </span>
                    </div>

                    <div className="flex-1 space-y-2">
                      {blocks.length === 0 ? (
                        <p className="text-xs text-slate-400 pt-1.5">
                          Unavailable / day off
                        </p>
                      ) : (
                        blocks.map((block, idx) => (
                          <div
                            key={`${day.value}-${idx}`}
                            className="flex flex-wrap items-center gap-2"
                          >
                            <input
                              type="time"
                              aria-label={`${day.label} start time ${idx + 1}`}
                              disabled={!canEdit}
                              value={block.start_time}
                              onChange={(e) =>
                                updateBlock(
                                  day.value,
                                  idx,
                                  "start_time",
                                  e.target.value
                                )
                              }
                              className="h-8 px-2 text-xs bg-white border border-slate-200 rounded-md tabular-nums focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700 disabled:bg-slate-50"
                            />
                            <span className="text-xs text-slate-400">to</span>
                            <input
                              type="time"
                              aria-label={`${day.label} end time ${idx + 1}`}
                              disabled={!canEdit}
                              value={block.end_time}
                              onChange={(e) =>
                                updateBlock(
                                  day.value,
                                  idx,
                                  "end_time",
                                  e.target.value
                                )
                              }
                              className="h-8 px-2 text-xs bg-white border border-slate-200 rounded-md tabular-nums focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700 disabled:bg-slate-50"
                            />
                            {canEdit ? (
                              <button
                                type="button"
                                onClick={() => removeBlock(day.value, idx)}
                                aria-label={`Remove ${day.label} slot ${idx + 1}`}
                                className="p-1 text-slate-400 hover:text-rose-600 rounded hover:bg-rose-50"
                              >
                                <Trash2 className="w-3.5 h-3.5" />
                              </button>
                            ) : null}
                          </div>
                        ))
                      )}
                    </div>

                    {canEdit ? (
                      <div className="shrink-0">
                        <Button
                          variant="ghost"
                          size="xs"
                          onClick={() => addBlock(day.value)}
                        >
                          <Plus className="w-3 h-3" />
                          Add shift
                        </Button>
                      </div>
                    ) : null}
                  </div>
                );
              })}
            </div>
          </div>
        </Card>

        {/* Time-Off & Upcoming Appointments */}
        <div className="lg:col-span-5 space-y-6">
          <Card>
            <CardHeader
              title="Time-off & leave dates"
              description={`Clinic-local calendar dates (${clinicTimezone}).`}
            />
            <div className="p-5 space-y-4">
              {canEdit ? (
                <form
                  onSubmit={handleCreateTimeOff}
                  noValidate
                  className="space-y-3 pb-4 border-b border-slate-200"
                >
                  {timeOffError ? (
                    <ErrorAlert
                      message={timeOffError}
                      onDismiss={() => setTimeOffError(null)}
                    />
                  ) : null}
                  <div className="grid grid-cols-2 gap-3">
                    <Input
                      label="Start date"
                      type="date"
                      required
                      value={startDate}
                      onChange={(e) => setStartDate(e.target.value)}
                    />
                    <Input
                      label="End date"
                      type="date"
                      required
                      value={endDate}
                      onChange={(e) => setEndDate(e.target.value)}
                    />
                  </div>
                  <Input
                    label="Reason (optional)"
                    placeholder="Conference, annual leave..."
                    value={timeOffReason}
                    onChange={(e) => setTimeOffReason(e.target.value)}
                  />
                  <Button
                    type="submit"
                    variant="secondary"
                    size="sm"
                    loading={addingTimeOff}
                  >
                    <Plus className="w-3.5 h-3.5" />
                    Add time-off
                  </Button>
                </form>
              ) : null}

              {timeOffList.length === 0 ? (
                <div className="py-6 text-center text-xs text-slate-500 flex flex-col items-center gap-1.5">
                  <CalendarOff className="w-4 h-4 text-slate-400" />
                  <span>No active time-off periods scheduled.</span>
                </div>
              ) : (
                <div className="divide-y divide-slate-200 border border-slate-200 rounded-md">
                  {timeOffList.map((entry) => (
                    <div
                      key={entry.id}
                      className="px-3.5 py-2.5 flex items-center justify-between gap-3"
                    >
                      <div className="min-w-0">
                        <p className="text-xs font-medium text-slate-900 tabular-nums">
                          {formatCalendarDate(entry.start_date)}
                          {entry.end_date !== entry.start_date
                            ? ` – ${formatCalendarDate(entry.end_date)}`
                            : ""}
                        </p>
                        <p className="text-xs text-slate-500 truncate">
                          {entry.reason || "No reason specified"}
                        </p>
                      </div>
                      {canEdit ? (
                        <button
                          type="button"
                          onClick={() => {
                            setDeleteTimeOffError(null);
                            setDeleteTarget(entry);
                          }}
                          aria-label={`Remove time-off ${entry.start_date}`}
                          className="p-1 text-slate-400 hover:text-rose-600 rounded hover:bg-rose-50"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      ) : null}
                    </div>
                  ))}
                </div>
              )}
            </div>
          </Card>

          <Card>
            <CardHeader
              title="Doctor appointments"
              description="Recent & upcoming bookings assigned to this doctor."
              action={
                <Link
                  to={`/appointments?doctor_id=${doctorId}`}
                  className="text-xs font-medium text-teal-700 hover:text-teal-800"
                >
                  View all
                </Link>
              }
            />
            {appointments.length === 0 ? (
              <div className="p-6 text-center text-xs text-slate-500 flex flex-col items-center gap-1.5">
                <Clock className="w-4 h-4 text-slate-400" />
                <span>No appointments assigned to this doctor yet.</span>
              </div>
            ) : (
              <div className="divide-y divide-slate-200">
                {appointments.slice(0, 6).map((appt) => (
                  <div
                    key={appt.id}
                    className="px-5 py-3 flex items-center justify-between gap-3 text-xs"
                  >
                    <div className="min-w-0">
                      <p className="font-medium text-slate-900 tabular-nums">
                        {formatZonedDateTime(appt.starts_at, clinicTimezone)}
                      </p>
                      <p className="text-slate-500 truncate">
                        {appt.patient_name || `Patient #${appt.patient_id}`}
                        {appt.reason ? ` · ${appt.reason}` : ""}
                      </p>
                    </div>
                    <AppointmentStatusBadge status={appt.status} />
                  </div>
                ))}
              </div>
            )}
          </Card>
        </div>
      </div>

      <ConfirmDialog
        open={Boolean(deleteTarget)}
        onClose={() => setDeleteTarget(null)}
        onConfirm={handleConfirmDeleteTimeOff}
        loading={deletingTimeOff}
        error={deleteTimeOffError}
        title="Remove time-off period"
        confirmLabel="Remove time-off"
        message={
          deleteTarget
            ? `Remove time-off from ${formatCalendarDate(deleteTarget.start_date)} to ${formatCalendarDate(deleteTarget.end_date)}?`
            : ""
        }
      />
    </div>
  );
}
