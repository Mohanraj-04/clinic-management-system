export function Card({ children, className = "" }) {
  return (
    <div
      className={`bg-white border border-slate-200 rounded-lg ${className}`}
    >
      {children}
    </div>
  );
}

export function CardHeader({ title, description, action, className = "" }) {
  return (
    <div
      className={`px-5 py-4 border-b border-slate-200 flex flex-wrap items-center justify-between gap-3 ${className}`}
    >
      <div>
        <h2 className="text-sm font-semibold text-slate-900">{title}</h2>
        {description ? (
          <p className="text-xs text-slate-500 mt-0.5">{description}</p>
        ) : null}
      </div>
      {action ? <div className="flex items-center gap-2">{action}</div> : null}
    </div>
  );
}
