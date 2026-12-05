import { useId } from "react";

export function Input({
  label,
  error,
  hint,
  id,
  className = "",
  required = false,
  ...props
}) {
  const generatedId = useId();
  const inputId = id || generatedId;
  const errorId = `${inputId}-error`;

  return (
    <div className="space-y-1.5">
      {label ? (
        <label
          htmlFor={inputId}
          className="block text-xs font-medium text-slate-700"
        >
          {label}
          {required ? <span className="text-rose-600 ml-0.5">*</span> : null}
        </label>
      ) : null}
      <input
        id={inputId}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? errorId : undefined}
        className={`w-full h-9 px-3 text-sm bg-white text-slate-900 placeholder:text-slate-400 border rounded-md transition-colors focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700 disabled:bg-slate-50 disabled:text-slate-500 ${
          error ? "border-rose-400 focus:border-rose-600 focus:ring-rose-500/20" : "border-slate-200 hover:border-slate-300"
        } ${className}`}
        {...props}
      />
      {error ? (
        <p id={errorId} className="text-xs text-rose-600">
          {error}
        </p>
      ) : hint ? (
        <p className="text-xs text-slate-500">{hint}</p>
      ) : null}
    </div>
  );
}

export function Select({
  label,
  error,
  hint,
  id,
  children,
  className = "",
  required = false,
  ...props
}) {
  const generatedId = useId();
  const selectId = id || generatedId;
  const errorId = `${selectId}-error`;

  return (
    <div className="space-y-1.5">
      {label ? (
        <label
          htmlFor={selectId}
          className="block text-xs font-medium text-slate-700"
        >
          {label}
          {required ? <span className="text-rose-600 ml-0.5">*</span> : null}
        </label>
      ) : null}
      <select
        id={selectId}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? errorId : undefined}
        className={`w-full h-9 px-2.5 text-sm bg-white text-slate-900 border rounded-md transition-colors focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700 disabled:bg-slate-50 disabled:text-slate-500 ${
          error ? "border-rose-400" : "border-slate-200 hover:border-slate-300"
        } ${className}`}
        {...props}
      >
        {children}
      </select>
      {error ? (
        <p id={errorId} className="text-xs text-rose-600">
          {error}
        </p>
      ) : hint ? (
        <p className="text-xs text-slate-500">{hint}</p>
      ) : null}
    </div>
  );
}

export function Textarea({
  label,
  error,
  hint,
  id,
  rows = 3,
  className = "",
  required = false,
  ...props
}) {
  const generatedId = useId();
  const areaId = id || generatedId;
  const errorId = `${areaId}-error`;

  return (
    <div className="space-y-1.5">
      {label ? (
        <label
          htmlFor={areaId}
          className="block text-xs font-medium text-slate-700"
        >
          {label}
          {required ? <span className="text-rose-600 ml-0.5">*</span> : null}
        </label>
      ) : null}
      <textarea
        id={areaId}
        rows={rows}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? errorId : undefined}
        className={`w-full px-3 py-2 text-sm bg-white text-slate-900 placeholder:text-slate-400 border rounded-md transition-colors focus:outline-none focus:ring-2 focus:ring-teal-600/20 focus:border-teal-700 disabled:bg-slate-50 disabled:text-slate-500 ${
          error ? "border-rose-400" : "border-slate-200 hover:border-slate-300"
        } ${className}`}
        {...props}
      />
      {error ? (
        <p id={errorId} className="text-xs text-rose-600">
          {error}
        </p>
      ) : hint ? (
        <p className="text-xs text-slate-500">{hint}</p>
      ) : null}
    </div>
  );
}
