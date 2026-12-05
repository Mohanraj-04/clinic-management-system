import { apiClient } from "./client";

export async function listAppointments(clinicId, params = {}) {
  const cleanParams = {};
  if (params.date) cleanParams.date = params.date;
  if (params.doctor_id) cleanParams.doctor_id = params.doctor_id;
  if (params.patient_id) cleanParams.patient_id = params.patient_id;
  if (params.status) cleanParams.status = params.status;
  if (params.limit != null) cleanParams.limit = params.limit;
  if (params.offset != null) cleanParams.offset = params.offset;

  const response = await apiClient.get(`/clinics/${clinicId}/appointments`, {
    params: cleanParams,
  });
  return response.data;
}

export async function getAppointment(clinicId, appointmentId) {
  const response = await apiClient.get(
    `/clinics/${clinicId}/appointments/${appointmentId}`
  );
  return response.data;
}

export async function createAppointment(clinicId, payload) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments`,
    payload
  );
  return response.data;
}

export async function updateAppointment(clinicId, appointmentId, payload) {
  const response = await apiClient.patch(
    `/clinics/${clinicId}/appointments/${appointmentId}`,
    payload
  );
  return response.data;
}

export async function cancelAppointment(clinicId, appointmentId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/${appointmentId}/cancel`
  );
  return response.data;
}

export async function updateAppointmentStatus(clinicId, appointmentId, status) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/${appointmentId}/status`,
    { status }
  );
  return response.data;
}
