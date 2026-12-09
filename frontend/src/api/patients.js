import { apiClient } from "./client";

export async function listPatients(clinicId) {
  const response = await apiClient.get(`/clinics/${clinicId}/patients`);
  return response.data;
}

export async function searchPatients(clinicId, { q = "", limit = 25, offset = 0 } = {}) {
  const cleanParams = { limit, offset };
  if (q && q.trim()) cleanParams.q = q.trim();
  const response = await apiClient.get(`/clinics/${clinicId}/patients/search`, {
    params: cleanParams,
  });
  return response.data;
}

export async function getPatient(clinicId, patientId) {
  const response = await apiClient.get(`/clinics/${clinicId}/patients/${patientId}`);
  return response.data;
}

export async function createPatient(clinicId, payload) {
  const response = await apiClient.post(`/clinics/${clinicId}/patients`, payload);
  return response.data;
}

export async function updatePatient(clinicId, patientId, payload) {
  const response = await apiClient.patch(
    `/clinics/${clinicId}/patients/${patientId}`,
    payload
  );
  return response.data;
}

export async function deactivatePatient(clinicId, patientId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/patients/${patientId}/deactivate`
  );
  return response.data;
}
