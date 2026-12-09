import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { fetchCurrentUser, loginUser, registerUser } from "../api/auth";
import {
  clearStoredToken,
  getStoredToken,
  getStoredTokenExpiry,
  setStoredToken,
  setUnauthorizedHandler,
} from "../api/client";

const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [isInitializing, setIsInitializing] = useState(true);
  const [sessionNotice, setSessionNotice] = useState(null);

  const handleUnauthorized = useCallback(() => {
    clearStoredToken();
    setUser(null);
    setSessionNotice("Your session has expired. Please sign in again.");
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(handleUnauthorized);
    return () => setUnauthorizedHandler(null);
  }, [handleUnauthorized]);

  useEffect(() => {
    if (!user) return undefined;
    const expiresAt = getStoredTokenExpiry();
    if (!expiresAt) return undefined;

    const remainingMs = expiresAt - Date.now();
    if (remainingMs <= 0) {
      handleUnauthorized();
      return undefined;
    }

    // Clamp to max signed 32-bit timer delay (~24.8 days) so long tokens don't fire early.
    const maxDelayMs = 2_147_483_647;
    if (remainingMs > maxDelayMs) {
      return undefined;
    }

    const timerId = window.setTimeout(() => {
      handleUnauthorized();
    }, remainingMs);

    return () => window.clearTimeout(timerId);
  }, [handleUnauthorized, user]);

  useEffect(() => {
    let active = true;
    async function bootstrap() {
      const token = getStoredToken();
      if (!token) {
        if (active) setIsInitializing(false);
        return;
      }
      try {
        const currentUser = await fetchCurrentUser();
        if (active) {
          setUser(currentUser);
        }
      } catch {
        clearStoredToken();
        if (active) {
          setUser(null);
        }
      } finally {
        if (active) setIsInitializing(false);
      }
    }
    bootstrap();
    return () => {
      active = false;
    };
  }, []);

  const login = useCallback(async ({ email, password }) => {
    setSessionNotice(null);
    const tokenPayload = await loginUser({ email, password });
    setStoredToken(tokenPayload.access_token, tokenPayload.expires_in);
    try {
      const currentUser = await fetchCurrentUser();
      setUser(currentUser);
      return currentUser;
    } catch (err) {
      clearStoredToken();
      setUser(null);
      throw err;
    }
  }, []);

  const register = useCallback(
    async ({ email, full_name, password }) => {
      await registerUser({ email, full_name, password });
      return login({ email, password });
    },
    [login]
  );

  const logout = useCallback(() => {
    clearStoredToken();
    setUser(null);
    setSessionNotice(null);
  }, []);

  const clearSessionNotice = useCallback(() => {
    setSessionNotice(null);
  }, []);

  return (
    <AuthContext.Provider
      value={{
        user,
        isAuthenticated: Boolean(user),
        isInitializing,
        sessionNotice,
        clearSessionNotice,
        login,
        register,
        logout,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

// eslint-disable-next-line react-refresh/only-export-components
export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
