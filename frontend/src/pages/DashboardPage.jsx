import { useCallback, useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import {
  ArrowRight,
  Calendar,
  Clock,
  Plus,
  Settings,
  Stethoscope,
  Users,
} from "lucide-react";
import { listAppointments } from "../api/appointments";
import { listDoctors } from "../api/doctors";
import { listPatients } from "../api/patients";
import { AppointmentStatusBadge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, CardHeader } from "../components/ui/Card";
import {
  EmptyState,
  ErrorAlert,
  LoadingState,
  PageHeader,
} from "../components/ui/Feedback";
import { useClinic } from "../context/ClinicContext";
import {
  formatZonedDateTime,
  formatZonedTime,
  getTodayInTimeZone,
} from "../utils/datetime";
import { canManageAppointments } from "../utils/permissions";

const ACTIVE_UPCOMING_STATUSES = new Set([
  "scheduled",
  "confirmed",
  "checked_in",
]);

export function DashboardPage() {
  const { clinic, clinicId, clinicTimezone, role } = useClinic();
  const todayStr = useMemo(
    () => getTodayInTimeZone(clinicTimezone),
    [clinicTimezone]
  );

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [patients, setPatients] = useState([]);
  const [doctors, setDoctors] = useState([]);
  const [todayResult, setTodayResult] = useState({ items: [], total: 0 });
  const [recentResult, setRecentResult] = useState({ items: [], total: 0 });

  const loadDashboard = useCallback(async () => {
    if (!clinicId) return;
    setLoading(true);
    setError(null);
    try {
      const [patientsData, doctorsData, todayAppts, allAppts] =
        await Promise.all([
          listPatients(clinicId),
          listDoctors(clinicId),
          listAppointments(clinicId, { date: todayStr, limit: 100 }),
          listAppointments(clinicId, { limit: 100 }),
        ]);
      setPatients(patientsData);
      setDoctors(doctorsData);
      setTodayResult(todayAppts);
      setRecentResult(allAppts);
    } catch (err) {
      setError(err?.message || "Failed to load dashboard overview.");
    } finally {
      setLoading(false);
    }
  }, [clinicId, todayStr]);

  useEffect(() => {
    loadDashboard();
  }, [loadDashboard]);

  const patientMap = useMemo(
    () => new Map(patients.map((p) => [p.id, p])),
    [patients]
  );
  const doctorMap = useMemo(
    () => new Map(doctors.map((d) => [d.id, d])),
    [doctors]
  );

  const upcomingAppointments = useMemo(() => {
    const nowMs = Date.now();
    return recentResult.items
      .filter(
        (appt) =>
          ACTIVE_UPCOMING_STATUSES.has(appt.status) &&
          new Date(appt.starts_at).getTime() > nowMs
      )
      .slice(0, 6);
  }, [recentResult.items]);

  return (
    <div className="space-y-6">
      <PageHeader
        title="Overview"
        subtitle={`${clinic?.name} · Today is ${todayStr} (${clinicTimezone})`}
        actions={
          <>
            {canManageAppointments(role) ? (
              <Link to="/appointments?new=1">
                <Button size="sm">
                  <Plus className="w-3.5 h-3.5" />
                  Book appointment
                </Button>
              </Link>
            ) : null}
            <Link to="/appointments">
              <Button variant="secondary" size="sm">
                View schedule
              </Button>
            </Link>
          </>
        }
      />

      {error ? (
        <ErrorAlert message={error} onDismiss={() => setError(null)} />
      ) : null}

      {loading ? (
        <LoadingState label="Loading clinic metrics..." />
      ) : (
        <>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <Card className="p-4">
              <div className="flex items-center justify-between text-slate-500">
                <span className="text-xs font-medium">Active patients</span>
                <Users className="w-4 h-4 text-slate-400" />
              </div>
              <p className="text-2xl font-semibold text-slate-900 mt-2 tabular-nums">
                {patients.length}
              </p>
              <Link
                to="/patients"
                className="text-xs text-teal-700 hover:text-teal-800 font-medium inline-flex items-center gap-1 mt-2"
              >
                Manage patients
                <ArrowRight className="w-3 h-3" />
              </Link>
            </Card>

            <Card className="p-4">
              <div className="flex items-center justify-between text-slate-500">
                <span className="text-xs font-medium">Active doctors</span>
                <Stethoscope className="w-4 h-4 text-slate-400" />
              </div>
              <p className="text-2xl font-semibold text-slate-900 mt-2 tabular-nums">
                {doctors.length}
              </p>
              <Link
                to="/doctors"
                className="text-xs text-teal-700 hover:text-teal-800 font-medium inline-flex items-center gap-1 mt-2"
              >
                Doctors &amp; hours
                <ArrowRight className="w-3 h-3" />
              </Link>
            </Card>

            <Card className="p-4">
              <div className="flex items-center justify-between text-slate-500">
                <span className="text-xs font-medium">
                  Today&apos;s appointments
                </span>
                <Calendar className="w-4 h-4 text-slate-400" />
              </div>
              <p className="text-2xl font-semibold text-slate-900 mt-2 tabular-nums">
                {todayResult.total}
              </p>
              <Link
                to={`/appointments?date=${todayStr}`}
                className="text-xs text-teal-700 hover:text-teal-800 font-medium inline-flex items-center gap-1 mt-2"
              >
                Today&apos;s queue
                <ArrowRight className="w-3 h-3" />
              </Link>
            </Card>

            <Card className="p-4">
              <div className="flex items-center justify-between text-slate-500">
                <span className="text-xs font-medium">Total recorded visits</span>
                <Clock className="w-4 h-4 text-slate-400" />
              </div>
              <p className="text-2xl font-semibold text-slate-900 mt-2 tabular-nums">
                {recentResult.total}
              </p>
              <Link
                to="/appointments"
                className="text-xs text-teal-700 hover:text-teal-800 font-medium inline-flex items-center gap-1 mt-2"
              >
                All appointments
                <ArrowRight className="w-3 h-3" />
              </Link>
            </Card>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
            <Card className="lg:col-span-7">
              <CardHeader
                title="Today's schedule"
                description={`Clinic-local calendar date ${todayStr} (${clinicTimezone})`}
                action={
                  <Link
                    to={`/appointments?date=${todayStr}`}
                    className="text-xs font-medium text-teal-700 hover:text-teal-800"
                  >
                    Open full list
                  </Link>
                }
              />
              {todayResult.items.length === 0 ? (
                <EmptyState
                  icon={Calendar}
                  title="No appointments scheduled today"
                  description="Appointments booked for today in the clinic timezone will appear here."
                  action={
                    canManageAppointments(role) ? (
                      <Link to="/appointments?new=1">
                        <Button size="sm" variant="secondary">
                          <Plus className="w-3.5 h-3.5" />
                          Book appointment
                        </Button>
                      </Link>
                    ) : null
                  }
                />
              ) : (
                <div className="divide-y divide-slate-200">
                  {todayResult.items.slice(0, 8).map((appt) => {
                    const patient = patientMap.get(appt.patient_id);
                    const doctor = doctorMap.get(appt.doctor_id);
                    return (
                      <div
                        key={appt.id}
                        className="px-5 py-3.5 flex items-center justify-between gap-4 hover:bg-slate-50/70"
                      >
                        <div className="min-w-0">
                          <p className="text-sm font-medium text-slate-900 truncate">
                            {patient?.full_name || `Patient #${appt.patient_id}`}
                          </p>
                          <p className="text-xs text-slate-500 mt-0.5 truncate">
                            {doctor?.user?.full_name ||
                              `Doctor #${appt.doctor_id}`}
                            {appt.reason ? ` · ${appt.reason}` : ""}
                          </p>
                        </div>
                        <div className="flex items-center gap-3 shrink-0">
                          <span className="text-xs font-medium text-slate-700 tabular-nums">
                            {formatZonedTime(appt.starts_at, clinicTimezone)} –{" "}
                            {formatZonedTime(appt.ends_at, clinicTimezone)}
                          </span>
                          <AppointmentStatusBadge status={appt.status} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </Card>

            <div className="lg:col-span-5 space-y-6">
              <Card>
                <CardHeader
                  title="Upcoming active appointments"
                  description={
                    recentResult.total > recentResult.items.length
                      ? `Checked across first ${recentResult.items.length} chronological visits`
                      : "Next scheduled, confirmed, or checked-in visits"
                  }
                />
                {upcomingAppointments.length === 0 ? (
                  <EmptyState
                    icon={Clock}
                    title="No upcoming appointments"
                    description="Future active appointments will be listed here."
                  />
                ) : (
                  <div className="divide-y divide-slate-200">
                    {upcomingAppointments.map((appt) => {
                      const patient = patientMap.get(appt.patient_id);
                      const doctor = doctorMap.get(appt.doctor_id);
                      return (
                        <div
                          key={appt.id}
                          className="px-5 py-3 flex items-center justify-between gap-3"
                        >
                          <div className="min-w-0">
                            <p className="text-sm font-medium text-slate-900 truncate">
                              {patient?.full_name ||
                                `Patient #${appt.patient_id}`}
                            </p>
                            <p className="text-xs text-slate-500 mt-0.5 truncate tabular-nums">
                              {formatZonedDateTime(
                                appt.starts_at,
                                clinicTimezone
                              )}{" "}
                              ·{" "}
                              {doctor?.user?.full_name ||
                                `Doctor #${appt.doctor_id}`}
                            </p>
                          </div>
                          <AppointmentStatusBadge status={appt.status} />
                        </div>
                      );
                    })}
                  </div>
                )}
              </Card>

              <Card className="p-5 space-y-3">
                <div className="flex items-center justify-between">
                  <h2 className="text-sm font-semibold text-slate-900">
                    Clinic details
                  </h2>
                  <Link
                    to="/settings"
                    className="text-xs font-medium text-teal-700 hover:text-teal-800 inline-flex items-center gap-1"
                  >
                    <Settings className="w-3.5 h-3.5" />
                    Settings
                  </Link>
                </div>
                <dl className="grid grid-cols-2 gap-y-2 text-xs">
                  <dt className="text-slate-500">Clinic ID</dt>
                  <dd className="text-slate-900 font-medium tabular-nums text-right">
                    #{clinic?.id}
                  </dd>
                  <dt className="text-slate-500">Timezone</dt>
                  <dd className="text-slate-900 font-medium text-right">
                    {clinic?.timezone}
                  </dd>
                  <dt className="text-slate-500">Email</dt>
                  <dd className="text-slate-900 truncate text-right">
                    {clinic?.email || "—"}
                  </dd>
                  <dt className="text-slate-500">Phone</dt>
                  <dd className="text-slate-900 text-right tabular-nums">
                    {clinic?.phone || "—"}
                  </dd>
                </dl>
              </Card>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
