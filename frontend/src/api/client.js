import axios from "axios";

const DEFAULT_API_BASE_URL = "http" + "://127.0.0.1:8000/api/v1";
const TOKEN_STORAGE_KEY = "valoxis_clinic_access_token";
const TOKEN_EXPIRY_KEY = "valoxis_clinic_token_expires_at";

let unauthorizedHandler = null;

export function isLocalBrowserHost() {
  if (typeof window === "undefined") return true;
  const host = window.location?.hostname || "";
  return host === "localhost" || host === "127.0.0.1";
}

export function getApiBaseUrl({
  configuredUrl = import.meta.env.VITE_API_BASE_URL,
  isProd = import.meta.env.PROD,
  localHost = isLocalBrowserHost(),
} = {}) {
  const trimmed = (configuredUrl || "").trim();
  if (trimmed) {
    return trimmed.replace(/\/+$/, "");
  }
  if (isProd && !localHost) {
    return "";
  }
  return DEFAULT_API_BASE_URL;
}

export function getStoredToken() {
  const token = window.localStorage.getItem(TOKEN_STORAGE_KEY);
  const expiresAtRaw = window.localStorage.getItem(TOKEN_EXPIRY_KEY);
  if (!token) return null;

  if (expiresAtRaw) {
    const expiresAt = Number(expiresAtRaw);
    if (!Number.isNaN(expiresAt) && Date.now() >= expiresAt) {
      clearStoredToken();
      return null;
    }
  }
  return token;
}

export function setStoredToken(accessToken, expiresInSeconds) {
  window.localStorage.setItem(TOKEN_STORAGE_KEY, accessToken);
  if (typeof expiresInSeconds === "number" && expiresInSeconds > 0) {
    const expiresAt = Date.now() + expiresInSeconds * 1000;
    window.localStorage.setItem(TOKEN_EXPIRY_KEY, String(expiresAt));
  } else {
    window.localStorage.removeItem(TOKEN_EXPIRY_KEY);
  }
}

export function clearStoredToken() {
  window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  window.localStorage.removeItem(TOKEN_EXPIRY_KEY);
}

export function getStoredTokenExpiry() {
  const raw = window.localStorage.getItem(TOKEN_EXPIRY_KEY);
  if (!raw) return null;
  const parsed = Number(raw);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : null;
}

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
}

export class ApiError extends Error {
  constructor(
    message,
    {
      status = 0,
      detail = null,
      fieldErrors = null,
      retryAfter = null,
      code = null,
      candidates = null,
    } = {}
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.fieldErrors = fieldErrors;
    this.retryAfter = retryAfter;
    this.code = code;
    this.candidates = candidates;
  }
}

export function extractApiError(error) {
  if (error instanceof ApiError) return error;

  if (!error?.response) {
    if (error?.code === "ECONNABORTED") {
      return new ApiError(
        "The clinic API request timed out. Please check your connection and try again.",
        { status: 0 }
      );
    }
    return new ApiError(
      "Unable to reach the clinic API server. Check that the backend is running and CORS is configured.",
      { status: 0 }
    );
  }

  const { status, data, headers } = error.response;
  const detail = data?.detail;
  const rawRetryAfter = headers?.["retry-after"];
  const parsedRetryAfter = rawRetryAfter != null ? Number(rawRetryAfter) : NaN;
  const retryAfter =
    Number.isFinite(parsedRetryAfter) && parsedRetryAfter > 0
      ? Math.ceil(parsedRetryAfter)
      : null;

  if (status === 429) {
    const baseMsg =
      typeof detail === "string" && detail.trim()
        ? detail.trim()
        : "Too many requests. Please try again shortly.";
    const withWait =
      retryAfter && !baseMsg.toLowerCase().includes("second")
        ? `${baseMsg} Wait about ${retryAfter}s before retrying.`
        : baseMsg;
    return new ApiError(withWait, { status, detail, retryAfter });
  }

  if (typeof detail === "string" && detail.trim()) {
    return new ApiError(detail, { status, detail, retryAfter });
  }

  if (detail && typeof detail === "object" && !Array.isArray(detail) && detail.message) {
    return new ApiError(String(detail.message), {
      status,
      detail,
      retryAfter,
      code: detail.code || null,
      candidates: Array.isArray(detail.candidates) ? detail.candidates : null,
    });
  }

  if (Array.isArray(detail) && detail.length > 0) {
    const fieldErrors = {};
    const messages = [];
    for (const item of detail) {
      const msg = item?.msg || "Invalid value.";
      const loc = Array.isArray(item?.loc) ? item.loc : [];
      const fieldName = loc[loc.length - 1];
      if (typeof fieldName === "string" && fieldName !== "body") {
        fieldErrors[fieldName] = msg;
      }
      messages.push(
        typeof fieldName === "string" && fieldName !== "body"
          ? `${fieldName.replaceAll("_", " ")}: ${msg}`
          : msg
      );
    }
    return new ApiError(messages.join(" "), {
      status,
      detail,
      fieldErrors,
    });
  }

  return new ApiError(`Request failed with status ${status}.`, {
    status,
    detail: data,
  });
}

export const apiClient = axios.create({
  baseURL: getApiBaseUrl(),
  timeout: 15000,
  headers: {
    "Content-Type": "application/json",
  },
});

apiClient.interceptors.request.use((config) => {
  if (!config.baseURL) {
    return Promise.reject(
      new ApiError(
        "Frontend API URL (VITE_API_BASE_URL) is not configured for this deployment.",
        { status: 0 }
      )
    );
  }
  const token = getStoredToken();
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  } else if (config.headers?.Authorization) {
    delete config.headers.Authorization;
  }
  return config;
});

apiClient.interceptors.response.use(
  (response) => response,
  (error) => {
    const parsed = extractApiError(error);
    const requestUrl = error?.config?.url || "";
    const isAuthEndpoint =
      requestUrl.includes("/auth/login") || requestUrl.includes("/auth/register");

    if (parsed.status === 401 && !isAuthEndpoint) {
      clearStoredToken();
      if (typeof unauthorizedHandler === "function") {
        unauthorizedHandler(parsed);
      }
    }

    return Promise.reject(parsed);
  }
);
