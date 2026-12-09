import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { createClinic, getClinic, listUserClinics } from "../api/clinics";
import { listClinicMembers } from "../api/members";
import { useAuth } from "./AuthContext";

const WORKSPACES_STORAGE_KEY = "valoxis_clinic_workspaces_v1";

const ClinicContext = createContext(null);

function readWorkspaceStore() {
  try {
    const raw = window.localStorage.getItem(WORKSPACES_STORAGE_KEY);
    return raw ? JSON.parse(raw) : {};
  } catch {
    return {};
  }
}

function writeWorkspaceStore(store) {
  try {
    window.localStorage.setItem(WORKSPACES_STORAGE_KEY, JSON.stringify(store));
  } catch {
    // Ignore storage quota errors
  }
}

function readUserWorkspaces(userId) {
  if (!userId) return { activeClinicId: null, clinics: [] };
  const store = readWorkspaceStore();
  const entry = store[String(userId)];
  if (!entry || typeof entry !== "object") {
    return { activeClinicId: null, clinics: [] };
  }
  return {
    activeClinicId: entry.activeClinicId || null,
    clinics: Array.isArray(entry.clinics) ? entry.clinics : [],
  };
}

function saveUserWorkspaces(userId, nextState) {
  if (!userId) return;
  const store = readWorkspaceStore();
  store[String(userId)] = nextState;
  writeWorkspaceStore(store);
}

