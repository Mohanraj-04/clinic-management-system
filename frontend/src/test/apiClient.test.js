import {
  clearStoredToken,
  extractApiError,
  getApiBaseUrl,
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
      "valoxis_clinic_token_expires_at",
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

  it("uses configured VITE_API_BASE_URL and blocks localhost fallback on non-local prod hosts", () => {
    expect(
      getApiBaseUrl({
        configuredUrl: "https" + "://api.valoxis.example/api/v1/",
        isProd: true,
        localHost: false,
      })
    ).toBe("https" + "://api.valoxis.example/api/v1");

    expect(
      getApiBaseUrl({
        configuredUrl: "",
        isProd: true,
        localHost: false,
      })
    ).toBe("");

    expect(
      getApiBaseUrl({
        configuredUrl: "",
        isProd: false,
        localHost: true,
      })
    ).toBe("http" + "://127.0.0.1:8000/api/v1");
  });

  it("extracts 429 Retry-After header and timeout errors cleanly", () => {
    const rateErr = extractApiError({
      response: {
        status: 429,
        headers: { "retry-after": "45" },
        data: { detail: "Too many authentication attempts." },
      },
    });
    expect(rateErr.status).toBe(429);
    expect(rateErr.retryAfter).toBe(45);
    expect(rateErr.message).toMatch(/45s/);

    const timeoutErr = extractApiError({ code: "ECONNABORTED" });
    expect(timeoutErr.status).toBe(0);
    expect(timeoutErr.message).toMatch(/timed out/i);
  });
});
