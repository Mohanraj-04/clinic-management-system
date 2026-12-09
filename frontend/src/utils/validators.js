export const SLUG_REGEX = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
export const PHONE_REGEX = /^\+?[0-9][0-9\s\-().]*[0-9]$/;
export const EMAIL_REGEX = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

export function validateEmail(email) {
  const trimmed = (email || "").trim();
  if (!trimmed) return "Email is required.";
  if (trimmed.length > 255) return "Email must be 255 characters or fewer.";
  if (!EMAIL_REGEX.test(trimmed)) return "Enter a valid email address.";
  return null;
}

export function validatePhoneOptional(phone) {
  const trimmed = (phone || "").trim();
  if (!trimmed) return null;
  if (trimmed.length > 50) return "Phone number must be 50 characters or fewer.";
  if (!PHONE_REGEX.test(trimmed)) return "Enter a valid phone number format.";
  const digits = trimmed.replace(/\D/g, "");
  if (digits.length < 7 || digits.length > 15) {
    return "Phone number must contain between 7 and 15 digits.";
  }
  return null;
}

export function validateDateOfBirthOptional(dob, timeZone) {
  if (!dob) return null;
  if (dob < "1900-01-01") return "Date of birth must be on or after 1900-01-01.";
  let todayLocal;
  try {
    todayLocal = new Intl.DateTimeFormat("en-CA", {
      ...(timeZone ? { timeZone } : {}),
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    todayLocal = new Date().toISOString().slice(0, 10);
  }
  if (dob > todayLocal) return "Date of birth cannot be in the future.";
  return null;
}

export function validateIanaTimeZone(tz) {
  const trimmed = (tz || "").trim();
  if (!trimmed) return "IANA timezone is required.";
  try {
    new Intl.DateTimeFormat("en-US", { timeZone: trimmed }).format(new Date());
    return null;
  } catch {
    return "Enter a valid IANA timezone identifier (e.g. Asia/Kolkata).";
  }
}

export function validateClinicSlug(slug) {
  const normalized = (slug || "").trim().toLowerCase();
  if (!normalized) return "Slug is required.";
  if (normalized.length < 2 || normalized.length > 100) {
    return "Slug must be between 2 and 100 characters.";
  }
  if (!SLUG_REGEX.test(normalized)) {
    return "Use lowercase letters, numbers, and hyphens only (e.g. sunrise-clinic).";
  }
  return null;
}

export function slugifyName(name) {
  return (name || "")
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 100);
}
