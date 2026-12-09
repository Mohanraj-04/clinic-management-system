import { useCallback, useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import {
  Calendar,
  ChevronLeft,
  ChevronRight,
  Plus,
  RotateCcw,
} from "lucide-react";
import { listAppointments } from "../api/appointments";
import { listDoctors } from "../api/doctors";
import { searchPatients } from "../api/patients";
import { AppointmentDetailModal } from "../components/appointments/AppointmentDetailModal";
import { AppointmentFormModal } from "../components/appointments/AppointmentFormModal";
import {
  AppointmentStatusBadge,
  PaymentStatusBadge,
  SourceBadge,
} from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card } from "../components/ui/Card";
import {
  EmptyState,
  ErrorAlert,
  LoadingState,
  PageHeader,
} from "../components/ui/Feedback";
import { useClinic } from "../context/ClinicContext";
import {
  formatZonedDate,
  formatZonedTime,
  getTodayInTimeZone,
} from "../utils/datetime";
import { canManageAppointments } from "../utils/permissions";

const PAGE_LIMIT = 20;

const STATUS_OPTIONS = [
  { value: "", label: "All statuses" },
  { value: "booked", label: "Booked" },
  { value: "checked_in", label: "Checked In" },
  { value: "in_consultation", label: "In Consultation" },
  { value: "completed", label: "Completed" },
  { value: "cancelled", label: "Cancelled" },
  { value: "no_show", label: "No Show" },
];

