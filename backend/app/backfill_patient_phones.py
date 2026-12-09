"""Idempotent batched backfill utility normalizing legacy `patients.phone` into `phone_e164` & `phone_digits`.

Never overwrites `patients.phone`. Safely resumes after interruption by processing rows
where `phone IS NOT NULL AND phone_digits IS NULL` (setting `phone_digits` on every inspected row).
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.phone import normalize_phone
from app.db.session import SessionLocal
from app.models.clinic import Clinic
from app.models.patient import Patient


@dataclass(frozen=True)
class BackfillSummary:
    """Counts produced by resumable patient phone normalization backfill."""

    batches: int
    rows_updated: int
    resolved_e164: int
    unresolved_digits_only: int


def backfill_patient_phones(
    db: Session,
    *,
    clinic_id: int | None = None,
    batch_size: int = 500,
    renormalize_unresolved: bool = False,
) -> BackfillSummary:
    """Normalize legacy patient phones in resumable transaction batches without modifying `phone`."""
    batches = 0
    rows_updated = 0
    resolved_e164 = 0
    unresolved_digits_only = 0
    last_id = 0

    while True:
        stmt = (
            select(Patient, Clinic.default_country_code)
            .join(Clinic, Patient.clinic_id == Clinic.id)
            .where(Patient.id > last_id, Patient.phone.is_not(None))
        )
        if clinic_id is not None:
            stmt = stmt.where(Patient.clinic_id == clinic_id)
        if renormalize_unresolved:
            stmt = stmt.where(Patient.phone_e164.is_(None))
        else:
            stmt = stmt.where(Patient.phone_digits.is_(None))

        stmt = stmt.order_by(Patient.id.asc()).limit(batch_size)
        rows = list(db.execute(stmt).all())
        if not rows:
            break

        batches += 1
        for patient, default_country_code in rows:
            last_id = patient.id
            parsed = normalize_phone(patient.phone, default_country_code)
            if parsed is None:
                patient.phone_e164 = None
                patient.phone_digits = ""
                unresolved_digits_only += 1
            else:
                patient.phone_e164 = parsed.phone_e164
                patient.phone_digits = parsed.phone_digits
                if parsed.phone_e164 is not None:
                    resolved_e164 += 1
                else:
                    unresolved_digits_only += 1
            rows_updated += 1

        db.commit()

    return BackfillSummary(
        batches=batches,
        rows_updated=rows_updated,
        resolved_e164=resolved_e164,
        unresolved_digits_only=unresolved_digits_only,
    )


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint for resuming/running patient phone normalization backfill."""
    parser = argparse.ArgumentParser(
        description="Backfill normalized patient phone columns in safe resumable batches."
    )
    parser.add_argument("--clinic-id", type=int, default=None)
    parser.add_argument("--batch-size", type=int, default=500)
    parser.add_argument("--renormalize-unresolved", action="store_true")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        summary = backfill_patient_phones(
            db,
            clinic_id=args.clinic_id,
            batch_size=max(1, min(args.batch_size, 5000)),
            renormalize_unresolved=args.renormalize_unresolved,
        )
    print(
        f"Backfill complete: batches={summary.batches}, rows_updated={summary.rows_updated}, "
        f"resolved_e164={summary.resolved_e164}, unresolved_digits_only={summary.unresolved_digits_only}."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
