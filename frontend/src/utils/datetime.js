export const WEEKDAYS = [
  { value: 0, label: "Monday", short: "Mon" },
  { value: 1, label: "Tuesday", short: "Tue" },
  { value: 2, label: "Wednesday", short: "Wed" },
  { value: 3, label: "Thursday", short: "Thu" },
  { value: 4, label: "Friday", short: "Fri" },
  { value: 5, label: "Saturday", short: "Sat" },
  { value: 6, label: "Sunday", short: "Sun" },
];

export const COMMON_TIMEZONES = [
  "Asia/Kolkata",
  "UTC",
  "America/New_York",
  "America/Chicago",
  "America/Denver",
  "America/Los_Angeles",
  "Europe/London",
  "Europe/Berlin",
  "Asia/Dubai",
  "Asia/Singapore",
  "Asia/Tokyo",
  "Australia/Sydney",
];

export function getSupportedTimezones() {
  if (typeof Intl.supportedValuesOf === "function") {
    try {
      const all = Intl.supportedValuesOf("timeZone");
      if (!all.includes("Asia/Kolkata")) {
        return ["Asia/Kolkata", ...all];
      }
      return all;
    } catch {
      return COMMON_TIMEZONES;
    }
  }
  return COMMON_TIMEZONES;
}

export function getWeekdayLabel(dayOfWeek, { short = false } = {}) {
  const entry = WEEKDAYS.find((item) => item.value === Number(dayOfWeek));
  if (!entry) return `Day ${dayOfWeek}`;
  return short ? entry.short : entry.label;
}

function getZonedNumericParts(date, timeZone) {
  const formatter = new Intl.DateTimeFormat("en-US", {
    timeZone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hourCycle: "h23",
  });
  const parts = formatter.formatToParts(date);
  const map = {};
  for (const part of parts) {
    if (part.type !== "literal") {
      map[part.type] = Number(part.value);
    }
  }
  return {
    year: map.year,
    month: map.month,
    day: map.day,
    hour: map.hour === 24 ? 0 : map.hour,
    minute: map.minute,
    second: map.second,
  };
}

export function getTimeZoneOffsetString(date, timeZone) {
  const formatter = new Intl.DateTimeFormat("en-US", {
    timeZone,
    timeZoneName: "longOffset",
  });
  const tzPart = formatter
    .formatToParts(date)
    .find((part) => part.type === "timeZoneName")?.value;

  if (!tzPart || tzPart === "GMT" || tzPart === "UTC") {
    return "+00:00";
  }

  const normalized = tzPart.replace("\u2212", "-");
  const match = normalized.match(/GMT([+-])(\d{1,2})(?::?(\d{2}))?/);
  if (!match) {
    // Fallback offset calculation using UTC delta
    const parts = getZonedNumericParts(date, timeZone);
    const asUtc = Date.UTC(
      parts.year,
      parts.month - 1,
      parts.day,
      parts.hour,
      parts.minute,
      parts.second
    );
    const diffMinutes = Math.round((asUtc - date.getTime()) / 60000);
    const sign = diffMinutes >= 0 ? "+" : "-";
    const absMin = Math.abs(diffMinutes);
    const hh = String(Math.floor(absMin / 60)).padStart(2, "0");
    const mm = String(absMin % 60).padStart(2, "0");
    return `${sign}${hh}:${mm}`;
  }

  const sign = match[1];
  const hh = match[2].padStart(2, "0");
  const mm = (match[3] || "00").padStart(2, "0");
  return `${sign}${hh}:${mm}`;
}

export function getTodayInTimeZone(timeZone = "Asia/Kolkata") {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch {
    return new Date().toISOString().slice(0, 10);
  }
}

/**
 * Convert a clinic-local date ("YYYY-MM-DD") and time ("HH:MM" or "HH:MM:SS")
 * into an explicit ISO-8601 timestamp with that clinic timezone's exact UTC offset.
 */
