"""Deterministic clinic-aware phone normalization and matching helpers."""

from __future__ import annotations

from dataclasses import dataclass
import re

_COUNTRY_CALLING_RULES: dict[str, tuple[str, tuple[int, ...], str]] = {
    # country_code: (numeric_cc, valid_national_lengths, trunk_prefix)
    "IN": ("91", (10,), "0"),
    "US": ("1", (10,), "1"),
    "CA": ("1", (10,), "1"),
    "GB": ("44", (10, 11), "0"),
    "SG": ("65", (8,), ""),
    "AE": ("971", (9,), "0"),
    "AU": ("61", (9,), "0"),
    "DE": ("49", (10, 11), "0"),
}

SUPPORTED_COUNTRY_CODES = frozenset(_COUNTRY_CALLING_RULES.keys())


@dataclass(frozen=True)
class NormalizedPhone:
    """Normalized phone identity keeping resolved E.164 separate from unresolved digits."""

    phone_e164: str | None
    phone_digits: str
    phone_key: str

    @property
    def is_resolved(self) -> bool:
        return self.phone_e164 is not None


def extract_ascii_digits(raw: str | None) -> str:
    """Return only ASCII 0-9 digits from a phone input."""
    return re.sub(r"[^0-9]", "", raw or "", flags=re.ASCII)


def normalize_person_name(name: str | None) -> str:
    """Collapse internal whitespace and casefold a person's name for comparisons."""
    return " ".join((name or "").casefold().split())


def normalize_phone(
    raw_phone: str | None,
    default_country_code: str | None = None,
) -> NormalizedPhone | None:
    """Normalize a phone string using explicit `+` or the clinic's default country code.

    Resolved E.164 identities (`phone_e164 != None`) and unresolved digit-only
    identities (`phone_e164 == None`) are kept strictly partitioned so an unresolved
    local string never falsely matches an E.164 international number.
    """
    trimmed = (raw_phone or "").strip()
    if not trimmed:
        return None

    digits = extract_ascii_digits(trimmed)
    if not digits:
        return NormalizedPhone(phone_e164=None, phone_digits="", phone_key="digits:")

    if trimmed.startswith("+"):
        if 7 <= len(digits) <= 15:
            e164 = f"+{digits}"
            return NormalizedPhone(
                phone_e164=e164,
                phone_digits=digits,
                phone_key=f"e164:{e164}",
            )
        return NormalizedPhone(
            phone_e164=None,
            phone_digits=digits,
            phone_key=f"digits:{digits}",
        )

    region = (default_country_code or "").strip().upper()
    rule = _COUNTRY_CALLING_RULES.get(region)
    if rule is not None:
        cc, valid_lengths, trunk = rule
        national = digits
        if trunk and national.startswith(trunk) and (len(national) - len(trunk)) in valid_lengths:
            national = national[len(trunk) :]
            e164_digits = f"{cc}{national}"
            e164 = f"+{e164_digits}"
            return NormalizedPhone(
                phone_e164=e164,
                phone_digits=e164_digits,
                phone_key=f"e164:{e164}",
            )
        if len(national) in valid_lengths:
            e164_digits = f"{cc}{national}"
            e164 = f"+{e164_digits}"
            return NormalizedPhone(
                phone_e164=e164,
                phone_digits=e164_digits,
                phone_key=f"e164:{e164}",
            )
        if national.startswith(cc) and (len(national) - len(cc)) in valid_lengths:
            e164 = f"+{national}"
            return NormalizedPhone(
                phone_e164=e164,
                phone_digits=national,
                phone_key=f"e164:{e164}",
            )

    return NormalizedPhone(
        phone_e164=None,
        phone_digits=digits,
        phone_key=f"digits:{digits}",
    )


def phones_match(a: NormalizedPhone | None, b: NormalizedPhone | None) -> bool:
    """Enforce partitioned equality: E.164 vs E.164 or unresolved vs unresolved only."""
    if a is None or b is None:
        return False
    if a.phone_e164 is not None and b.phone_e164 is not None:
        return a.phone_e164 == b.phone_e164
    if a.phone_e164 is None and b.phone_e164 is None:
        return bool(a.phone_digits) and a.phone_digits == b.phone_digits
    return False


def build_phone_search_digit_prefixes(
    raw_query: str,
    default_country_code: str | None = None,
) -> tuple[list[str], list[str]]:
    """Build indexed LIKE prefixes for both raw digits and clinic country-prefixed national numbers."""
    trimmed = (raw_query or "").strip()
    digits = extract_ascii_digits(trimmed)
    if not digits:
        return [], []

    digit_prefixes: list[str] = [digits]
    e164_prefixes: list[str] = []

    if trimmed.startswith("+"):
        e164_prefixes.append(f"+{digits}")
        return e164_prefixes, digit_prefixes

    region = (default_country_code or "").strip().upper()
    rule = _COUNTRY_CALLING_RULES.get(region)
    if rule is not None:
        cc, _, trunk = rule
        prefixed = f"{cc}{digits}"
        if prefixed not in digit_prefixes:
            digit_prefixes.append(prefixed)
        if trunk and digits.startswith(trunk) and len(digits) > len(trunk):
            stripped_national = digits[len(trunk) :]
            trunk_prefixed = f"{cc}{stripped_national}"
            if trunk_prefixed not in digit_prefixes:
                digit_prefixes.append(trunk_prefixed)

    return e164_prefixes, digit_prefixes
