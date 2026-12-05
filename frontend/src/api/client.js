import axios from "axios";

const DEFAULT_API_BASE_URL = "http://127.0.0.1:8000/api/v1";
const TOKEN_STORAGE_KEY = "vespera_clinic_access_token";
const TOKEN_EXPIRY_KEY = "vespera_clinic_token_expires_at";

let unauthorizedHandler = null;

export function getApiBaseUrl() {
  const configured = import.meta.env.VITE_API_BASE_URL;
  return (configured || DEFAULT_API_BASE_URL).replace(/\/+$/, "");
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

export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = handler;
}

export class ApiError extends Error {
  constructor(message, { status = 0, detail = null, fieldErrors = null } = {}) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.fieldErrors = fieldErrors;
  }
}

export function extractApiError(error) {
  if (error instanceof ApiError) return error;

  if (!error?.response) {
    return new ApiError(
      "Unable to reach the clinic API server. Check that the backend is running and CORS is configured.",
      { status: 0 }
    );
  }

  const { status, data } = error.response;
  const detail = data?.detail;

  if (typeof detail === "string" && detail.trim()) {
    return new ApiError(detail, { status, detail });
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
