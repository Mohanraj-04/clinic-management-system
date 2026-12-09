import { useEffect, useState } from "react";
import { UserPlus } from "lucide-react";
import { walkInAppointment } from "../../api/appointments";
import { searchPatients } from "../../api/patients";
import { Button } from "../ui/Button";
import { ErrorAlert } from "../ui/Feedback";
import { Input, Select, Textarea } from "../ui/FormFields";
import { Modal } from "../ui/Modal";
import { useClinic } from "../../context/ClinicContext";
import { useToast } from "../../context/ToastContext";
import {
  addMinutesToTimeString,
  getTodayInTimeZone,
  zonedLocalToIsoWithOffset,
} from "../../utils/datetime";

function getDefaultWalkInStartTime(timeZone) {
  try {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone,
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    }).formatToParts(new Date(Date.now() + 5 * 60 * 1000));
    const map = {};
    for (const part of parts) {
      if (part.type !== "literal") map[part.type] = part.value;
    }
    if (map.hour && map.minute) {
      const h = map.hour === "24" ? "00" : map.hour;
      return `${h}:${map.minute}`;
    }
  } catch {
    // Fallback below
  }
  return "10:00";
}

export function WalkInQuickBookModal({
  open,
  onClose,
  onBooked,
  patients = [],
  doctors = [],
}) {
  const { clinicId, clinicTimezone } = useClinic();
  const { showToast } = useToast();

  const [patientMode, setPatientMode] = useState("quick");
  const [patientId, setPatientId] = useState("");
  const [patientQuery, setPatientQuery] = useState("");
  const [searchedPatients, setSearchedPatients] = useState(patients);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [doctorId, setDoctorId] = useState("");
  const [dateStr, setDateStr] = useState("");
  const [startTime, setStartTime] = useState("10:00");
  const [endTime, setEndTime] = useState("10:30");
  const [reason, setReason] = useState("");
  const [feeAmount, setFeeAmount] = useState("500.00");
  const [collectNow, setCollectNow] = useState(false);
  const [paymentMode, setPaymentMode] = useState("upi");

  const [candidates, setCandidates] = useState([]);
  const [submitError, setSubmitError] = useState(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (!open) return;
    setSubmitError(null);
    setCandidates([]);
    const firstDoctor = doctors[0];
    const duration = firstDoctor?.consultation_duration_minutes || 30;
    const defaultStart = getDefaultWalkInStartTime(clinicTimezone);
    const computedEnd =
      addMinutesToTimeString(defaultStart, duration) || "23:45";

    setPatientMode("quick");
    setPatientQuery("");
    setSearchedPatients(patients);
    setPatientId(patients[0] ? String(patients[0].id) : "");
    setFullName("");
    setPhone("");
    setDoctorId(firstDoctor ? String(firstDoctor.id) : "");
    setDateStr(getTodayInTimeZone(clinicTimezone));
    setStartTime(defaultStart);
    setEndTime(computedEnd);
    setReason("Walk-in consultation");
    setFeeAmount("500.00");
    setCollectNow(false);
    setPaymentMode("upi");
    // Reset only when modal opens or timezone changes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, clinicTimezone]);

  useEffect(() => {
    if (!open || patientMode !== "existing" || !clinicId) return undefined;
    let active = true;
    const timer = window.setTimeout(async () => {
      try {
        const res = await searchPatients(clinicId, {
          q: patientQuery,
          limit: 25,
          offset: 0,
        });
        if (!active) return;
        const rows = Array.isArray(res?.items) ? res.items : [];
        setSearchedPatients(rows);
        if (!patientId && rows[0]) {
          setPatientId(String(rows[0].id));
        }
      } catch {
        // Keep current options on transient search error
      }
    }, 180);
    return () => {
      active = false;
      window.clearTimeout(timer);
    };
  }, [open, patientMode, patientQuery, clinicId, patientId]);

  const handleDoctorChange = (nextDoctorId) => {
    setDoctorId(nextDoctorId);
    const selected = doctors.find((d) => String(d.id) === String(nextDoctorId));
    if (selected && startTime) {
      const nextEnd = addMinutesToTimeString(
        startTime,
        selected.consultation_duration_minutes || 30
      );
      if (nextEnd) setEndTime(nextEnd);
    }
  };

  const handleStartTimeChange = (nextStart) => {
    setStartTime(nextStart);
    const selected = doctors.find((d) => String(d.id) === String(doctorId));
    const duration = selected?.consultation_duration_minutes || 30;
    const computed = addMinutesToTimeString(nextStart, duration);
    if (computed) setEndTime(computed);
  };

  const submitWalkIn = async ({
    overridePatientId = null,
    allowSharedPhoneCreate = false,
  } = {}) => {
    if (saving) return;
    setSubmitError(null);

    if (patientMode === "existing" && !patientId && !overridePatientId) {
      setSubmitError("Select an existing patient.");
      return;
    }
    if (patientMode === "quick" && !overridePatientId) {
      if (!fullName.trim()) {
        setSubmitError("Patient full name is required.");
        return;
      }
      if (!phone.trim() || phone.replace(/\D/g, "").length < 7) {
        setSubmitError("Enter a valid patient phone number (at least 7 digits).");
        return;
      }
    }
    if (!doctorId) {
      setSubmitError("Select an attending doctor.");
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
      setSubmitError("End time must be after start time.");
      return;
    }

    const parsedFee = Number(feeAmount || 0);
    if (Number.isNaN(parsedFee) || parsedFee < 0) {
      setSubmitError("Consultation fee must be 0.00 or higher.");
      return;
    }

    setSaving(true);
    try {
      const payload = {
        doctor_id: Number(doctorId),
        starts_at: startResolved.iso,
        ends_at: endResolved.iso,
        reason: reason.trim() || null,
        fee_amount: parsedFee.toFixed(2),
        payment_status: collectNow ? "paid" : "unpaid",
        payment_mode: collectNow ? paymentMode : "none",
        allow_shared_phone_create: allowSharedPhoneCreate,
      };
      if (overridePatientId) {
        payload.patient_id = Number(overridePatientId);
      } else if (patientMode === "existing") {
        payload.patient_id = Number(patientId);
      } else {
        payload.patient_full_name = fullName.trim();
        payload.patient_phone = phone.trim();
      }

      const created = await walkInAppointment(clinicId, payload);
      showToast(
        created.token_number != null
          ? `Walk-in booked with Token #${created.token_number}.`
          : "Walk-in appointment booked."
      );
      onBooked(created);
      onClose();
    } catch (err) {
      if (err?.status === 409 && Array.isArray(err?.candidates) && err.candidates.length > 0) {
        setCandidates(err.candidates);
      }
      setSubmitError(err?.message || "Failed to book walk-in appointment.");
    } finally {
      setSaving(false);
    }
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    await submitWalkIn();
  };

  return (
    <Modal
      open={open}
      onClose={() => {
        if (!saving) onClose();
      }}
      title="Quick Walk-In Registration & Token"
      description="Looks up existing patient by phone or creates a new clinic patient record, then assigns today's OPD token."
      size="md"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" form="walkin-form" loading={saving}>
            <UserPlus className="w-3.5 h-3.5" />
            Issue walk-in token
          </Button>
        </>
      }
    >
      <form
        id="walkin-form"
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

        {candidates.length > 0 ? (
          <div className="rounded-md border border-amber-300 bg-amber-50 p-3 space-y-2 text-xs">
            <p className="font-semibold text-amber-900">
              Matching patient records found on this phone:
            </p>
            <div className="space-y-1.5">
              {candidates.map((cand) => (
                <div
                  key={cand.id}
                  className="flex items-center justify-between gap-2 bg-white border border-amber-200 rounded px-2.5 py-1.5"
                >
                  <span className="font-medium text-slate-900">
                    {cand.full_name}
                    {cand.birth_year ? ` (b. ${cand.birth_year})` : ""}
                  </span>
                  <Button
                    type="button"
                    size="xs"
                    variant="secondary"
                    disabled={saving}
                    onClick={() => submitWalkIn({ overridePatientId: cand.id })}
                  >
                    Book for {cand.full_name}
                  </Button>
                </div>
              ))}
            </div>
            {patientMode === "quick" && fullName.trim() ? (
              <div className="pt-1 border-t border-amber-200 flex items-center justify-between gap-2">
                <span className="text-amber-900">
                  Or create a separate family record for &ldquo;{fullName.trim()}
                  &rdquo;:
                </span>
                <Button
                  type="button"
                  size="xs"
                  disabled={saving}
                  onClick={() =>
                    submitWalkIn({ allowSharedPhoneCreate: true })
                  }
                >
                  Create family member
                </Button>
              </div>
            ) : null}
          </div>
        ) : null}

        <div className="flex items-center gap-2 bg-slate-100 p-1 rounded-md text-xs font-medium">
          <button
            type="button"
            onClick={() => setPatientMode("quick")}
            className={`flex-1 py-1.5 px-3 rounded transition-colors ${
              patientMode === "quick"
                ? "bg-white text-slate-900 shadow-sm"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            New / Phone lookup
          </button>
          <button
            type="button"
            onClick={() => setPatientMode("existing")}
            className={`flex-1 py-1.5 px-3 rounded transition-colors ${
              patientMode === "existing"
                ? "bg-white text-slate-900 shadow-sm"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            Existing patient list
          </button>
        </div>

        {patientMode === "quick" ? (
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Input
              label="Patient full name"
              required
              placeholder="e.g. Rohan Mehta"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
            <Input
              label="Phone number"
              required
              placeholder="+91 98765 43210"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
            />
          </div>
        ) : (
          <div className="space-y-2">
            <Input
              label="Search existing patient"
              placeholder="Search name, phone, or email..."
              value={patientQuery}
              onChange={(e) => setPatientQuery(e.target.value)}
            />
            <Select
              label="Existing patient"
              required
              value={patientId}
              onChange={(e) => setPatientId(e.target.value)}
            >
              {searchedPatients.length === 0 ? (
                <option value="">No matching active patients</option>
              ) : (
                searchedPatients.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.full_name}
                    {p.phone ? ` · ${p.phone}` : ""}
                  </option>
                ))
              )}
            </Select>
          </div>
        )}

        <Select
          label="Attending doctor"
          required
          value={doctorId}
          onChange={(e) => handleDoctorChange(e.target.value)}
        >
          {doctors.length === 0 ? (
            <option value="">No active doctors</option>
          ) : (
            doctors.map((d) => (
              <option key={d.id} value={d.id}>
                {d.user?.full_name || `Doctor #${d.id}`}
                {d.specialty ? ` · ${d.specialty}` : ""}
              </option>
            ))
          )}
        </Select>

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
            onChange={(e) => setEndTime(e.target.value)}
          />
        </div>

        <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 items-end">
          <Input
            label="Consultation fee (INR)"
            type="number"
            min="0"
            step="0.01"
            value={feeAmount}
            onChange={(e) => setFeeAmount(e.target.value)}
          />
          <label className="flex items-center gap-2 h-9 px-3 border border-slate-200 rounded-md bg-slate-50 cursor-pointer text-xs font-medium text-slate-700">
            <input
              type="checkbox"
              checked={collectNow}
              onChange={(e) => setCollectNow(e.target.checked)}
              className="rounded border-slate-300 text-teal-700 focus:ring-teal-600"
            />
            Mark fee paid upfront
          </label>
        </div>

        {collectNow ? (
          <Select
            label="Payment mode received"
            value={paymentMode}
            onChange={(e) => setPaymentMode(e.target.value)}
          >
            <option value="upi">UPI</option>
            <option value="cash">Cash</option>
            <option value="card">Card</option>
          </Select>
        ) : null}

        <Textarea
          label="Chief complaint / reason (optional)"
          rows={2}
          value={reason}
          onChange={(e) => setReason(e.target.value)}
        />
      </form>
    </Modal>
  );
}
