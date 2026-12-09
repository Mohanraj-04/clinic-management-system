import { Building2 } from "lucide-react";

export function AuthLayout({ children, title, subtitle }) {
  return (
    <div className="min-h-screen bg-[#F7F8FA] flex flex-col justify-center py-12 px-4 sm:px-6">
      <div className="w-full max-w-[400px] mx-auto">
        <div className="flex items-center gap-2.5 mb-7 justify-center">
          <div className="w-8 h-8 rounded-md bg-teal-700 text-white flex items-center justify-center">
            <Building2 className="w-4 h-4" />
          </div>
          <span className="text-base font-semibold tracking-tight text-slate-900">
            Valoxis Clinic OS
          </span>
        </div>

        <div className="bg-white border border-slate-200 rounded-lg p-6 sm:p-7">
          <div className="mb-5">
            <h1 className="text-lg font-semibold text-slate-900 tracking-tight">
              {title}
            </h1>
            {subtitle ? (
              <p className="text-sm text-slate-500 mt-1">{subtitle}</p>
            ) : null}
          </div>
          {children}
        </div>
      </div>
    </div>
  );
}
