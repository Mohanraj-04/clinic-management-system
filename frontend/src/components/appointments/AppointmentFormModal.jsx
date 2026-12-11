import { useEffect, useMemo, useState } from "react";
import { CalendarClock, Info } from "lucide-react";
import { createAppointment, updateAppointment } from "../../api/appointments";
import { searchPatients } from "../../api/patients";
import { getDoctorAvailability, getDoctorTimeOff } from "../../api/schedules";
import { Button } from "../ui/Button";
import { ErrorAlert } from "../ui/Feedback";
import { Input, Select, Textarea } from "../ui/FormFields";
import { Modal } from "../ui/Modal";
import { useClinic } from "../../context/ClinicContext";
import { useToast } from "../../context/ToastContext";
import {
  addMinutesToTimeString,
  formatCalendarDate,
  formatTime24Short,
  getTodayInTimeZone,
  getWeekdayLabel,
  isoToZonedDateAndTime,
  zonedLocalToIsoWithOffset,
} from "../../utils/datetime";

export function AppointmentFormModal({
  open,
  onClose,
  onSaved,
  patients = [],
  doctors = [],
  initialAppointment = null,
}) {
  const { clinicId, clinicTimezone } = useClinic();
  const { showToast } = useToast();
  const isEditing = Boolean(initialAppointment);

  const [patientId, setPatientId] = useState("");
  const [patientQuery, setPatientQuery] = useState("");
  const [searchedPatients, setSearchedPatients] = useState(patients);
  const [doctorId, setDoctorId] = useState("");
  const [dateStr, setDateStr] = useState("");
  const [startTime, setStartTime] = useState("10:00");
  const [endTime, setEndTime] = useState("10:30");
  const [endTouched, setEndTouched] = useState(false);
  const [reason, setReason] = useState("");
  const [feeAmount, setFeeAmount] = useState("0.00");

  const [scheduleHint, setScheduleHint] = useState({
    loading: false,
    error: null,
    availability: [],
    timeOff: [],
  });
  const [submitError, setSubmitError] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setSubmitError(null);

    if (initialAppointment) {
      const startParts = isoToZonedDateAndTime(
        initialAppointment.starts_at,
        clinicTimezone
      );
      const endParts = isoToZonedDateAndTime(
        initialAppointment.ends_at,
        clinicTimezone
      );
      setPatientId(String(initialAppointment.patient_id));
      setDoctorId(String(initialAppointment.doctor_id));
      setDateStr(startParts.date || getTodayInTimeZone(clinicTimezone));
      setStartTime(startParts.time || "10:00");
      setEndTime(endParts.time || "10:30");
      setEndTouched(true);
      setReason(initialAppointment.reason || "");
    } else {
      const firstDoctor = doctors[0];
      const defaultDuration =
        firstDoctor?.consultation_duration_minutes || 30;
      setPatientQuery("");
      setSearchedPatients(patients);
      setPatientId(patients[0] ? String(patients[0].id) : "");
      setDoctorId(firstDoctor ? String(firstDoctor.id) : "");
      setDateStr(getTodayInTimeZone(clinicTimezone));
      setStartTime("10:00");
      setEndTime(addMinutesToTimeString("10:00", defaultDuration) || "10:30");
      setEndTouched(false);
      setReason("");
      setFeeAmount("0.00");
    }
    // Only reset form fields when modal opens or switches target appointment
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, initialAppointment?.id, clinicTimezone]);

  useEffect(() => {
    if (!open || isEditing || !clinicId) return undefined;
    let active = true;
    const timer = setTimeout(() => {
      searchPatients(clinicId, {
        q: patientQuery.trim() || undefined,
        limit: 25,
      })
        .then((res) => {
          if (!active) return;
          const items = res?.items || [];
          setSearchedPatients(items);
          if (items.length > 0 && !items.some((p) => String(p.id) === String(patientId))) {
            setPatientId(String(items[0].id));
          }
        })
        .catch(() => {
          if (active) setSearchedPatients(patients);
        });
    }, patientQuery.trim() ? 200 : 0);

    return () => {
      active = false;
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, isEditing, clinicId, patientQuery]);

  useEffect(() => {
    if (!open || isEditing) return;
    if (!patientId && searchedPatients[0]) {
      setPatientId(String(searchedPatients[0].id));
    }
    if (!doctorId && doctors[0]) {
      setDoctorId(String(doctors[0].id));
      if (!endTouched && startTime) {
        const computed = addMinutesToTimeString(
          startTime,
          doctors[0].consultation_duration_minutes || 30
        );
        if (computed) setEndTime(computed);
      }
    }
  }, [open, isEditing, patientId, doctorId, searchedPatients, doctors, endTouched, startTime]);

  const selectedDoctor = useMemo(
    () => doctors.find((d) => String(d.id) === String(doctorId)) || null,
    [doctors, doctorId]
  );

  // Load selected doctor's availability & time-off hints
  useEffect(() => {
    if (!open || !clinicId || !doctorId) {
      setScheduleHint({
        loading: false,
        error: null,
        availability: [],
        timeOff: [],
      });
      return;
    }
    let active = true;
    setScheduleHint((prev) => ({ ...prev, loading: true, error: null }));
    Promise.all([
      getDoctorAvailability(clinicId, Number(doctorId)),
      getDoctorTimeOff(clinicId, Number(doctorId)),
    ])
      .then(([availability, timeOff]) => {
        if (active) {
          setScheduleHint({
            loading: false,
            error: null,
            availability: availability.filter((a) => a.is_active),
            timeOff: timeOff.filter((t) => t.is_active),
          });
        }
      })
      .catch((err) => {
        if (active) {
          setScheduleHint({
            loading: false,
            error:
              err?.message || "Unable to load this doctor's working hours.",
            availability: [],
            timeOff: [],
          });
        }
      });
    return () => {
      active = false;
    };
  }, [open, clinicId, doctorId]);

  const handleStartTimeChange = (value) => {
    setStartTime(value);
    if (!endTouched && value) {
      const duration = selectedDoctor?.consultation_duration_minutes || 30;
      const computedEnd = addMinutesToTimeString(value, duration);
      if (computedEnd) {
        setEndTime(computedEnd);
      } else {
        setEndTime("");
        setSubmitError(
          "Selected start time plus consultation duration crosses midnight."
        );
      }
    }
  };

  const handleDoctorChange = (value) => {
    setDoctorId(value);
    if (!endTouched && startTime) {
      const doc = doctors.find((d) => String(d.id) === String(value));
      const duration = doc?.consultation_duration_minutes || 30;
      const computedEnd = addMinutesToTimeString(startTime, duration);
      if (computedEnd) {
        setEndTime(computedEnd);
      } else {
        setEndTime("");
      }
    }
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    setSubmitError(null);

    if (!isEditing && !patientId) {
      setSubmitError("Select an active patient.");
      return;
    }
    if (!doctorId) {
      setSubmitError("Select an active doctor.");
      return;
    }
    if (!dateStr || !startTime || !endTime) {
      setSubmitError("Date, start time, and end time are required.");
      return;
    }

    const startResolved = zonedLocalToIsoWithOffset(
      dateStr,
      startTime,
      clinicTimezone
    );
    if (!startResolved.valid) {
      setSubmitError(startResolved.error);
      return;
    }

    const endResolved = zonedLocalToIsoWithOffset(
      dateStr,
      endTime,
      clinicTimezone
    );
    if (!endResolved.valid) {
      setSubmitError(endResolved.error);
      return;
    }

    if (startResolved.utcDate >= endResolved.utcDate) {
      setSubmitError("Start time must be strictly before end time.");
      return;
    }

    if (reason.trim().length > 500) {
      setSubmitError("Reason must be 500 characters or fewer.");
      return;
    }

    setSaving(true);
    try {
      let saved;
      if (isEditing) {
        const initialStart = isoToZonedDateAndTime(
          initialAppointment.starts_at,
          clinicTimezone
        );
        const initialEnd = isoToZonedDateAndTime(
          initialAppointment.ends_at,
          clinicTimezone
        );
        const patchPayload = {};
        if (Number(doctorId) !== initialAppointment.doctor_id) {
          patchPayload.doctor_id = Number(doctorId);
        }
        const timeChanged =
          dateStr !== initialStart.date ||
          startTime !== initialStart.time ||
          endTime !== initialEnd.time;
        if (timeChanged) {
          patchPayload.starts_at = startResolved.iso;
          patchPayload.ends_at = endResolved.iso;
        }
        if (
          (patchPayload.doctor_id !== undefined || timeChanged) &&
          startResolved.utcDate <= new Date()
        ) {
          setSubmitError("Rescheduled appointment start time must be in the future.");
          setSaving(false);
          return;
        }
        const normalizedReason = reason.trim() || null;
        if (normalizedReason !== (initialAppointment.reason || null)) {
          patchPayload.reason = normalizedReason;
        }
        if (Object.keys(patchPayload).length === 0) {
          showToast("No changes to save.");
          onClose();
          setSaving(false);
          return;
        }
        saved = await updateAppointment(
          clinicId,
          initialAppointment.id,
          patchPayload
        );
        showToast("Appointment updated.");
      } else {
        if (startResolved.utcDate <= new Date()) {
          setSubmitError("Appointment start time must be in the future.");
          setSaving(false);
          return;
        }
        const numericFee = Number(feeAmount || 0);
        if (
          !Number.isFinite(numericFee) ||
          numericFee < 0 ||
          numericFee > 99999999.99
        ) {
          setSubmitError(
            "Consultation fee must be between 0.00 and 99,999,999.99."
          );
          setSaving(false);
          return;
        }
        saved = await createAppointment(clinicId, {
          patient_id: Number(patientId),
          doctor_id: Number(doctorId),
          starts_at: startResolved.iso,
          ends_at: endResolved.iso,
          reason: reason.trim() || null,
          fee_amount: numericFee.toFixed(2),
        });
        showToast("Appointment scheduled.");
      }
      onSaved(saved);
      onClose();
    } catch (err) {
      setSubmitError(err?.message || "Unable to save appointment.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!saving) onClose();
      }}
      title={isEditing ? "Reschedule or edit appointment" : "Book appointment"}
      description={`All appointment times are entered in clinic timezone (${clinicTimezone}).`}
      size="md"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" form="appointment-form" loading={saving}>
            {isEditing ? "Save changes" : "Confirm booking"}
          </Button>
        </>
      }
    >
      <form
        id="appointment-form"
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

        {!isEditing ? (
          <div className="space-y-2">
            <Input
              label="Search patient"
              placeholder="Search name, phone, or email..."
              value={patientQuery}
              onChange={(e) => setPatientQuery(e.target.value)}
            />
            <Select
              label="Patient"
              required
              value={patientId}
              onChange={(e) => setPatientId(e.target.value)}
              hint={
                searchedPatients.length === 0
                  ? "No matching active patients found."
                  : "Showing up to 25 matching patients; refine search above to narrow results."
              }
            >
              {searchedPatients.length === 0 ? (
                <option value="">No active patients</option>
              ) : (
                searchedPatients.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.full_name}
                    {p.phone ? ` · ${p.phone}` : ""} (#{p.id})
                  </option>
                ))
              )}
            </Select>
          </div>
        ) : null}

        <Select
          label="Doctor"
          required
          value={doctorId}
          onChange={(e) => handleDoctorChange(e.target.value)}
          hint={
            doctors.length === 0
              ? "No active doctor profiles found."
              : undefined
          }
        >
          {isEditing &&
          initialAppointment?.doctor_id &&
          !doctors.some((d) => d.id === initialAppointment.doctor_id) ? (
            <option value={initialAppointment.doctor_id}>
              Doctor #{initialAppointment.doctor_id} (inactive)
            </option>
          ) : null}
          {doctors.length === 0 && !isEditing ? (
            <option value="">No active doctors</option>
          ) : (
            doctors.map((d) => (
              <option key={d.id} value={d.id}>
                {d.user.full_name}
                {d.specialty ? ` — ${d.specialty}` : ""} (
                {d.consultation_duration_minutes} min)
              </option>
            ))
          )}
        </Select>

        {doctorId ? (
          <div className="bg-slate-50 border border-slate-200 rounded-md p-3 text-xs space-y-1.5">
            <div className="flex items-center gap-1.5 font-medium text-slate-700">
              <CalendarClock className="w-3.5 h-3.5 text-teal-700" />
              <span>Doctor weekly hours ({clinicTimezone})</span>
            </div>
            {scheduleHint.loading ? (
              <p className="text-slate-500">Checking availability...</p>
            ) : scheduleHint.error ? (
              <p className="text-rose-700">{scheduleHint.error}</p>
            ) : scheduleHint.availability.length === 0 ? (
              <p className="text-amber-700">
                No recurring weekly working hours configured for this doctor yet.
              </p>
            ) : (
              <div className="flex flex-wrap gap-1.5 pt-0.5">
                {scheduleHint.availability.map((slot) => (
                  <span
                    key={slot.id}
                    className="px-2 py-0.5 bg-white border border-slate-200 rounded text-slate-700 tabular-nums"
                  >
                    {getWeekdayLabel(slot.day_of_week, { short: true })}{" "}
                    {formatTime24Short(slot.start_time)}–
                    {formatTime24Short(slot.end_time)}
                  </span>
                ))}
              </div>
            )}
            {scheduleHint.timeOff.length > 0 ? (
              <p className="text-slate-500 pt-1">
                Scheduled time-off:{" "}
                {scheduleHint.timeOff
                  .map(
                    (t) =>
                      `${formatCalendarDate(t.start_date)}${
                        t.end_date !== t.start_date
                          ? `–${formatCalendarDate(t.end_date)}`
                          : ""
                      }`
                  )
                  .join(", ")}
              </p>
            ) : null}
          </div>
        ) : null}

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-3">
          <Input
            label={`Date (${clinicTimezone})`}
            type="date"
            required
            value={dateStr}
            onChange={(e) => setDateStr(e.target.value)}
          />
          <Input
            label="Start time"
            type="time"
            required
            value={startTime}
            onChange={(e) => handleStartTimeChange(e.target.value)}
          />
          <Input
            label="End time"
            type="time"
            required
            value={endTime}
            onChange={(e) => {
              setEndTouched(true);
              setEndTime(e.target.value);
            }}
          />
        </div>

        {!isEditing ? (
          <Input
            label="Consultation fee (INR)"
            type="number"
            min="0"
            step="0.01"
            value={feeAmount}
            onChange={(e) => setFeeAmount(e.target.value)}
            hint="Defaults to ₹0.00; payment can be collected from Appointment details or the OPD Queue board."
          />
        ) : null}

        <Textarea
          label="Visit reason / notes (optional)"
          rows={2}
          placeholder="Annual checkup, follow-up consultation..."
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />

        <div className="flex items-start gap-2 text-xs text-slate-500">
          <Info className="w-3.5 h-3.5 text-slate-400 shrink-0 mt-0.5" />
          <span>
            Scheduling conflicts, time-off overlaps, and cross-midnight rules
            are enforced by the server.
          </span>
        </div>
      </form>
    </Modal>
  );
}