export function ClinicProvider({ children }) {
  const { user, isAuthenticated } = useAuth();
  const [clinic, setClinic] = useState(null);
  const [membership, setMembership] = useState(null);
  const [availableClinics, setAvailableClinics] = useState([]);
  const [isLoadingAvailableClinics, setIsLoadingAvailableClinics] =
    useState(false);
  const [availableClinicsError, setAvailableClinicsError] = useState(null);
  const [rememberedClinics, setRememberedClinics] = useState([]);
  const [isLoadingClinic, setIsLoadingClinic] = useState(false);
  const [clinicError, setClinicError] = useState(null);

  const refreshAvailableClinics = useCallback(async () => {
    if (!isAuthenticated || !user) {
      setAvailableClinics([]);
      setAvailableClinicsError(null);
      setIsLoadingAvailableClinics(false);
      return [];
    }
    setIsLoadingAvailableClinics(true);
    setAvailableClinicsError(null);
    try {
      const items = await listUserClinics();
      const safeItems = Array.isArray(items) ? items : [];
      setAvailableClinics(safeItems);
      return safeItems;
    } catch (err) {
      setAvailableClinics([]);
      setAvailableClinicsError(
        err?.message || "Unable to load your clinic memberships."
      );
      return [];
    } finally {
      setIsLoadingAvailableClinics(false);
    }
  }, [isAuthenticated, user]);

  const upsertRememberedClinic = useCallback(
    (userId, clinicObj, userMembership) => {
      const current = readUserWorkspaces(userId);
      const summary = {
        id: clinicObj.id,
        name: clinicObj.name,
        slug: clinicObj.slug,
        timezone: clinicObj.timezone,
        role: userMembership?.role || null,
      };
      const filtered = current.clinics.filter((c) => c.id !== clinicObj.id);
      const updated = {
        activeClinicId: clinicObj.id,
        clinics: [summary, ...filtered].slice(0, 12),
      };
      saveUserWorkspaces(userId, updated);
      setRememberedClinics(updated.clinics);
    },
    []
  );

  const loadClinicById = useCallback(
    async (clinicId, targetUser = user) => {
      if (!targetUser || !clinicId) return null;
      setIsLoadingClinic(true);
      setClinicError(null);
      try {
        const [clinicData, members] = await Promise.all([
          getClinic(clinicId),
          listClinicMembers(clinicId),
        ]);
        const myMembership =
          members.find((item) => item.user_id === targetUser.id) || null;
        if (!myMembership) {
          throw new Error("Active clinic membership could not be resolved.");
        }
        setClinic(clinicData);
        setMembership(myMembership);
        upsertRememberedClinic(targetUser.id, clinicData, myMembership);
        return { clinic: clinicData, membership: myMembership };
      } catch (err) {
        setClinic(null);
        setMembership(null);
        const existing = readUserWorkspaces(targetUser.id);
        const shouldForget = err?.status === 403 || err?.status === 404;
        const nextClinics = shouldForget
          ? existing.clinics.filter((c) => c.id !== Number(clinicId))
          : existing.clinics;
        saveUserWorkspaces(targetUser.id, {
          activeClinicId: null,
          clinics: nextClinics,
        });
        setRememberedClinics(nextClinics);
        setClinicError(
          err?.message || "Unable to access this clinic workspace."
        );
        throw err;
      } finally {
        setIsLoadingClinic(false);
      }
    },
    [upsertRememberedClinic, user]
  );

  useEffect(() => {
    if (!isAuthenticated || !user) {
      setClinic(null);
      setMembership(null);
      setAvailableClinics([]);
      setAvailableClinicsError(null);
      setIsLoadingAvailableClinics(false);
      setRememberedClinics([]);
      setClinicError(null);
      setIsLoadingClinic(false);
      return;
    }

    const stored = readUserWorkspaces(user.id);
    setRememberedClinics(stored.clinics);
    refreshAvailableClinics();

    if (stored.activeClinicId) {
      loadClinicById(stored.activeClinicId, user).catch(() => {
        // Error captured in clinicError; user stays on clinic selection screen
      });
    } else {
      setClinic(null);
      setMembership(null);
    }
  }, [isAuthenticated, user, loadClinicById, refreshAvailableClinics]);

  const createAndSelectClinic = useCallback(
    async (payload) => {
      if (!user) throw new Error("Authentication required.");
      const created = await createClinic(payload);
      await loadClinicById(created.id, user);
      refreshAvailableClinics();
      return created;
    },
    [loadClinicById, refreshAvailableClinics, user]
  );

  const refreshClinic = useCallback(async () => {
    if (!clinic?.id || !user) return null;
    return loadClinicById(clinic.id, user);
  }, [clinic?.id, loadClinicById, user]);

  const switchWorkspaceClear = useCallback(() => {
    if (user) {
      const existing = readUserWorkspaces(user.id);
      saveUserWorkspaces(user.id, {
        activeClinicId: null,
        clinics: existing.clinics,
      });
    }
    setClinic(null);
    setMembership(null);
    setClinicError(null);
  }, [user]);

  const forgetClinic = useCallback(
    (clinicId) => {
      if (!user) return;
      const existing = readUserWorkspaces(user.id);
      const nextClinics = existing.clinics.filter((c) => c.id !== clinicId);
      const nextActive =
        existing.activeClinicId === clinicId ? null : existing.activeClinicId;
      saveUserWorkspaces(user.id, {
        activeClinicId: nextActive,
        clinics: nextClinics,
      });
      setRememberedClinics(nextClinics);
      if (clinic?.id === clinicId) {
        setClinic(null);
        setMembership(null);
      }
    },
    [clinic?.id, user]
  );

  const hasPendingSavedClinic = Boolean(
    isAuthenticated &&
      user &&
      !clinic &&
      !clinicError &&
      readUserWorkspaces(user.id).activeClinicId
  );

  return (
    <ClinicContext.Provider
      value={{
        clinic,
        clinicId: clinic?.id || null,
        clinicTimezone: clinic?.timezone || "Asia/Kolkata",
        membership,
        role: membership?.role || null,
        availableClinics,
        isLoadingAvailableClinics,
        availableClinicsError,
        refreshAvailableClinics,
        rememberedClinics,
        isLoadingClinic: isLoadingClinic || hasPendingSavedClinic,
        clinicError,
        clearClinicError: () => setClinicError(null),
        selectClinic: loadClinicById,
        createAndSelectClinic,
        refreshClinic,
        switchWorkspaceClear,
        forgetClinic,
      }}
    >
      {children}
    </ClinicContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useClinic() {
  const ctx = useContext(ClinicContext);
  if (!ctx) {
    throw new Error("useClinic must be used within a ClinicProvider");
  }
  return ctx;
}
