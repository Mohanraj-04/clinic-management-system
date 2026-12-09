import { useEffect, useRef, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import {
  Building2,
  Calendar,
  ChevronDown,
  LayoutDashboard,
  LogOut,
  Menu,
  Settings,
  Stethoscope,
  Users,
  X,
  ArrowLeftRight,
  ClipboardList,
} from "lucide-react";
import { RoleBadge } from "../components/ui/Badge";
import { useAuth } from "../context/AuthContext";
import { useClinic } from "../context/ClinicContext";

const NAV_ITEMS = [
  { to: "/", label: "Dashboard", icon: LayoutDashboard, end: true },
  { to: "/queue", label: "OPD Queue", icon: ClipboardList },
  { to: "/appointments", label: "Appointments", icon: Calendar },
  { to: "/patients", label: "Patients", icon: Users },
  { to: "/doctors", label: "Doctors", icon: Stethoscope },
  { to: "/settings", label: "Settings & Team", icon: Settings },
];

export function AppShell() {
  const { user, logout } = useAuth();
  const { clinic, role, switchWorkspaceClear } = useClinic();
  const navigate = useNavigate();
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const [userMenuOpen, setUserMenuOpen] = useState(false);
  const mobileDrawerRef = useRef(null);
  const mobileMenuTriggerRef = useRef(null);
  const userMenuRef = useRef(null);
  const userMenuTriggerRef = useRef(null);

  useEffect(() => {
    if (!mobileMenuOpen) return undefined;
    const prevOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    const closeBtn = mobileDrawerRef.current?.querySelector("button");
    if (closeBtn instanceof HTMLElement) {
      closeBtn.focus();
    }

    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        setMobileMenuOpen(false);
        mobileMenuTriggerRef.current?.focus();
        return;
      }
      if (event.key === "Tab" && mobileDrawerRef.current) {
        const focusables = Array.from(
          mobileDrawerRef.current.querySelectorAll(
            'a[href]:not([disabled]), button:not([disabled])'
          )
        );
        if (focusables.length === 0) return;
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        if (event.shiftKey && document.activeElement === first) {
          event.preventDefault();
          last.focus();
        } else if (!event.shiftKey && document.activeElement === last) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.body.style.overflow = prevOverflow;
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [mobileMenuOpen]);

  useEffect(() => {
    if (!userMenuOpen) return undefined;
    const items = Array.from(
      userMenuRef.current?.querySelectorAll('[role="menuitem"]') || []
    );
    if (items[0] instanceof HTMLElement) {
      items[0].focus();
    }

    const onKeyDown = (event) => {
      if (event.key === "Escape") {
        setUserMenuOpen(false);
        userMenuTriggerRef.current?.focus();
        return;
      }
      if (!items.length) return;
      const activeIdx = items.indexOf(document.activeElement);
      if (event.key === "ArrowDown") {
        event.preventDefault();
        items[(activeIdx + 1) % items.length]?.focus();
      } else if (event.key === "ArrowUp") {
        event.preventDefault();
        items[(activeIdx - 1 + items.length) % items.length]?.focus();
      } else if (event.key === "Home") {
        event.preventDefault();
        items[0]?.focus();
      } else if (event.key === "End") {
        event.preventDefault();
        items[items.length - 1]?.focus();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [userMenuOpen]);

  const handleSwitchClinic = () => {
    setUserMenuOpen(false);
    setMobileMenuOpen(false);
    switchWorkspaceClear();
    navigate("/clinics/select");
  };

  const handleLogout = () => {
    setUserMenuOpen(false);
    logout();
    navigate("/login");
  };

  const sidebarContent = (
    <div className="flex flex-col h-full">
      <div className="h-14 px-4 border-b border-slate-200 flex items-center justify-between gap-2">
        <div className="flex items-center gap-2.5 min-w-0">
          <div className="w-7 h-7 rounded-md bg-teal-700 text-white flex items-center justify-center shrink-0">
            <Building2 className="w-4 h-4" />
          </div>
          <div className="min-w-0">
            <p className="text-sm font-semibold text-slate-900 truncate">
              {clinic?.name || "Clinic"}
            </p>
            <p className="text-[11px] text-slate-500 truncate tabular-nums">
              ID #{clinic?.id} · {clinic?.timezone}
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={() => setMobileMenuOpen(false)}
          className="lg:hidden p-1 text-slate-500 hover:text-slate-800 rounded"
          aria-label="Close navigation menu"
        >
          <X className="w-4 h-4" />
        </button>
      </div>

      <nav className="flex-1 px-3 py-4 space-y-1" aria-label="Primary">
        {NAV_ITEMS.map((item) => {
          const Icon = item.icon;
          return (
            <NavLink
              key={item.to}
              to={item.to}
              end={item.end}
              onClick={() => setMobileMenuOpen(false)}
              className={({ isActive }) =>
                `flex items-center gap-2.5 px-3 py-2 text-sm font-medium rounded-md transition-colors ${
                  isActive
                    ? "bg-teal-50 text-teal-800"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`
              }
            >
              <Icon className="w-4 h-4 shrink-0" />
              <span>{item.label}</span>
            </NavLink>
          );
        })}
      </nav>

      <div className="p-3 border-t border-slate-200 space-y-2">
        <div className="px-2.5 py-2 rounded-md bg-slate-50 border border-slate-200/80 flex items-center justify-between gap-2">
          <div className="min-w-0">
            <p className="text-[11px] font-medium text-slate-500 uppercase tracking-wider">
              Your Role
            </p>
            <div className="mt-1">
              <RoleBadge role={role} />
            </div>
          </div>
          <button
            type="button"
            onClick={handleSwitchClinic}
            title="Switch or add clinic workspace"
            className="text-xs text-slate-600 hover:text-teal-700 inline-flex items-center gap-1 px-2 py-1 rounded hover:bg-white border border-transparent hover:border-slate-200 transition-colors"
          >
            <ArrowLeftRight className="w-3.5 h-3.5" />
            <span>Switch</span>
          </button>
        </div>
      </div>
    </div>
  );

  return (
    <div className="min-h-screen bg-[#F7F8FA] flex">
      {/* Desktop Sidebar */}
      <aside className="hidden lg:flex lg:w-60 lg:flex-col lg:fixed lg:inset-y-0 bg-white border-r border-slate-200">
        {sidebarContent}
      </aside>

      {/* Mobile Drawer */}
      {mobileMenuOpen ? (
        <div
          role="dialog"
          aria-modal="true"
          aria-label="Navigation menu"
          className="fixed inset-0 z-40 lg:hidden flex"
        >
          <div
            className="fixed inset-0 bg-slate-900/40"
            onClick={() => setMobileMenuOpen(false)}
          />
          <aside
            ref={mobileDrawerRef}
            className="relative z-10 w-64 max-w-[80vw] bg-white border-r border-slate-200 h-full"
          >
            {sidebarContent}
          </aside>
        </div>
      ) : null}

      {/* Main Column */}
      <div className="flex-1 lg:pl-60 flex flex-col min-w-0">
        <header className="sticky top-0 z-30 h-14 bg-white border-b border-slate-200 px-4 sm:px-6 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <button
              ref={mobileMenuTriggerRef}
              type="button"
              onClick={() => setMobileMenuOpen(true)}
              className="lg:hidden p-1.5 -ml-1.5 text-slate-600 hover:text-slate-900 hover:bg-slate-100 rounded-md"
              aria-label="Open navigation menu"
            >
              <Menu className="w-5 h-5" />
            </button>
            <div className="sm:hidden min-w-0">
              <p className="text-xs font-semibold text-slate-800 truncate">
                {clinic?.name || clinic?.slug}
              </p>
              <p className="text-[11px] text-slate-500 truncate">
                {clinic?.timezone}
              </p>
            </div>
            <div className="hidden sm:flex items-center gap-2 text-xs text-slate-500">
              <span className="font-medium text-slate-700">{clinic?.slug}</span>
              <span>·</span>
              <span>Timezone: {clinic?.timezone}</span>
            </div>
          </div>

          <div className="relative">
            <button
              ref={userMenuTriggerRef}
              type="button"
              onClick={() => setUserMenuOpen((prev) => !prev)}
              aria-expanded={userMenuOpen}
              aria-haspopup="menu"
              className="flex items-center gap-2 px-2.5 py-1.5 rounded-md border border-slate-200 hover:bg-slate-50 text-left transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-600"
            >
              <div className="w-6 h-6 rounded bg-slate-100 border border-slate-200 flex items-center justify-center text-xs font-semibold text-slate-700">
                {user?.full_name?.slice(0, 1)?.toUpperCase() || "U"}
              </div>
              <div className="hidden sm:block text-xs leading-tight max-w-[160px]">
                <p className="font-medium text-slate-900 truncate">
                  {user?.full_name}
                </p>
                <p className="text-slate-500 truncate">{user?.email}</p>
              </div>
              <ChevronDown className="w-3.5 h-3.5 text-slate-400" />
            </button>

            {userMenuOpen ? (
              <>
                <div
                  className="fixed inset-0 z-10"
                  onClick={() => setUserMenuOpen(false)}
                />
                <div
                  ref={userMenuRef}
                  role="menu"
                  aria-label="Account menu"
                  className="absolute right-0 mt-1.5 w-56 bg-white border border-slate-200 rounded-md shadow-md py-1 z-20"
                >
                  <div className="px-3 py-2 border-b border-slate-100">
                    <p className="text-xs font-medium text-slate-900 truncate">
                      {user?.full_name}
                    </p>
                    <p className="text-[11px] text-slate-500 truncate">
                      {user?.email}
                    </p>
                  </div>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleSwitchClinic}
                    className="w-full px-3 py-2 text-left text-xs text-slate-700 hover:bg-slate-50 flex items-center gap-2"
                  >
                    <ArrowLeftRight className="w-3.5 h-3.5 text-slate-400" />
                    Switch clinic workspace
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={handleLogout}
                    className="w-full px-3 py-2 text-left text-xs text-rose-700 hover:bg-rose-50 flex items-center gap-2"
                  >
                    <LogOut className="w-3.5 h-3.5 text-rose-500" />
                    Sign out
                  </button>
                </div>
              </>
            ) : null}
          </div>
        </header>

        <main className="flex-1 p-4 sm:p-6 lg:p-8 max-w-6xl w-full mx-auto">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
