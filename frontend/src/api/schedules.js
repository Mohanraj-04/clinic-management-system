import { apiClient } from "./client";

export async function getDoctorAvailability(clinicId, doctorId) {
  const response = await apiClient.get(
    `/clinics/${clinicId}/doctors/${doctorId}/availability`
  );
  return response.data;
}

export async function putDoctorAvailability(clinicId, doctorId, periods) {
  const response = await apiClient.put(
    `/clinics/${clinicId}/doctors/${doctorId}/availability`,
    { periods }
  );
  return response.data;
}

export async function getDoctorTimeOff(clinicId, doctorId) {
  const response = await apiClient.get(
    `/clinics/${clinicId}/doctors/${doctorId}/time-off`
  );
  return response.data;
}

export async function createDoctorTimeOff(clinicId, doctorId, payload) {
  const response = await apiClient.post(
    `/clinics/${clinicId}/doctors/${doctorId}/time-off`,
    payload
  );
  return response.data;
}

export async function deleteDoctorTimeOff(clinicId, doctorId, timeOffId) {
  const response = await apiClient.delete(
    `/clinics/${clinicId}/doctors/${doctorId}/time-off/${timeOffId}`
  );
  return response.data;
}
