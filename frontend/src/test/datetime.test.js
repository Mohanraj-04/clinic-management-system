import {
  addMinutesToTimeString,
  getWeekdayLabel,
  isoToZonedDateAndTime,
  zonedLocalToIsoWithOffset,
} from "../utils/datetime";

describe("datetime clinic timezone helpers", () => {
  it("converts Asia/Kolkata local wall-clock time to ISO with +05:30 offset", () => {
    const res = zonedLocalToIsoWithOffset("2027-01-04", "10:00", "Asia/Kolkata");
    expect(res.valid).toBe(true);
    expect(res.iso).toBe("2027-01-04T10:00:00+05:30");
    expect(res.utcDate.toISOString()).toBe("2027-01-04T04:30:00.000Z");
  });

  it("handles winter EST (-05:00) and summer EDT (-04:00) offsets in America/New_York", () => {
    const winter = zonedLocalToIsoWithOffset(
      "2027-01-15",
      "09:30",
      "America/New_York"
    );
    expect(winter.valid).toBe(true);
    expect(winter.iso).toBe("2027-01-15T09:30:00-05:00");

    const summer = zonedLocalToIsoWithOffset(
      "2027-07-15",
      "09:30",
      "America/New_York"
    );
    expect(summer.valid).toBe(true);
    expect(summer.iso).toBe("2027-07-15T09:30:00-04:00");
  });

  it("rejects nonexistent spring-forward DST wall-clock time", () => {
    // America/New_York springs forward 2027-03-14 at 02:00 -> 03:00
    const skipped = zonedLocalToIsoWithOffset(
      "2027-03-14",
      "02:30",
      "America/New_York"
    );
    expect(skipped.valid).toBe(false);
    expect(skipped.error).toMatch(/DST transition/i);
  });

  it("round-trips UTC ISO timestamps into clinic-local date and time", () => {
    const roundTrip = isoToZonedDateAndTime(
      "2027-01-04T04:30:00Z",
      "Asia/Kolkata"
    );
    expect(roundTrip).toEqual({ date: "2027-01-04", time: "10:00" });
  });

  it("maps Python weekday integers 0..6 to Monday..Sunday", () => {
    expect(getWeekdayLabel(0)).toBe("Monday");
    expect(getWeekdayLabel(6)).toBe("Sunday");
    expect(addMinutesToTimeString("09:45", 30)).toBe("10:15");
    expect(addMinutesToTimeString("23:45", 30)).toBe("");
  });

  it("rejects impossible calendar rollover dates distinctly from DST transitions", () => {
    const invalidCal = zonedLocalToIsoWithOffset(
      "2026-02-31",
      "10:00",
      "Asia/Kolkata"
    );
    expect(invalidCal.valid).toBe(false);
    expect(invalidCal.error).toMatch(/Invalid calendar date/i);
  });
});
