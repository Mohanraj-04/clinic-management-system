import { apiClient } from "./client";

export async function loginUser({ email, password }) {
  const response = await apiClient.post("/auth/login", { email, password });
  return response.data;
}

export async function registerUser({ email, full_name, password }) {
  const response = await apiClient.post("/auth/register", {
    email,
    full_name,
    password,
  });
  return response.data;
}

export async function fetchCurrentUser() {
  const response = await apiClient.get("/auth/me");
  return response.data;
}
