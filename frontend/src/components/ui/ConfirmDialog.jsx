import { useId } from "react";
import { AlertTriangle } from "lucide-react";
import { Button } from "./Button";
import { Modal } from "./Modal";

export function ConfirmDialog({
  open,
  onClose,
  onConfirm,
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  variant = "danger",
  loading = false,
  error = null,
}) {
  const messageId = useId();

  return (
    <Modal
      open={open}
      onClose={loading ? () => {} : onClose}
      title={title}
      size="sm"
      role="alertdialog"
      ariaDescribedBy={message ? messageId : undefined}
      footer={
        <>
          <Button variant="secondary" onClick={onClose} disabled={loading}>
            {cancelLabel}
          </Button>
          <Button
            variant={variant === "danger" ? "danger" : "primary"}
            onClick={onConfirm}
            loading={loading}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="flex items-start gap-3">
        <div
          aria-hidden="true"
          className="w-9 h-9 rounded-md bg-rose-50 border border-rose-200 flex items-center justify-center shrink-0 text-rose-600"
        >
          <AlertTriangle className="w-4 h-4" />
        </div>
        <div className="space-y-2 text-sm text-slate-600">
          <p id={messageId}>{message}</p>
          {error ? (
            <p
              role="alert"
              className="text-xs text-rose-700 bg-rose-50 border border-rose-200 rounded px-2.5 py-2"
            >
              {error}
            </p>
          ) : null}
        </div>
      </div>
    </Modal>
  );
}
