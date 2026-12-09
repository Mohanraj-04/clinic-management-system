import { apiClient } from "./client";

export async function listUserClinics() {
  const response = await apiClient.get("/clinics");
  return response.data;
}

export async function createClinic(payload) {
  const response = await apiClient.post("/clinics", payload);
  return response.data;
}

export async function getClinic(clinicId) {
  const response = await apiClient.get(`/clinics/${clinicId}`);
  return response.data;
}

export async function updateClinic(clinicId, payload) {
  const response = await apiClient.patch(`/clinics/${clinicId}`, payload);
  return response.data;
}

export async function deactivateClinic(clinicId) {
  const response = await apiClient.post(`/clinics/${clinicId}/deactivate`);
  return response.data;
}
