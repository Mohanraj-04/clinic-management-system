export const CLINIC_ROLES = {
  OWNER: "owner",
  ADMIN: "admin",
  DOCTOR: "doctor",
  RECEPTIONIST: "receptionist",
};

export const ROLE_LABELS = {
  owner: "Owner",
  admin: "Admin",
  doctor: "Doctor",
  receptionist: "Receptionist",
};

export function isOwner(role) {
  return role === CLINIC_ROLES.OWNER;
}

export function isOwnerOrAdmin(role) {
  return role === CLINIC_ROLES.OWNER || role === CLINIC_ROLES.ADMIN;
}

export function canManagePatients(role) {
  return [
    CLINIC_ROLES.OWNER,
    CLINIC_ROLES.ADMIN,
    CLINIC_ROLES.RECEPTIONIST,
  ].includes(role);
}

export function canEditPatient(role) {
  return [
    CLINIC_ROLES.OWNER,
    CLINIC_ROLES.ADMIN,
    CLINIC_ROLES.DOCTOR,
    CLINIC_ROLES.RECEPTIONIST,
  ].includes(role);
}

export function canManageAppointments(role) {
  return [
    CLINIC_ROLES.OWNER,
    CLINIC_ROLES.ADMIN,
    CLINIC_ROLES.RECEPTIONIST,
  ].includes(role);
}

export function canTransitionAppointment(role, doctorMembershipId, actorMembershipId) {
  if (canManageAppointments(role)) return true;
  if (role === CLINIC_ROLES.DOCTOR && doctorMembershipId && actorMembershipId) {
    return Number(doctorMembershipId) === Number(actorMembershipId);
  }
  return false;
}

export function canEditDoctorSchedule(role, doctorMembershipId, actorMembershipId) {
  if (isOwnerOrAdmin(role)) return true;
  if (role === CLINIC_ROLES.DOCTOR && doctorMembershipId && actorMembershipId) {
    return Number(doctorMembershipId) === Number(actorMembershipId);
  }
  return false;
}