export function AppointmentsPage() {
  const { clinicId, clinicTimezone, role } = useClinic();
  const [searchParams, setSearchParams] = useSearchParams();
  const canBook = canManageAppointments(role);

  const [dateFilter, setDateFilter] = useState(
    () => searchParams.get("date") || ""
  );
  const [doctorFilter, setDoctorFilter] = useState("");
  const [patientFilter, setPatientFilter] = useState("");
  const [patientFilterQuery, setPatientFilterQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [offset, setOffset] = useState(0);

  const [appointments, setAppointments] = useState([]);
  const [total, setTotal] = useState(0);
  const [patients, setPatients] = useState([]);
  const [doctors, setDoctors] = useState([]);
  const [directoryReady, setDirectoryReady] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  // Modals
  const [formOpen, setFormOpen] = useState(false);
  const [editingAppt, setEditingAppt] = useState(null);
  const [selectedAppt, setSelectedAppt] = useState(null);

  useEffect(() => {
    if (directoryReady && searchParams.get("new") === "1" && canBook) {
      setEditingAppt(null);
      setFormOpen(true);
      const nextParams = new URLSearchParams(searchParams);
      nextParams.delete("new");
      setSearchParams(nextParams, { replace: true });
    }
  }, [directoryReady, searchParams, setSearchParams, canBook]);

  const loadDirectory = useCallback(async () => {
    if (!clinicId) return;
    setDirectoryReady(false);
    try {
      const [patientsRes, doctorsData] = await Promise.all([
        searchPatients(clinicId, { limit: 25 }),
        listDoctors(clinicId),
      ]);
      setPatients(patientsRes?.items || []);
      setDoctors(doctorsData);
    } catch (err) {
      setError((prev) => prev || err?.message || "Failed to load patient and doctor directory.");
    } finally {
      setDirectoryReady(true);
    }
  }, [clinicId]);

  const loadAppointments = useCallback(async () => {
    if (!clinicId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await listAppointments(clinicId, {
        date: dateFilter || undefined,
        doctor_id: doctorFilter ? Number(doctorFilter) : undefined,
        patient_id: patientFilter ? Number(patientFilter) : undefined,
        status: statusFilter || undefined,
        limit: PAGE_LIMIT,
        offset,
      });
      setAppointments(data.items || []);
      setTotal(data.total || 0);
    } catch (err) {
      setError(err?.message || "Failed to load appointments.");
    } finally {
      setLoading(false);
    }
  }, [clinicId, dateFilter, doctorFilter, patientFilter, statusFilter, offset]);

  useEffect(() => {
    loadDirectory();
  }, [loadDirectory]);

  useEffect(() => {
    if (!clinicId || !patientFilterQuery.trim()) return undefined;
    let active = true;
    const timer = setTimeout(() => {
      searchPatients(clinicId, {
        q: patientFilterQuery.trim(),
        limit: 25,
      })
        .then((res) => {
          if (active) setPatients(res?.items || []);
        })
        .catch(() => {});
    }, 200);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [clinicId, patientFilterQuery]);

  useEffect(() => {
    loadAppointments();
  }, [loadAppointments]);

  const patientMap = useMemo(
    () => new Map(patients.map((p) => [p.id, p])),
    [patients]
  );
  const doctorMap = useMemo(
    () => new Map(doctors.map((d) => [d.id, d])),
    [doctors]
  );

  const resetFilters = () => {
    setDateFilter("");
    setDoctorFilter("");
    setPatientFilter("");
    setStatusFilter("");
    setOffset(0);
  };

  const hasFilters = Boolean(
    dateFilter || doctorFilter || patientFilter || statusFilter
  );

  const todayInClinic = getTodayInTimeZone(clinicTimezone);
  const startRow = total === 0 ? 0 : offset + 1;
  const endRow = Math.min(offset + appointments.length, total);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Appointments"
        subtitle={`Clinic-local schedule and booking management (${clinicTimezone}).`}
        actions={
          canBook ? (
            <Button
              size="sm"
              disabled={!directoryReady}
              onClick={() => {
                setEditingAppt(null);
                setFormOpen(true);
              }}
            >
              <Plus className="w-3.5 h-3.5" />
              Book appointment
            </Button>
          ) : null
        }
      />

      {error ? (
        <ErrorAlert message={error} onDismiss={() => setError(null)} />
      ) : null}

      <Card>
        {/* Filter Bar */}
        <div className="p-4 border-b border-slate-200 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3 items-end">
          <div className="space-y-1">
            <div className="flex items-center justify-between">
              <label
                htmlFor="filter-appt-date"
                className="text-xs font-medium text-slate-700"
              >
                Date ({clinicTimezone})
              </label>
              <button
                type="button"
                onClick={() => {
                  setDateFilter(todayInClinic);
                  setOffset(0);
                }}
                className="text-[11px] font-medium text-teal-700 hover:text-teal-800"
              >
                Today
              </button>
            </div>
            <input
              id="filter-appt-date"
              type="date"
              value={dateFilter}
              onChange={(e) => {
                setDateFilter(e.target.value);
                setOffset(0);
              }}
              className="w-full h-9 px-2.5 text-sm bg-white border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
            />
          </div>

          <div className="space-y-1">
            <label
              htmlFor="filter-appt-doctor"
              className="text-xs font-medium text-slate-700"
            >
              Doctor
            </label>
            <select
              id="filter-appt-doctor"
              value={doctorFilter}
              onChange={(e) => {
                setDoctorFilter(e.target.value);
                setOffset(0);
              }}
              className="w-full h-9 px-2.5 text-sm bg-white border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
            >
              <option value="">All doctors</option>
              {doctors.map((d) => (
                <option key={d.id} value={d.id}>
                  {d.user.full_name}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="filter-appt-patient"
              className="text-xs font-medium text-slate-700"
            >
              Patient
            </label>
            <input
              type="search"
              aria-label="Search patient filter"
              placeholder="Find patient..."
              value={patientFilterQuery}
              onChange={(e) => setPatientFilterQuery(e.target.value)}
              className="w-full h-8 px-2.5 mb-1 text-xs bg-white border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
            />
            <select
              id="filter-appt-patient"
              value={patientFilter}
              onChange={(e) => {
                setPatientFilter(e.target.value);
                setOffset(0);
              }}
              className="w-full h-9 px-2.5 text-sm bg-white border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
            >
              <option value="">All patients</option>
              {patients.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.full_name}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1">
            <label
              htmlFor="filter-appt-status"
              className="text-xs font-medium text-slate-700"
            >
              Status
            </label>
            <select
              id="filter-appt-status"
              value={statusFilter}
              onChange={(e) => {
                setStatusFilter(e.target.value);
                setOffset(0);
              }}
              className="w-full h-9 px-2.5 text-sm bg-white border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
            >
              {STATUS_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            {hasFilters ? (
              <Button
                variant="secondary"
                size="md"
                onClick={resetFilters}
                className="w-full"
              >
                <RotateCcw className="w-3.5 h-3.5" />
                Reset filters
              </Button>
            ) : (
              <div className="h-9 flex items-center justify-end text-xs text-slate-500 tabular-nums">
                {total} total bookings
              </div>
            )}
          </div>
        </div>

        {loading ? (
          <LoadingState label="Loading appointments..." />
        ) : appointments.length === 0 ? (
          <EmptyState
            icon={Calendar}
            title="No appointments match this view"
            description={
              hasFilters
                ? "Try clearing one or more filters to view other appointments."
                : "Schedule your first clinic visit to get started."
            }
            action={
              hasFilters ? (
                <Button variant="secondary" size="sm" onClick={resetFilters}>
                  Clear filters
                </Button>
              ) : canBook ? (
                <Button
                  size="sm"
                  disabled={!directoryReady}
                  onClick={() => {
                    setEditingAppt(null);
                    setFormOpen(true);
                  }}
                >
                  <Plus className="w-3.5 h-3.5" />
                  Book appointment
                </Button>
              ) : null
            }
          />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 bg-slate-50/80 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    <th className="py-2.5 px-5">Date &amp; time / Token</th>
                    <th className="py-2.5 px-3">Patient</th>
                    <th className="py-2.5 px-3">Doctor</th>
                    <th className="py-2.5 px-3">Fee / Payment</th>
                    <th className="py-2.5 px-3">Status</th>
                    <th className="py-2.5 px-5 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 text-sm">
                  {appointments.map((appt) => {
                    const patient = patientMap.get(appt.patient_id);
                    const doctor = doctorMap.get(appt.doctor_id);
                    return (
                      <tr
                        key={appt.id}
                        className="hover:bg-slate-50/70 transition-colors"
                      >
                        <td className="py-3 px-5 whitespace-nowrap">
                          <div className="flex items-center gap-2">
                            <p className="font-medium text-slate-900 tabular-nums">
                              {formatZonedDate(appt.starts_at, clinicTimezone)}
                            </p>
                            {appt.token_number != null ? (
                              <span className="inline-flex items-center px-1.5 py-0.5 rounded bg-teal-50 text-teal-800 border border-teal-200 text-[11px] font-semibold tabular-nums">
                                #{appt.token_number}
                              </span>
                            ) : null}
                          </div>
                          <p className="text-xs text-slate-500 tabular-nums">
                            {formatZonedTime(appt.starts_at, clinicTimezone)} –{" "}
                            {formatZonedTime(appt.ends_at, clinicTimezone)}
                          </p>
                        </td>
                        <td className="py-3 px-3">
                          <p className="font-medium text-slate-900">
                            {appt.patient_name ||
                              patient?.full_name ||
                              `Patient #${appt.patient_id}`}
                          </p>
                        </td>
                        <td className="py-3 px-3">
                          <p className="text-slate-900">
                            {appt.doctor_name ||
                              doctor?.user?.full_name ||
                              `Doctor #${appt.doctor_id}`}
                          </p>
                          {appt.doctor_specialty || doctor?.specialty ? (
                            <p className="text-xs text-slate-500">
                              {appt.doctor_specialty || doctor.specialty}
                            </p>
                          ) : null}
                        </td>
                        <td className="py-3 px-3 whitespace-nowrap">
                          <div className="flex flex-col gap-1 items-start">
                            <span className="text-xs font-medium text-slate-900 tabular-nums">
                              ₹{Number(appt.fee_amount ?? 0).toFixed(2)}
                            </span>
                            <PaymentStatusBadge
                              status={appt.payment_status}
                              mode={appt.payment_mode}
                            />
                          </div>
                        </td>
                        <td className="py-3 px-3">
                          <div className="flex flex-col gap-1 items-start">
                            <AppointmentStatusBadge status={appt.status} />
                            <SourceBadge source={appt.source} />
                          </div>
                        </td>
                        <td className="py-3 px-5 text-right">
                          <Button
                            variant="secondary"
                            size="xs"
                            onClick={() => setSelectedAppt(appt)}
                          >
                            Manage
                          </Button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {total > PAGE_LIMIT || offset > 0 ? (
              <div className="px-5 py-3 border-t border-slate-200 flex items-center justify-between text-xs text-slate-600">
                <span className="tabular-nums">
                  {appointments.length === 0
                    ? `0 items on this page (${total} total)`
                    : `Showing ${startRow}–${endRow} of ${total}`}
                </span>
                <div className="flex items-center gap-2">
                  <Button
                    variant="secondary"
                    size="xs"
                    disabled={offset === 0}
                    onClick={() =>
                      setOffset((prev) => Math.max(0, prev - PAGE_LIMIT))
                    }
                  >
                    <ChevronLeft className="w-3.5 h-3.5" />
                    Previous
                  </Button>
                  <Button
                    variant="secondary"
                    size="xs"
                    disabled={offset + PAGE_LIMIT >= total}
                    onClick={() => setOffset((prev) => prev + PAGE_LIMIT)}
                  >
                    Next
                    <ChevronRight className="w-3.5 h-3.5" />
                  </Button>
                </div>
              </div>
            ) : null}
          </>
        )}
      </Card>

      <AppointmentFormModal
        open={formOpen}
        onClose={() => {
          setFormOpen(false);
          setEditingAppt(null);
        }}
        initialAppointment={editingAppt}
        patients={patients}
        doctors={doctors}
        onSaved={() => {
          loadAppointments();
        }}
      />

      <AppointmentDetailModal
        appointment={selectedAppt}
        open={Boolean(selectedAppt)}
        onClose={() => setSelectedAppt(null)}
        patientMap={patientMap}
        doctorMap={doctorMap}
        onOpenReschedule={(appt) => {
          setEditingAppt(appt);
          setFormOpen(true);
        }}
        onUpdated={(updated) => {
          setSelectedAppt(updated);
          loadAppointments();
        }}
      />
    </div>
  );
}
