import { useCallback, useEffect, useMemo, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
  Info,
  Plus,
  ShieldAlert,
  UserMinus,
  UserPlus,
} from "lucide-react";
import { deactivateClinic, updateClinic } from "../api/clinics";
import {
  addClinicMember,
  deactivateClinicMember,
  listClinicMembers,
  updateClinicMemberRole,
} from "../api/members";
import { IntegrationsSection } from "../components/settings/IntegrationsSection";
import { RoleBadge } from "../components/ui/Badge";
import { Button } from "../components/ui/Button";
import { Card, CardHeader } from "../components/ui/Card";
import { ConfirmDialog } from "../components/ui/ConfirmDialog";
import {
  ErrorAlert,
  LoadingState,
  PageHeader,
} from "../components/ui/Feedback";
import { Input, Select, Textarea } from "../components/ui/FormFields";
import { Modal } from "../components/ui/Modal";
import { useClinic } from "../context/ClinicContext";
import { useToast } from "../context/ToastContext";
import { getSupportedTimezones } from "../utils/datetime";
import { CLINIC_ROLES, isOwner, isOwnerOrAdmin } from "../utils/permissions";
import {
  validateClinicSlug,
  validateEmail,
  validateIanaTimeZone,
  validatePhoneOptional,
} from "../utils/validators";

