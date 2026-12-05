import { apiClient } from "./client";

export async function listClinicMembers(clinicId) {
  const response = await apiClient.get(`/clinics/${clinicId}/members`);
  return response.data;
}

export async function addClinicMember(clinicId, payload) {
  const response = await apiClient.post(`/clinics/${clinicId}/members`, payload);
  return response.data;
}

export async function updateClinicMemberRole(clinicId, membershipId, role) {
  const response = await apiClient.patch(
    `/clinics/${clinicId}/members/${membershipId}`,
    { role }
  );
  return response.data;
}

export async function deactivateClinicMember(clinicId, membershipId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/members/${membershipId}/deactivate`
  );
  return response.data;
}
