const BADGE_VARIANTS = {
  neutral: "bg-slate-100 text-slate-700 border-slate-200",
  teal: "bg-teal-50 text-teal-800 border-teal-200",
  sky: "bg-sky-50 text-sky-800 border-sky-200",
  amber: "bg-amber-50 text-amber-800 border-amber-200",
  emerald: "bg-emerald-50 text-emerald-800 border-emerald-200",
  rose: "bg-rose-50 text-rose-800 border-rose-200",
};

export function Badge({ children, variant = "neutral", className = "" }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 text-xs font-medium rounded border whitespace-nowrap ${
        BADGE_VARIANTS[variant] || BADGE_VARIANTS.neutral
      } ${className}`}
    >
      {children}
    </span>
  );
}

const APPOINTMENT_STATUS_CONFIG = {
  scheduled: { label: "Scheduled", variant: "sky" },
  confirmed: { label: "Confirmed", variant: "teal" },
  checked_in: { label: "Checked In", variant: "amber" },
  completed: { label: "Completed", variant: "emerald" },
  cancelled: { label: "Cancelled", variant: "neutral" },
  no_show: { label: "No Show", variant: "rose" },
};

export function AppointmentStatusBadge({ status }) {
  const cfg = APPOINTMENT_STATUS_CONFIG[status] || {
    label: status || "Unknown",
    variant: "neutral",
  };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}

const ROLE_CONFIG = {
  owner: { label: "Owner", variant: "teal" },
  admin: { label: "Admin", variant: "sky" },
  doctor: { label: "Doctor", variant: "emerald" },
  receptionist: { label: "Receptionist", variant: "neutral" },
};

export function RoleBadge({ role }) {
  const cfg = ROLE_CONFIG[role] || {
    label: role || "Member",
    variant: "neutral",
  };
  return <Badge variant={cfg.variant}>{cfg.label}</Badge>;
}