export function SettingsPage() {
  const {
    clinic,
    clinicId,
    membership,
    role,
    refreshClinic,
    forgetClinic,
  } = useClinic();
  const { showToast } = useToast();
  const navigate = useNavigate();

  const canManage = isOwnerOrAdmin(role);
  const userIsOwner = isOwner(role);
  const timezones = useMemo(() => getSupportedTimezones(), []);

  // Clinic profile form state
  const [name, setName] = useState(clinic?.name || "");
  const [slug, setSlug] = useState(clinic?.slug || "");
  const [timezone, setTimezone] = useState(clinic?.timezone || "Asia/Kolkata");
  const [defaultCountryCode, setDefaultCountryCode] = useState(
    clinic?.default_country_code || ""
  );
  const [email, setEmail] = useState(clinic?.email || "");
  const [phone, setPhone] = useState(clinic?.phone || "");
  const [address, setAddress] = useState(clinic?.address || "");
  const [clinicErrors, setClinicErrors] = useState({});
  const [clinicSaveError, setClinicSaveError] = useState(null);
  const [savingClinic, setSavingClinic] = useState(false);

  // Members state
  const [members, setMembers] = useState([]);
  const [loadingMembers, setLoadingMembers] = useState(true);
  const [membersError, setMembersError] = useState(null);
  const [updatingRoleId, setUpdatingRoleId] = useState(null);

  // Add member modal
  const [addModalOpen, setAddModalOpen] = useState(false);
  const [memberEmail, setMemberEmail] = useState("");
  const [memberRole, setMemberRole] = useState(CLINIC_ROLES.RECEPTIONIST);
  const [addMemberError, setAddMemberError] = useState(null);
  const [addingMember, setAddingMember] = useState(false);

  // Confirm member deactivate
  const [deactivateTarget, setDeactivateTarget] = useState(null);
  const [deactivatingMember, setDeactivatingMember] = useState(false);
  const [deactivateMemberError, setDeactivateMemberError] = useState(null);

  // Confirm clinic deactivate
  const [deactivateClinicOpen, setDeactivateClinicOpen] = useState(false);
  const [deactivatingClinic, setDeactivatingClinic] = useState(false);
  const [deactivateClinicError, setDeactivateClinicError] = useState(null);

  useEffect(() => {
    if (!clinic) return;
    setName(clinic.name || "");
    setSlug(clinic.slug || "");
    setTimezone(clinic.timezone || "Asia/Kolkata");
    setDefaultCountryCode(clinic.default_country_code || "");
    setEmail(clinic.email || "");
    setPhone(clinic.phone || "");
    setAddress(clinic.address || "");
  }, [clinic]);

  const loadMembers = useCallback(async () => {
    if (!clinicId) return;
    setLoadingMembers(true);
    setMembersError(null);
    try {
      const data = await listClinicMembers(clinicId);
      setMembers(data);
    } catch (err) {
      setMembersError(err?.message || "Failed to load clinic members.");
    } finally {
      setLoadingMembers(false);
    }
  }, [clinicId]);

  useEffect(() => {
    loadMembers();
  }, [loadMembers]);

  const handleSaveClinic = async (event) => {
    event.preventDefault();
    if (!canManage) return;
    setClinicSaveError(null);

    const errors = {};
    if (!name.trim()) errors.name = "Clinic name is required.";
    const slugErr = validateClinicSlug(slug);
    if (slugErr) errors.slug = slugErr;
    const tzErr = validateIanaTimeZone(timezone);
    if (tzErr) errors.timezone = tzErr;
    if (email.trim()) {
      const emailErr = validateEmail(email);
      if (emailErr) errors.email = emailErr;
    }
    const phoneErr = validatePhoneOptional(phone);
    if (phoneErr) errors.phone = phoneErr;

    if (Object.keys(errors).length > 0) {
      setClinicErrors(errors);
      return;
    }

    setClinicErrors({});
    setSavingClinic(true);
    try {
      await updateClinic(clinicId, {
        name: name.trim(),
        slug: slug.trim().toLowerCase(),
        timezone: timezone.trim(),
        default_country_code: defaultCountryCode || null,
        email: email.trim() || null,
        phone: phone.trim() || null,
        address: address.trim() || null,
      });
      await refreshClinic();
      showToast("Clinic settings updated.");
    } catch (err) {
      if (err?.fieldErrors) setClinicErrors(err.fieldErrors);
      setClinicSaveError(err?.message || "Failed to update clinic settings.");
    } finally {
      setSavingClinic(false);
    }
  };

  const handleAddMember = async (event) => {
    event.preventDefault();
    setAddMemberError(null);
    const emailErr = validateEmail(memberEmail);
    if (emailErr) {
      setAddMemberError(emailErr);
      return;
    }
    setAddingMember(true);
    try {
      await addClinicMember(clinicId, {
        email: memberEmail.trim(),
        role: memberRole,
      });
      setAddModalOpen(false);
      setMemberEmail("");
      setMemberRole(CLINIC_ROLES.RECEPTIONIST);
      await loadMembers();
      showToast("Clinic member added.");
    } catch (err) {
      setAddMemberError(err?.message || "Unable to add clinic member.");
    } finally {
      setAddingMember(false);
    }
  };

  const handleRoleChange = async (member, nextRole) => {
    if (nextRole === member.role) return;
    setMembersError(null);
    setUpdatingRoleId(member.id);
    try {
      await updateClinicMemberRole(clinicId, member.id, nextRole);
      await loadMembers();
      showToast(`Updated ${member.user.full_name} to ${nextRole}.`);
    } catch (err) {
      setMembersError(err?.message || "Failed to update member role.");
    } finally {
      setUpdatingRoleId(null);
    }
  };

  const handleConfirmDeactivateMember = async () => {
    if (!deactivateTarget) return;
    setDeactivateMemberError(null);
    setDeactivatingMember(true);
    try {
      await deactivateClinicMember(clinicId, deactivateTarget.id);
      setDeactivateTarget(null);
      await loadMembers();
      showToast("Clinic membership deactivated.");
    } catch (err) {
      setDeactivateMemberError(
        err?.message || "Failed to deactivate member."
      );
    } finally {
      setDeactivatingMember(false);
    }
  };

  const handleConfirmDeactivateClinic = async () => {
    setDeactivateClinicError(null);
    setDeactivatingClinic(true);
    try {
      await deactivateClinic(clinicId);
      forgetClinic(clinicId);
      showToast("Clinic deactivated.");
      navigate("/clinics/select", { replace: true });
    } catch (err) {
      setDeactivateClinicError(err?.message || "Unable to deactivate clinic.");
    } finally {
      setDeactivatingClinic(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings & Team"
        subtitle={`Manage ${clinic?.name} configuration, timezone, and clinic memberships.`}
      />

      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6 items-start">
        {/* Clinic Profile */}
        <Card className="lg:col-span-5">
          <CardHeader
            title="Clinic profile"
            description={`Clinic ID #${clinic?.id} · Active status verified`}
          />
          <form onSubmit={handleSaveClinic} noValidate className="p-5 space-y-4">
            {!canManage ? (
              <div className="flex items-start gap-2 text-xs text-slate-600 bg-slate-50 border border-slate-200 rounded-md px-3 py-2.5">
                <Info className="w-4 h-4 text-slate-400 shrink-0 mt-0.5" />
                <span>
                  Only clinic owners and admins can edit clinic settings.
                </span>
              </div>
            ) : null}

            {clinicSaveError ? (
              <ErrorAlert
                message={clinicSaveError}
                onDismiss={() => setClinicSaveError(null)}
              />
            ) : null}

            <Input
              label="Clinic name"
              required
              disabled={!canManage}
              value={name}
              onChange={(e) => setName(e.target.value)}
              error={clinicErrors.name}
            />

            <Input
              label="Slug"
              required
              disabled={!canManage}
              value={slug}
              onChange={(e) => setSlug(e.target.value.toLowerCase())}
              error={clinicErrors.slug}
            />

            <div className="space-y-1.5">
              <label
                htmlFor="settings-clinic-timezone"
                className="block text-xs font-medium text-slate-700"
              >
                Clinic timezone <span className="text-rose-600">*</span>
              </label>
              <input
                id="settings-clinic-timezone"
                list="settings-iana-timezones"
                disabled={!canManage}
                value={timezone}
                onChange={(e) => setTimezone(e.target.value)}
                className="w-full h-9 px-3 text-sm bg-white text-slate-900 border border-slate-200 hover:border-slate-300 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700 disabled:bg-slate-50 disabled:text-slate-500"
              />
              <datalist id="settings-iana-timezones">
                {timezones.map((tz) => (
                  <option key={tz} value={tz} />
                ))}
              </datalist>
              {clinicErrors.timezone ? (
                <p className="text-xs text-rose-600">{clinicErrors.timezone}</p>
              ) : (
                <p className="text-xs text-slate-500">
                  Timezone changes are rejected once availability, time-off, or
                  appointments exist.
                </p>
              )}
            </div>

            <Select
              label="Default phone country code"
              disabled={!canManage}
              value={defaultCountryCode}
              onChange={(e) => setDefaultCountryCode(e.target.value)}
              error={clinicErrors.default_country_code}
              hint="Normalizes national-format phone inputs when +country code is omitted."
            >
              <option value="">None (require +country code)</option>
              <option value="IN">IN — India (+91)</option>
              <option value="US">US — United States (+1)</option>
              <option value="CA">CA — Canada (+1)</option>
              <option value="GB">GB — United Kingdom (+44)</option>
              <option value="SG">SG — Singapore (+65)</option>
              <option value="AE">AE — UAE (+971)</option>
              <option value="AU">AU — Australia (+61)</option>
              <option value="DE">DE — Germany (+49)</option>
            </Select>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
              <Input
                label="Email"
                type="email"
                disabled={!canManage}
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                error={clinicErrors.email}
              />
              <Input
                label="Phone"
                type="tel"
                disabled={!canManage}
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                error={clinicErrors.phone}
              />
            </div>

            <Textarea
              label="Address"
              rows={2}
              disabled={!canManage}
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              error={clinicErrors.address}
            />

            {canManage ? (
              <div className="pt-1 flex justify-end">
                <Button type="submit" loading={savingClinic}>
                  Save clinic details
                </Button>
              </div>
            ) : null}
          </form>
        </Card>

        {/* Team Members */}
        <div className="lg:col-span-7 space-y-6">
          <Card>
            <CardHeader
              title="Clinic team & memberships"
              description="Active members with access to this clinic workspace."
              action={
                canManage ? (
                  <Button
                    size="sm"
                    onClick={() => {
                      setMemberEmail("");
                      setMemberRole(CLINIC_ROLES.RECEPTIONIST);
                      setAddMemberError(null);
                      setAddModalOpen(true);
                    }}
                  >
                    <UserPlus className="w-3.5 h-3.5" />
                    Add member
                  </Button>
                ) : null
              }
            />

            <div className="p-5 space-y-4">
              {membersError ? (
                <ErrorAlert
                  message={membersError}
                  onDismiss={() => setMembersError(null)}
                />
              ) : null}

              {loadingMembers ? (
                <LoadingState label="Loading team members..." />
              ) : (
                <div className="overflow-x-auto -mx-5">
                  <table className="w-full text-left border-collapse">
                    <thead>
                      <tr className="border-y border-slate-200 bg-slate-50/80 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                        <th className="py-2.5 px-5">Member</th>
                        <th className="py-2.5 px-3">Role</th>
                        <th className="py-2.5 px-5 text-right">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-200 text-sm">
                      {members.map((item) => {
                        const isSelf = item.id === membership?.id;
                        const targetIsOwner =
                          item.role === CLINIC_ROLES.OWNER;
                        const canModifyTarget =
                          canManage &&
                          !isSelf &&
                          (userIsOwner || !targetIsOwner);

                        return (
                          <tr key={item.id} className="hover:bg-slate-50/60">
                            <td className="py-3 px-5">
                              <div className="flex items-center gap-2">
                                <span className="font-medium text-slate-900">
                                  {item.user.full_name}
                                </span>
                                {isSelf ? (
                                  <span className="text-[11px] font-medium text-teal-700 bg-teal-50 px-1.5 py-0.5 rounded">
                                    You
                                  </span>
                                ) : null}
                              </div>
                              <p className="text-xs text-slate-500">
                                {item.user.email} · Member #{item.id}
                              </p>
                            </td>
                            <td className="py-3 px-3">
                              {canModifyTarget ? (
                                <select
                                  aria-label={`Role for ${item.user.full_name}`}
                                  value={item.role}
                                  disabled={
                                    updatingRoleId === item.id ||
                                    (deactivatingMember &&
                                      deactivateTarget?.id === item.id)
                                  }
                                  onChange={(e) =>
                                    handleRoleChange(item, e.target.value)
                                  }
                                  className="h-8 px-2 text-xs font-medium bg-white text-slate-800 border border-slate-200 rounded-md focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700"
                                >
                                  {userIsOwner ? (
                                    <option value={CLINIC_ROLES.OWNER}>
                                      Owner
                                    </option>
                                  ) : null}
                                  <option value={CLINIC_ROLES.ADMIN}>
                                    Admin
                                  </option>
                                  <option value={CLINIC_ROLES.DOCTOR}>
                                    Doctor
                                  </option>
                                  <option value={CLINIC_ROLES.RECEPTIONIST}>
                                    Receptionist
                                  </option>
                                </select>
                              ) : (
                                <RoleBadge role={item.role} />
                              )}
                            </td>
                            <td className="py-3 px-5 text-right">
                              {canModifyTarget ? (
                                <Button
                                  variant="ghost"
                                  size="xs"
                                  disabled={updatingRoleId === item.id}
                                  className="text-rose-700 hover:text-rose-800 hover:bg-rose-50"
                                  onClick={() => {
                                    setDeactivateMemberError(null);
                                    setDeactivateTarget(item);
                                  }}
                                >
                                  <UserMinus className="w-3.5 h-3.5" />
                                  Deactivate
                                </Button>
                              ) : (
                                <span className="text-xs text-slate-400">
                                  {isSelf ? "Current session" : "Restricted"}
                                </span>
                              )}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}

              <p className="text-xs text-slate-500">
                Only active members are listed. Adding a member requires an
                existing registered account; deactivated memberships cannot be
                reactivated via the current API.
              </p>
            </div>
          </Card>

          {canManage ? <IntegrationsSection /> : null}

          {userIsOwner ? (
            <Card className="border-rose-200">
              <div className="p-5 flex flex-col sm:flex-row sm:items-center justify-between gap-4">
                <div className="flex items-start gap-3">
                  <div className="w-8 h-8 rounded-md bg-rose-50 border border-rose-200 flex items-center justify-center text-rose-600 shrink-0">
                    <ShieldAlert className="w-4 h-4" />
                  </div>
                  <div>
                    <h3 className="text-sm font-semibold text-slate-900">
                      Deactivate clinic workspace
                    </h3>
                    <p className="text-xs text-slate-500 mt-0.5">
                      Soft-deactivates this clinic and prevents future access
                      while preserving historical records.
                    </p>
                  </div>
                </div>
                <Button
                  variant="dangerOutline"
                  size="sm"
                  onClick={() => {
                    setDeactivateClinicError(null);
                    setDeactivateClinicOpen(true);
                  }}
                >
                  Deactivate clinic
                </Button>
              </div>
            </Card>
          ) : null}
        </div>
      </div>

      {/* Add Member Modal */}
      <Modal
        open={addModalOpen}
        onClose={() => {
          if (!addingMember) setAddModalOpen(false);
        }}
        title="Add clinic member"
        description="Assign an existing registered user account to this clinic."
        size="sm"
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setAddModalOpen(false)}
              disabled={addingMember}
            >
              Cancel
            </Button>
            <Button type="submit" form="add-member-form" loading={addingMember}>
              <Plus className="w-3.5 h-3.5" />
              Add member
            </Button>
          </>
        }
      >
        <form
          id="add-member-form"
          onSubmit={handleAddMember}
          noValidate
          className="space-y-4"
        >
          {addMemberError ? (
            <ErrorAlert
              message={addMemberError}
              onDismiss={() => setAddMemberError(null)}
            />
          ) : null}

          <Input
            label="User email"
            type="email"
            required
            placeholder="staff@clinic.org"
            hint="The user must already be registered in the system."
            value={memberEmail}
            onChange={(e) => setMemberEmail(e.target.value)}
          />

          <Select
            label="Clinic role"
            required
            value={memberRole}
            onChange={(e) => setMemberRole(e.target.value)}
          >
            <option value={CLINIC_ROLES.RECEPTIONIST}>Receptionist</option>
            <option value={CLINIC_ROLES.DOCTOR}>Doctor</option>
            <option value={CLINIC_ROLES.ADMIN}>Admin</option>
            {userIsOwner ? (
              <option value={CLINIC_ROLES.OWNER}>Owner</option>
            ) : null}
          </Select>
        </form>
      </Modal>

      {/* Deactivate Member Confirmation */}
      <ConfirmDialog
        open={Boolean(deactivateTarget)}
        onClose={() => setDeactivateTarget(null)}
        onConfirm={handleConfirmDeactivateMember}
        loading={deactivatingMember}
        error={deactivateMemberError}
        title="Deactivate clinic membership"
        confirmLabel="Deactivate member"
        message={
          deactivateTarget
            ? `Remove ${deactivateTarget.user.full_name} (${deactivateTarget.user.email}) from active access to ${clinic?.name}?`
            : ""
        }
      />

      {/* Deactivate Clinic Confirmation */}
      <ConfirmDialog
        open={deactivateClinicOpen}
        onClose={() => setDeactivateClinicOpen(false)}
        onConfirm={handleConfirmDeactivateClinic}
        loading={deactivatingClinic}
        error={deactivateClinicError}
        title="Deactivate clinic"
        confirmLabel="Deactivate clinic"
        message={`Are you sure you want to deactivate ${clinic?.name}? Staff will no longer be able to access or manage this clinic workspace.`}
      />
    </div>
  );
}
