import { apiClient } from "./client";

export async function getClinicIntegrations(clinicId) {
  const response = await apiClient.get(`/clinics/${clinicId}/integrations`);
  return response.data;
}

export async function createApiKey(clinicId, payload) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/api-keys`,
    payload
  );
  return response.data;
}

export async function rotateApiKey(clinicId, keyId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/api-keys/${keyId}/rotate`
  );
  return response.data;
}

export async function revokeApiKey(clinicId, keyId) {
  const response = await apiClient.delete(
    `/clinics/${clinicId}/api-keys/${keyId}`
  );
  return response.data;
}

export async function updateClinicWebhook(clinicId, payload) {
  const response = await apiClient.put(`/clinics/${clinicId}/webhook`, payload);
  return response.data;
}

export async function testClinicWebhook(clinicId) {
  const response = await apiClient.post(`/clinics/${clinicId}/webhook/test`);
  return response.data;
}
