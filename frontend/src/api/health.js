import { apiClient } from "./client";

export async function fetchApiHealth() {
  const response = await apiClient.get("/health");
  return response.data;
}

export async function fetchDbHealth() {
  const response = await apiClient.get("/health/db");
  return response.data;
}
