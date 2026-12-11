import { useEffect, useState } from "react";
import { IndianRupee } from "lucide-react";
import { collectAppointmentPayment } from "../../api/appointments";
import { Button } from "../ui/Button";
import { ErrorAlert } from "../ui/Feedback";
import { Input, Select } from "../ui/FormFields";
import { Modal } from "../ui/Modal";
import { useClinic } from "../../context/ClinicContext";
import { useToast } from "../../context/ToastContext";

export function PaymentCollectionModal({
  open,
  onClose,
  onCollected,
  queueItem = null,
  appointment: directAppointment = null,
  patientName = null,
  doctorName = null,
}) {
  const { clinicId } = useClinic();
  const { showToast } = useToast();

  const [feeAmount, setFeeAmount] = useState("500.00");
  const [paymentMode, setPaymentMode] = useState("upi");
  const [error, setError] = useState(null);
  const [saving, setSaving] = useState(false);

  const appointment = directAppointment || queueItem?.appointment;
  const resolvedPatientName =
    patientName ||
    queueItem?.patient?.full_name ||
    appointment?.patient_name ||
    "Patient";
  const resolvedDoctorName =
    doctorName ||
    queueItem?.doctor?.full_name ||
    appointment?.doctor_name ||
    (appointment ? `Doctor #${appointment.doctor_id}` : "Doctor");

  useEffect(() => {
    if (!open || !appointment) return;
    setError(null);
    setFeeAmount(
      appointment.fee_amount != null
        ? Number(appointment.fee_amount).toFixed(2)
        : "0.00"
    );
    setPaymentMode(
      appointment.payment_mode && appointment.payment_mode !== "none"
        ? appointment.payment_mode
        : "upi"
    );
  }, [open, appointment]);

  if (!appointment) return null;

  const handleSubmit = async (e) => {
    e.preventDefault();
    if (saving) return;
    setError(null);

    const trimmedFee = String(feeAmount ?? "").trim();
    const parsedFee = Number(trimmedFee);
    if (
      trimmedFee === "" ||
      !Number.isFinite(parsedFee) ||
      parsedFee < 0 ||
      parsedFee > 99999999.99
    ) {
      setError("Enter a valid fee amount between 0.00 and 99,999,999.99.");
      return;
    }

    setSaving(true);
    try {
      const updated = await collectAppointmentPayment(clinicId, appointment.id, {
        fee_amount: parsedFee.toFixed(2),
        payment_mode: paymentMode,
      });
      showToast(
        `Recorded ₹${Number(updated.fee_amount).toFixed(2)} via ${updated.payment_mode.toUpperCase()}.`
      );
      onCollected(updated);
      onClose();
    } catch (err) {
      setError(err?.message || "Failed to record payment.");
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
      title="Record Consultation Payment"
      description={
        appointment.token_number != null
          ? `Token #${appointment.token_number} · ${resolvedPatientName}`
          : resolvedPatientName
      }
      size="sm"
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={saving}>
            Cancel
          </Button>
          <Button type="submit" form="collect-payment-form" loading={saving}>
            <IndianRupee className="w-3.5 h-3.5" />
            Confirm payment
          </Button>
        </>
      }
    >
      <form
        id="collect-payment-form"
        onSubmit={handleSubmit}
        noValidate
        className="space-y-4"
      >
        {error ? (
          <ErrorAlert message={error} onDismiss={() => setError(null)} />
        ) : null}

        <div className="bg-slate-50 border border-slate-200 rounded-md px-3 py-2.5 text-xs text-slate-600">
          <p className="font-medium text-slate-900">
            {resolvedDoctorName}
          </p>
          <p className="mt-0.5">
            Records offline/front-desk payment collected in person (UPI, cash,
            or card terminal).
          </p>
        </div>

        <Input
          label="Fee amount (INR)"
          type="number"
          min="0"
          step="0.01"
          required
          value={feeAmount}
          onChange={(e) => setFeeAmount(e.target.value)}
        />

        <Select
          label="Payment mode"
          required
          value={paymentMode}
          onChange={(e) => setPaymentMode(e.target.value)}
        >
          <option value="upi">UPI</option>
          <option value="cash">Cash</option>
          <option value="card">Card</option>
        </Select>
      </form>
    </Modal>
  );
}
