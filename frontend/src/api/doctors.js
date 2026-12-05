import { apiClient } from "./client";

export async function listDoctors(clinicId) {
  const response = await apiClient.get(`/clinics/${clinicId}/doctors`);
  return response.data;
}

export async function getDoctor(clinicId, doctorId) {
  const response = await apiClient.get(`/clinics/${clinicId}/doctors/${doctorId}`);
  return response.data;
}

export async function createDoctor(clinicId, payload) {
  const response = await apiClient.post(`/clinics/${clinicId}/doctors`, payload);
  return response.data;
}

export async function updateDoctor(clinicId, doctorId, payload) {
  const response = await apiClient.patch(
    `/clinics/${clinicId}/doctors/${doctorId}`,
    payload
  );
  return response.data;
}

export async function deactivateDoctor(clinicId, doctorId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/doctors/${doctorId}/deactivate`
  );
  return response.data;
}
