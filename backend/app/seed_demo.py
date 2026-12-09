"""Idempotent demonstration-data seeding utility for non-production Valoxis Clinic OS databases.

Run manually only against a dedicated non-production demonstration database:
    VALOXIS_DEMO_PASSWORD="<chosen-demo-password>" python -m app.seed_demo --confirm-demo
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
import os
import sys
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.phone import normalize_phone
from app.core.security import hash_password
from app.db.session import SessionLocal
from app.models.appointment import (
    Appointment,
    AppointmentSource,
    AppointmentStatus,
    PaymentMode,
    PaymentStatus,
)
from app.models.clinic import Clinic
from app.models.clinic_membership import ClinicMembership, ClinicRole
from app.models.doctor import Doctor
from app.models.doctor_schedule import DoctorAvailability, DoctorTimeOff
from app.models.patient import Patient
from app.models.user import User
from app.services.appointment_service import _allocate_queue_token


class DemoSeedSafetyError(RuntimeError):
    """Raised when demo seeding is invoked without safety prerequisites."""


@dataclass(frozen=True)
class DemoSeedSummary:
    """Summary counts produced after idempotent demo seeding."""

    clinics_created: int
    users_created: int
    memberships_created: int
    doctors_created: int
    availability_created: int
    time_off_created: int
    patients_created: int
    appointments_created: int
    total_clinics: int
    total_doctors: int
    total_patients: int
    total_appointments: int


_CLINIC_SPECS = (
    {
        "key": "oakridge",
        "name": "Oakridge Family Health",
        "slug": "valoxis-oakridge",
        "timezone": "Asia/Kolkata",
        "email": "frontdesk@oakridge-demo.example",
        "phone": "+91 80 5550 0100",
        "address": "42 Maple Crescent, Indiranagar, Bengaluru 560038",
    },
    {
        "key": "harborview",
        "name": "Harborview Specialty Center",
        "slug": "valoxis-harborview",
        "timezone": "America/New_York",
        "email": "care@harborview-demo.example",
        "phone": "+1 212 555 0140",
        "address": "215 Pier Avenue, Suite 400, New York, NY 10013",
    },
)

# Strictly fictional non-real user personas on reserved `.example` domains.
_USER_SPECS = (
    ("elena.rostova@valoxis-demo.example", "Elena Rostova"),
    ("arjun.mehta@valoxis-demo.example", "Arjun Mehta"),
    ("priya.nair@valoxis-demo.example", "Dr. Priya Nair"),
    ("vikram.kapoor@valoxis-demo.example", "Dr. Vikram Kapoor"),
    ("ananya.bose@valoxis-demo.example", "Dr. Ananya Bose"),
    ("meera.iyer@valoxis-demo.example", "Meera Iyer"),
    ("claire.bennett@valoxis-demo.example", "Claire Bennett"),
    ("marcus.reed@valoxis-demo.example", "Dr. Marcus Reed"),
    ("sofia.alvarez@valoxis-demo.example", "Dr. Sofia Alvarez"),
    ("noah.brooks@valoxis-demo.example", "Noah Brooks"),
)

_MEMBERSHIP_SPECS = (
    ("oakridge", "elena.rostova@valoxis-demo.example", ClinicRole.OWNER),
    ("oakridge", "arjun.mehta@valoxis-demo.example", ClinicRole.ADMIN),
    ("oakridge", "priya.nair@valoxis-demo.example", ClinicRole.DOCTOR),
    ("oakridge", "vikram.kapoor@valoxis-demo.example", ClinicRole.DOCTOR),
    ("oakridge", "ananya.bose@valoxis-demo.example", ClinicRole.DOCTOR),
    ("oakridge", "meera.iyer@valoxis-demo.example", ClinicRole.RECEPTIONIST),
    ("harborview", "claire.bennett@valoxis-demo.example", ClinicRole.OWNER),
    ("harborview", "marcus.reed@valoxis-demo.example", ClinicRole.DOCTOR),
    ("harborview", "sofia.alvarez@valoxis-demo.example", ClinicRole.DOCTOR),
    ("harborview", "noah.brooks@valoxis-demo.example", ClinicRole.RECEPTIONIST),
)

_DOCTOR_SPECS = (
    ("oakridge", "priya.nair@valoxis-demo.example", "Family Medicine", 30),
    ("oakridge", "vikram.kapoor@valoxis-demo.example", "Cardiology", 45),
    ("oakridge", "ananya.bose@valoxis-demo.example", "Pediatrics", 30),
    ("harborview", "marcus.reed@valoxis-demo.example", "Internal Medicine", 30),
    ("harborview", "sofia.alvarez@valoxis-demo.example", "Dermatology", 30),
)

_OAKRIDGE_PATIENTS = (
    ("Aarav Kulkarni", "aarav.kulkarni@patient-demo.example", "+91 98000 00101", date(1988, 3, 14)),
    ("Diya Deshmukh", "diya.deshmukh@patient-demo.example", "+91 98000 00102", date(1994, 7, 22)),
    ("Rohan Chatterjee", "rohan.chatterjee@patient-demo.example", "+91 98000 00103", date(1979, 11, 5)),
    ("Ishita Sengupta", "ishita.sengupta@patient-demo.example", "+91 98000 00104", date(2001, 1, 19)),
    ("Kabir Malhotra", "kabir.malhotra@patient-demo.example", "+91 98000 00105", date(1966, 9, 8)),
    ("Nandini Subramanian", "nandini.subramanian@patient-demo.example", "+91 98000 00106", date(1991, 4, 27)),
    ("Siddharth Verma", "siddharth.verma@patient-demo.example", "+91 98000 00107", date(1984, 12, 3)),
    ("Tanvi Joshi", "tanvi.joshi@patient-demo.example", "+91 98000 00108", date(1997, 6, 15)),
    ("Vivaan Rao", "vivaan.rao@patient-demo.example", "+91 98000 00109", date(2016, 8, 29)),
    ("Zoya Siddiqui", "zoya.siddiqui@patient-demo.example", "+91 98000 00110", date(1973, 2, 11)),
)

_HARBORVIEW_PATIENTS = (
    ("Liam Gallagher", "liam.gallagher@patient-demo.example", "+1 555 010 2001", date(1985, 5, 17)),
    ("Maya Lin", "maya.lin@patient-demo.example", "+1 555 010 2002", date(1992, 10, 4)),
    ("Owen Carter", "owen.carter@patient-demo.example", "+1 555 010 2003", date(1976, 8, 23)),
    ("Chloe Foster", "chloe.foster@patient-demo.example", "+1 555 010 2004", date(1999, 12, 9)),
    ("Ethan Morales", "ethan.morales@patient-demo.example", "+1 555 010 2005", date(1969, 4, 2)),
    ("Hannah Kim", "hannah.kim@patient-demo.example", "+1 555 010 2006", date(1990, 6, 30)),
    ("Lucas Wright", "lucas.wright@patient-demo.example", "+1 555 010 2007", date(1982, 1, 25)),
    ("Nora Hayes", "nora.hayes@patient-demo.example", "+1 555 010 2008", date(1995, 9, 12)),
    ("Caleb Rivera", "caleb.rivera@patient-demo.example", "+1 555 010 2009", date(1971, 7, 7)),
    ("Grace Bennett", "grace.bennett@patient-demo.example", "+1 555 010 2010", date(1989, 11, 18)),
)

_REASONS = (
    "Annual wellness examination",
    "Blood pressure medication follow-up",
    "Pediatric immunization review",
    "Routine dermatology checkup",
    "Post-lab results consultation",
    "Seasonal allergy assessment",
    "Preventive cardiac screening",
    "General primary care visit",
    "Prescription renewal check-in",
    "Follow-up care evaluation",
)


def _nth_weekday_from(anchor: date, offset_days: int) -> date:
    """Return a Monday-Friday calendar date starting at anchor + offset_days."""
    candidate = anchor + timedelta(days=offset_days)
    while candidate.weekday() >= 5:
        step = -1 if offset_days < 0 else 1
        candidate += timedelta(days=step)
    return candidate


def _weekday_grid_around(anchor: date, *, count: int, future: bool) -> list[date]:
    """Build deterministic non-weekend dates in the past or future."""
    results: list[date] = []
    step = 1 if future else -1
    cursor = anchor + timedelta(days=step)
    while len(results) < count:
        if cursor.weekday() < 5:
            results.append(cursor)
        cursor += timedelta(days=step)
    return results


def _get_or_create_clinic(db: Session, spec: dict[str, str]) -> tuple[Clinic, bool]:
    existing = db.scalar(select(Clinic).where(Clinic.slug == spec["slug"]))
    if existing is not None:
        return existing, False
    clinic = Clinic(
        name=spec["name"],
        slug=spec["slug"],
        timezone=spec["timezone"],
        email=spec["email"],
        phone=spec["phone"],
        address=spec["address"],
        is_active=True,
    )
    db.add(clinic)
    db.flush()
    return clinic, True


def _get_or_create_user(
    db: Session,
    *,
    email: str,
    full_name: str,
    hashed_password: str,
) -> tuple[User, bool]:
    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        return existing, False
    user = User(
        email=email,
        full_name=full_name,
        hashed_password=hashed_password,
        is_active=True,
    )
    db.add(user)
    db.flush()
    return user, True


def _get_or_create_membership(
    db: Session,
    *,
    clinic_id: int,
    user_id: int,
    role: ClinicRole,
) -> tuple[ClinicMembership, bool]:
    existing = db.scalar(
        select(ClinicMembership).where(
            ClinicMembership.clinic_id == clinic_id,
            ClinicMembership.user_id == user_id,
        )
    )
    if existing is not None:
        return existing, False
    membership = ClinicMembership(
        clinic_id=clinic_id,
        user_id=user_id,
        role=role.value,
        is_active=True,
    )
    db.add(membership)
    db.flush()
    return membership, True


def _get_or_create_doctor(
    db: Session,
    *,
    clinic_id: int,
    membership_id: int,
    specialty: str,
    duration_minutes: int,
) -> tuple[Doctor, bool]:
    existing = db.scalar(
        select(Doctor).where(Doctor.clinic_membership_id == membership_id)
    )
    if existing is not None:
        return existing, False
    doctor = Doctor(
        clinic_id=clinic_id,
        clinic_membership_id=membership_id,
        specialty=specialty,
        consultation_duration_minutes=duration_minutes,
        is_active=True,
    )
    db.add(doctor)
    db.flush()
    return doctor, True


def _get_or_create_patient(
    db: Session,
    *,
    clinic_id: int,
    full_name: str,
    email: str,
    phone: str,
    dob: date,
) -> tuple[Patient, bool]:
    existing = db.scalar(
        select(Patient).where(
            Patient.clinic_id == clinic_id,
            Patient.email == email,
        )
    )
    if existing is not None:
        return existing, False
    parsed_phone = normalize_phone(phone, None)
    patient = Patient(
        clinic_id=clinic_id,
        full_name=full_name,
        email=email,
        phone=phone,
        phone_e164=parsed_phone.phone_e164 if parsed_phone else None,
        phone_digits=parsed_phone.phone_digits if parsed_phone else None,
        date_of_birth=dob,
        is_active=True,
    )
    db.add(patient)
    db.flush()
    return patient, True


def seed_demo_data(
    db: Session,
    *,
    confirm_demo: bool = False,
    demo_password: str | None = None,
    reference_date: date | None = None,
) -> DemoSeedSummary:
    """Populate a disposable/demonstration DB with 2 clinics, 5 doctors, 20 patients, and 30 appointments.

    Refuses to run when APP_ENV=production or without explicit demo confirmation and a non-empty password.
    """
    if settings.is_production:
        raise DemoSeedSafetyError(
            "Refusing to run demo seeder when APP_ENV=production."
        )
    if not confirm_demo:
        raise DemoSeedSafetyError(
            "Demo seeding requires explicit confirmation (confirm_demo=True / --confirm-demo)."
        )

    raw_password = (
        demo_password
        if demo_password is not None
        else (
            os.environ.get("VALOXIS_DEMO_PASSWORD")
            or os.environ.get("VESPERA_DEMO_PASSWORD", "")
        )
    ).strip()
    if len(raw_password) < 8:
        raise DemoSeedSafetyError(
            "Provide a demo-only password of at least 8 characters via --demo-password or VALOXIS_DEMO_PASSWORD."
        )

    anchor = reference_date or datetime.now(timezone.utc).date()
    hashed_demo_password = hash_password(raw_password)

    clinics_created = 0
    users_created = 0
    memberships_created = 0
    doctors_created = 0
    availability_created = 0
    time_off_created = 0
    patients_created = 0
    appointments_created = 0

    try:
        clinics_by_key: dict[str, Clinic] = {}
        for spec in _CLINIC_SPECS:
            clinic, created = _get_or_create_clinic(db, spec)
            clinics_by_key[spec["key"]] = clinic
            if created:
                clinics_created += 1

        users_by_email: dict[str, User] = {}
        for email, full_name in _USER_SPECS:
            user, created = _get_or_create_user(
                db,
                email=email,
                full_name=full_name,
                hashed_password=hashed_demo_password,
            )
            users_by_email[email] = user
            if created:
                users_created += 1

        memberships_by_pair: dict[tuple[str, str], ClinicMembership] = {}
        for clinic_key, email, role in _MEMBERSHIP_SPECS:
            membership, created = _get_or_create_membership(
                db,
                clinic_id=clinics_by_key[clinic_key].id,
                user_id=users_by_email[email].id,
                role=role,
            )
            memberships_by_pair[(clinic_key, email)] = membership
            if created:
                memberships_created += 1

        doctors_by_clinic: dict[str, list[Doctor]] = {"oakridge": [], "harborview": []}
        for clinic_key, email, specialty, duration in _DOCTOR_SPECS:
            clinic = clinics_by_key[clinic_key]
            membership = memberships_by_pair[(clinic_key, email)]
            doctor, created = _get_or_create_doctor(
                db,
                clinic_id=clinic.id,
                membership_id=membership.id,
                specialty=specialty,
                duration_minutes=duration,
            )
            doctors_by_clinic[clinic_key].append(doctor)
            if created:
                doctors_created += 1

            # Standard Monday-Friday recurring clinic-local availability: 09:00-13:00 and 14:00-17:00
            for day_of_week in range(5):
                for s_time, e_time in ((time(9, 0), time(13, 0)), (time(14, 0), time(17, 0))):
                    exists_avail = db.scalar(
                        select(DoctorAvailability.id).where(
                            DoctorAvailability.clinic_id == clinic.id,
                            DoctorAvailability.doctor_id == doctor.id,
                            DoctorAvailability.day_of_week == day_of_week,
                            DoctorAvailability.start_time == s_time,
                            DoctorAvailability.end_time == e_time,
                        )
                    )
                    if exists_avail is None:
                        db.add(
                            DoctorAvailability(
                                clinic_id=clinic.id,
                                doctor_id=doctor.id,
                                day_of_week=day_of_week,
                                start_time=s_time,
                                end_time=e_time,
                                is_active=True,
                            )
                        )
                        availability_created += 1

        # Add future non-conflicting leave dates (30+ days ahead) for 2 doctors.
        future_leave_start = _nth_weekday_from(anchor, 35)
        future_leave_end = future_leave_start + timedelta(days=1)
        for leave_clinic_key, doctor in (
            ("oakridge", doctors_by_clinic["oakridge"][0]),
            ("harborview", doctors_by_clinic["harborview"][1]),
        ):
            c_id = clinics_by_key[leave_clinic_key].id
            existing_to = db.scalar(
                select(DoctorTimeOff.id).where(
                    DoctorTimeOff.clinic_id == c_id,
                    DoctorTimeOff.doctor_id == doctor.id,
                    DoctorTimeOff.start_date == future_leave_start,
                    DoctorTimeOff.end_date == future_leave_end,
                )
            )
            if existing_to is None:
                db.add(
                    DoctorTimeOff(
                        clinic_id=c_id,
                        doctor_id=doctor.id,
                        start_date=future_leave_start,
                        end_date=future_leave_end,
                        reason="Medical education conference",
                        is_active=True,
                    )
                )
                time_off_created += 1

        patients_by_clinic: dict[str, list[Patient]] = {"oakridge": [], "harborview": []}
        for clinic_key, specs in (
            ("oakridge", _OAKRIDGE_PATIENTS),
            ("harborview", _HARBORVIEW_PATIENTS),
        ):
            clinic_id = clinics_by_key[clinic_key].id
            for full_name, email, phone, dob in specs:
                patient, created = _get_or_create_patient(
                    db,
                    clinic_id=clinic_id,
                    full_name=full_name,
                    email=email,
                    phone=phone,
                    dob=dob,
                )
                patients_by_clinic[clinic_key].append(patient)
                if created:
                    patients_created += 1

        # Build 30 deterministic non-overlapping appointments: 16 in Oakridge, 14 in Harborview.
        past_dates = _weekday_grid_around(anchor, count=10, future=False)
        future_dates = _weekday_grid_around(anchor, count=10, future=True)
        today_weekday = _nth_weekday_from(anchor, 0)

        past_statuses = (
            AppointmentStatus.COMPLETED,
            AppointmentStatus.COMPLETED,
            AppointmentStatus.CANCELLED,
            AppointmentStatus.NO_SHOW,
            AppointmentStatus.COMPLETED,
        )
        future_statuses = (
            AppointmentStatus.BOOKED,
            AppointmentStatus.BOOKED,
            AppointmentStatus.BOOKED,
            AppointmentStatus.BOOKED,
        )
        today_queue_statuses = (
            AppointmentStatus.COMPLETED,
            AppointmentStatus.IN_CONSULTATION,
            AppointmentStatus.CHECKED_IN,
            AppointmentStatus.BOOKED,
        )
        sources_cycle = (
            AppointmentSource.DASHBOARD,
            AppointmentSource.WALK_IN,
            AppointmentSource.WHATSAPP,
        )
        payment_modes_cycle = (
            PaymentMode.UPI,
            PaymentMode.CASH,
            PaymentMode.CARD,
        )

        clinic_appointment_plans = (
            ("oakridge", 16, users_by_email["meera.iyer@valoxis-demo.example"].id),
            ("harborview", 14, users_by_email["noah.brooks@valoxis-demo.example"].id),
        )

        slot_times = (
            time(9, 0),
            time(10, 0),
            time(11, 0),
            time(12, 0),
            time(14, 0),
            time(15, 0),
            time(16, 0),
        )

        for clinic_key, appt_count, creator_user_id in clinic_appointment_plans:
            clinic = clinics_by_key[clinic_key]
            clinic_tz = ZoneInfo(clinic.timezone)
            docs = doctors_by_clinic[clinic_key]
            pats = patients_by_clinic[clinic_key]

            for idx in range(appt_count):
                doc = docs[idx % len(docs)]
                pat = pats[idx % len(pats)]
                duration = doc.consultation_duration_minutes
                source_val = sources_cycle[idx % len(sources_cycle)]

                if idx < 4:
                    visit_date = past_dates[idx]
                    status_val = past_statuses[idx % len(past_statuses)]
                elif idx < 8:
                    visit_date = today_weekday
                    status_val = today_queue_statuses[idx - 4]
                else:
                    visit_date = future_dates[idx - 8]
                    status_val = future_statuses[(idx - 8) % len(future_statuses)]

                # Offset slot_times per index so neither doctors nor patients collide on same day.
                local_start_time = slot_times[idx % len(slot_times)]
                local_start_dt = datetime.combine(
                    visit_date, local_start_time, tzinfo=clinic_tz
                )
                starts_at_utc = local_start_dt.astimezone(timezone.utc)
                ends_at_utc = starts_at_utc + timedelta(minutes=duration)

                existing_appt = db.scalar(
                    select(Appointment.id).where(
                        Appointment.clinic_id == clinic.id,
                        Appointment.doctor_id == doc.id,
                        Appointment.starts_at == starts_at_utc,
                    )
                )
                if existing_appt is None:
                    fee = (
                        Decimal("750.00")
                        if clinic_key == "oakridge"
                        else Decimal("150.00")
                    )
                    is_paid = status_val in (
                        AppointmentStatus.COMPLETED,
                        AppointmentStatus.IN_CONSULTATION,
                    ) or (status_val == AppointmentStatus.CHECKED_IN and idx % 2 == 0)
                    pay_status = PaymentStatus.PAID if is_paid else PaymentStatus.UNPAID
                    pay_mode = (
                        payment_modes_cycle[idx % len(payment_modes_cycle)]
                        if is_paid
                        else PaymentMode.NONE
                    )
                    token = _allocate_queue_token(
                        db,
                        clinic_id=clinic.id,
                        doctor_id=doc.id,
                        service_date=visit_date,
                    )
                    db.add(
                        Appointment(
                            clinic_id=clinic.id,
                            patient_id=pat.id,
                            doctor_id=doc.id,
                            starts_at=starts_at_utc,
                            ends_at=ends_at_utc,
                            status=status_val.value,
                            token_number=token,
                            service_date=visit_date,
                            source=source_val.value,
                            fee_amount=fee,
                            payment_status=pay_status.value,
                            payment_mode=pay_mode.value,
                            payment_collected_at=(
                                starts_at_utc if is_paid else None
                            ),
                            payment_collected_by_user_id=(
                                creator_user_id if is_paid else None
                            ),
                            reason=_REASONS[idx % len(_REASONS)],
                            created_by_user_id=creator_user_id,
                        )
                    )
                    appointments_created += 1

        db.commit()
    except Exception:
        db.rollback()
        raise

    return DemoSeedSummary(
        clinics_created=clinics_created,
        users_created=users_created,
        memberships_created=memberships_created,
        doctors_created=doctors_created,
        availability_created=availability_created,
        time_off_created=time_off_created,
        patients_created=patients_created,
        appointments_created=appointments_created,
        total_clinics=db.scalar(select(func.count(Clinic.id))) or 0,
        total_doctors=db.scalar(select(func.count(Doctor.id))) or 0,
        total_patients=db.scalar(select(func.count(Patient.id))) or 0,
        total_appointments=db.scalar(select(func.count(Appointment.id))) or 0,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for seeding non-production demonstration records."""
    parser = argparse.ArgumentParser(
        description="Populate a dedicated non-production Valoxis Clinic OS database with fictional demo records."
    )
    parser.add_argument(
        "--confirm-demo",
        action="store_true",
        help="Explicitly confirm seeding fictional demo data into the configured target database.",
    )
    parser.add_argument(
        "--demo-password",
        default=None,
        help="Non-production demo account password (or set VALOXIS_DEMO_PASSWORD env var).",
    )
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        try:
            summary = seed_demo_data(
                db,
                confirm_demo=args.confirm_demo,
                demo_password=args.demo_password,
            )
        except DemoSeedSafetyError as exc:
            print(f"Safety check failed: {exc}", file=sys.stderr)
            return 2

    print(
        f"Demo seed complete: created clinics={summary.clinics_created}, "
        f"doctors={summary.doctors_created}, patients={summary.patients_created}, "
        f"appointments={summary.appointments_created} "
        f"(totals: {summary.total_clinics} clinics, {summary.total_doctors} doctors, "
        f"{summary.total_patients} patients, {summary.total_appointments} appointments)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
