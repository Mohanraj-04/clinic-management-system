import { CheckCircle2, IndianRupee, Play, UserCheck } from "lucide-react";
import {
  AppointmentStatusBadge,
  PaymentStatusBadge,
  SourceBadge,
} from "../ui/Badge";
import { Button } from "../ui/Button";
import { formatZonedTime } from "../../utils/datetime";

export function QueueRow({
  item,
  clinicTimezone,
  canTransition,
  canCollectPayment,
  busyActionId,
  onCheckIn,
  onStartConsultation,
  onComplete,
  onOpenPayment,
  onOpenDetails,
}) {
  const { appointment, patient } = item;
  const isBusy = busyActionId === appointment.id;
  const isClosed = ["cancelled", "no_show"].includes(appointment.status);

  return (
    <div className="px-4 py-3.5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 hover:bg-slate-50/70 transition-colors">
      <div className="flex items-start sm:items-center gap-3 min-w-0">
        <div
          className="w-11 h-11 rounded-md bg-teal-700 text-white flex flex-col items-center justify-center shrink-0 tabular-nums"
          aria-label={
            appointment.token_number != null
              ? `Token ${appointment.token_number}`
              : "No token"
          }
        >
          <span className="text-[9px] uppercase tracking-wider text-teal-100 leading-none">
            Token
          </span>
          <span className="text-sm font-bold leading-tight mt-0.5">
            {appointment.token_number != null
              ? `#${appointment.token_number}`
              : "—"}
          </span>
        </div>

        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-1.5">
            <p className="text-sm font-semibold text-slate-900 truncate">
              {patient.full_name}
            </p>
            <SourceBadge source={appointment.source} />
            <AppointmentStatusBadge status={appointment.status} />
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-slate-500 mt-1 tabular-nums">
            <span>
              {formatZonedTime(appointment.starts_at, clinicTimezone)} –{" "}
              {formatZonedTime(appointment.ends_at, clinicTimezone)}
            </span>
            {patient.phone ? <span>{patient.phone}</span> : null}
            {appointment.reason ? (
              <span className="truncate max-w-[220px]">{appointment.reason}</span>
            ) : null}
          </div>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-2 shrink-0">
        <div className="flex items-center gap-1.5 mr-1">
          <span className="text-xs font-semibold text-slate-800 tabular-nums">
            ₹{Number(appointment.fee_amount ?? 0).toFixed(2)}
          </span>
          <PaymentStatusBadge
            status={appointment.payment_status}
            mode={appointment.payment_mode}
          />
        </div>

        {canTransition && appointment.status === "booked" ? (
          <Button
            size="xs"
            variant="secondary"
            loading={isBusy}
            disabled={isBusy}
            onClick={() => onCheckIn(appointment)}
          >
            <UserCheck className="w-3.5 h-3.5" />
            Check In
          </Button>
        ) : null}

        {canTransition && appointment.status === "checked_in" ? (
          <Button
            size="xs"
            loading={isBusy}
            disabled={isBusy}
            onClick={() => onStartConsultation(appointment)}
          >
            <Play className="w-3.5 h-3.5" />
            Start Consult
          </Button>
        ) : null}

        {canTransition && appointment.status === "in_consultation" ? (
          <Button
            size="xs"
            loading={isBusy}
            disabled={isBusy}
            onClick={() => onComplete(appointment)}
          >
            <CheckCircle2 className="w-3.5 h-3.5" />
            Complete
          </Button>
        ) : null}

        {canCollectPayment &&
        !isClosed &&
        appointment.payment_status === "unpaid" ? (
          <Button
            size="xs"
            variant="secondary"
            disabled={isBusy}
            onClick={() => onOpenPayment(item)}
          >
            <IndianRupee className="w-3.5 h-3.5" />
            Collect Fee
          </Button>
        ) : null}

        <Button
          size="xs"
          variant="ghost"
          onClick={() => onOpenDetails(appointment)}
        >
          Details
        </Button>
      </div>
    </div>
  );
}
