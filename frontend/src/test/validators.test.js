import {
  slugifyName,
  validateClinicSlug,
  validateDateOfBirthOptional,
  validateEmail,
  validateIanaTimeZone,
  validatePhoneOptional,
} from "../utils/validators";

describe("validators matching backend schemas", () => {
  it("validates email format", () => {
    expect(validateEmail("")).toBe("Email is required.");
    expect(validateEmail("bad-email")).toBe("Enter a valid email address.");
    expect(validateEmail("doctor@clinic.org")).toBeNull();
  });

  it("validates optional phone numbers (7-15 digits)", () => {
    expect(validatePhoneOptional("")).toBeNull();
    expect(validatePhoneOptional("123")).toBe(
      "Phone number must contain between 7 and 15 digits."
    );
    expect(validatePhoneOptional("+91 98765 43210")).toBeNull();
  });

  it("validates clinic slugs and slugify helper", () => {
    expect(slugifyName("Sunrise Medical Clinic")).toBe("sunrise-medical-clinic");
    expect(validateClinicSlug("sunrise-clinic")).toBeNull();
    expect(validateClinicSlug("Invalid_Slug!")).toMatch(/lowercase letters/i);
  });

  it("rejects out-of-range dates of birth", () => {
    expect(validateDateOfBirthOptional("1899-12-31")).toMatch(/1900-01-01/);
    expect(validateDateOfBirthOptional("2999-01-01")).toMatch(/future/);
    expect(validateDateOfBirthOptional("1990-05-12", "Asia/Kolkata")).toBeNull();
  });

  it("validates IANA timezone strings", () => {
    expect(validateIanaTimeZone("")).toMatch(/required/i);
    expect(validateIanaTimeZone("Mars/Olympus")).toMatch(/valid IANA/i);
    expect(validateIanaTimeZone("America/New_York")).toBeNull();
  });
});
