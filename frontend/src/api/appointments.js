import { apiClient } from "./client";

export async function listAppointments(clinicId, params = {}) {
  const cleanParams = {};
  if (params.date) cleanParams.date = params.date;
  if (params.starts_after) cleanParams.starts_after = params.starts_after;
  if (params.doctor_id) cleanParams.doctor_id = params.doctor_id;
  if (params.patient_id) cleanParams.patient_id = params.patient_id;
  if (params.status) cleanParams.status = params.status;
  if (params.order) cleanParams.order = params.order;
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

export async function getTodayQueue(clinicId, params = {}) {
  const cleanParams = {};
  if (params.doctor_id) cleanParams.doctor_id = params.doctor_id;
  const response = await apiClient.get(
    `/clinics/${clinicId}/appointments/queue/today`,
    { params: cleanParams }
  );
  return response.data;
}

export async function walkInAppointment(clinicId, payload) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/walk-in`,
    payload
  );
  return response.data;
}

export async function checkInAppointment(clinicId, appointmentId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/${appointmentId}/check-in`
  );
  return response.data;
}

export async function startConsultation(clinicId, appointmentId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/${appointmentId}/start-consultation`
  );
  return response.data;
}

export async function completeAppointment(clinicId, appointmentId) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/${appointmentId}/complete`
  );
  return response.data;
}

export async function collectAppointmentPayment(clinicId, appointmentId, payload) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/appointments/${appointmentId}/collect-payment`,
    payload
  );
  return response.data;
}
