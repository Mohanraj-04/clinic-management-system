import { Link } from "react-router-dom";
import { Button } from "../components/ui/Button";

export function NotFoundPage() {
  return (
    <div className="min-h-screen bg-[#F7F8FA] flex items-center justify-center p-6">
      <div className="max-w-md w-full bg-white border border-slate-200 rounded-lg p-8 text-center space-y-4">
        <p className="text-xs font-semibold uppercase tracking-wider text-slate-400">
          404
        </p>
        <h1 className="text-lg font-semibold text-slate-900">Page not found</h1>
        <p className="text-sm text-slate-500">
          The requested route does not exist inside this clinic workspace.
        </p>
        <div className="pt-2">
          <Link to="/">
            <Button size="sm">Return to dashboard</Button>
          </Link>
        </div>
      </div>
    </div>
  );
}
