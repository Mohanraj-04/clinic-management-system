import {
  clearStoredToken,
  extractApiError,
  getStoredToken,
  setStoredToken,
} from "../api/client";

describe("API client error parsing and token storage", () => {
  beforeEach(() => {
    window.localStorage.clear();
  });

  it("stores valid tokens and discards expired tokens", () => {
    setStoredToken("sample-jwt", 1800);
    expect(getStoredToken()).toBe("sample-jwt");

    window.localStorage.setItem(
      "vespera_clinic_token_expires_at",
      String(Date.now() - 1000)
    );
    expect(getStoredToken()).toBeNull();

    clearStoredToken();
    expect(getStoredToken()).toBeNull();
  });

  it("extracts string detail and FastAPI validation arrays", () => {
    const conflictErr = extractApiError({
      response: {
        status: 409,
        data: { detail: "Doctor has an overlapping appointment." },
      },
    });
    expect(conflictErr.status).toBe(409);
    expect(conflictErr.message).toBe("Doctor has an overlapping appointment.");

    const validationErr = extractApiError({
      response: {
        status: 422,
        data: {
          detail: [
            {
              loc: ["body", "consultation_duration_minutes"],
              msg: "Input should be greater than or equal to 5",
            },
          ],
        },
      },
    });
    expect(validationErr.status).toBe(422);
    expect(validationErr.fieldErrors).toEqual({
      consultation_duration_minutes: "Input should be greater than or equal to 5",
    });
  });
});