export function zonedLocalToIsoWithOffset(dateStr, timeStr, timeZone = "Asia/Kolkata") {
  if (!dateStr || !timeStr) {
    return { valid: false, error: "Date and time are required." };
  }
  const dateParts = dateStr.split("-").map(Number);
  const timeParts = timeStr.split(":").map(Number);
  if (dateParts.length !== 3 || timeParts.length < 2) {
    return { valid: false, error: "Invalid date or time format." };
  }

  const [year, month, day] = dateParts;
  const [hour, minute, second = 0] = timeParts;

  if (
    Number.isNaN(year) ||
    Number.isNaN(month) ||
    Number.isNaN(day) ||
    Number.isNaN(hour) ||
    Number.isNaN(minute) ||
    Number.isNaN(second)
  ) {
    return { valid: false, error: "Invalid date or time values." };
  }

  const calendarCheck = new Date(Date.UTC(year, month - 1, day));
  if (
    calendarCheck.getUTCFullYear() !== year ||
    calendarCheck.getUTCMonth() + 1 !== month ||
    calendarCheck.getUTCDate() !== day ||
    hour < 0 ||
    hour > 23 ||
    minute < 0 ||
    minute > 59
  ) {
    return { valid: false, error: "Invalid calendar date or time." };
  }

  const targetWallUtc = Date.UTC(year, month - 1, day, hour, minute, second);
  let candidateMs = targetWallUtc;

  for (let i = 0; i < 4; i += 1) {
    const rendered = getZonedNumericParts(new Date(candidateMs), timeZone);
    const renderedWallUtc = Date.UTC(
      rendered.year,
      rendered.month - 1,
      rendered.day,
      rendered.hour,
      rendered.minute,
      rendered.second
    );
    const delta = targetWallUtc - renderedWallUtc;
    if (delta === 0) break;
    candidateMs += delta;
  }

  const finalDate = new Date(candidateMs);
  const check = getZonedNumericParts(finalDate, timeZone);
  if (
    check.year !== year ||
    check.month !== month ||
    check.day !== day ||
    check.hour !== hour ||
    check.minute !== minute
  ) {
    return {
      valid: false,
      error: `Selected local time (${dateStr} ${timeStr}) is skipped in ${timeZone} due to a DST transition.`,
    };
  }

  const offset = getTimeZoneOffsetString(finalDate, timeZone);
  const hh = String(hour).padStart(2, "0");
  const mm = String(minute).padStart(2, "0");
  const ss = String(second).padStart(2, "0");

  return {
    valid: true,
    iso: `${dateStr}T${hh}:${mm}:${ss}${offset}`,
    utcDate: finalDate,
  };
}

export function isoToZonedDateAndTime(isoStr, timeZone = "Asia/Kolkata") {
  if (!isoStr) return { date: "", time: "" };
  const parsed = new Date(isoStr);
  if (Number.isNaN(parsed.getTime())) return { date: "", time: "" };

  const parts = getZonedNumericParts(parsed, timeZone);
  const date = `${String(parts.year).padStart(4, "0")}-${String(parts.month).padStart(2, "0")}-${String(parts.day).padStart(2, "0")}`;
  const time = `${String(parts.hour).padStart(2, "0")}:${String(parts.minute).padStart(2, "0")}`;
  return { date, time };
}

export function addMinutesToTimeString(timeStr, minutesToAdd) {
  if (!timeStr) return "";
  const [hStr, mStr] = timeStr.split(":");
  const h = Number(hStr);
  const m = Number(mStr);
  if (Number.isNaN(h) || Number.isNaN(m)) return "";
  const total = h * 60 + m + Number(minutesToAdd || 0);
  if (total >= 24 * 60 || total < 0) {
    return "";
  }
  const outH = String(Math.floor(total / 60)).padStart(2, "0");
  const outM = String(total % 60).padStart(2, "0");
  return `${outH}:${outM}`;
}

export function formatTime24Short(timeStr) {
  if (!timeStr) return "—";
  return timeStr.slice(0, 5);
}

export function formatZonedDate(isoStr, timeZone = "Asia/Kolkata") {
  if (!isoStr) return "—";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone,
      weekday: "short",
      month: "short",
      day: "numeric",
      year: "numeric",
    }).format(date);
  } catch {
    return isoStr.slice(0, 10);
  }
}

export function formatZonedTime(isoStr, timeZone = "Asia/Kolkata") {
  if (!isoStr) return "—";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone,
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    }).format(date);
  } catch {
    return isoStr.slice(11, 16);
  }
}

export function formatZonedDateTime(isoStr, timeZone = "Asia/Kolkata") {
  if (!isoStr) return "—";
  const date = new Date(isoStr);
  if (Number.isNaN(date.getTime())) return "—";
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone,
      month: "short",
      day: "numeric",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      hour12: true,
    }).format(date);
  } catch {
    return isoStr;
  }
}

export function formatCalendarDate(dateStr) {
  if (!dateStr) return "—";
  const [y, m, d] = dateStr.split("-").map(Number);
  if (!y || !m || !d) return dateStr;
  const utc = new Date(Date.UTC(y, m - 1, d, 12, 0, 0));
  return new Intl.DateTimeFormat("en-US", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
    year: "numeric",
  }).format(utc);
}
