import { useCallback, useEffect, useState } from "react";
import {
  Check,
  Copy,
  KeyRound,
  Plus,
  RefreshCw,
  Send,
  ShieldCheck,
  Trash2,
  Webhook,
} from "lucide-react";
import {
  createApiKey,
  getClinicIntegrations,
  revokeApiKey,
  rotateApiKey,
  testClinicWebhook,
  updateClinicWebhook,
} from "../../api/integrations";
import { useClinic } from "../../context/ClinicContext";
import { useToast } from "../../context/ToastContext";
import { formatZonedDateTime } from "../../utils/datetime";
import { Badge } from "../ui/Badge";
import { Button } from "../ui/Button";
import { Card, CardHeader } from "../ui/Card";
import { ConfirmDialog } from "../ui/ConfirmDialog";
import { ErrorAlert, LoadingState } from "../ui/Feedback";
import { Input } from "../ui/FormFields";
import { Modal } from "../ui/Modal";

const AVAILABLE_SCOPES = [
  { value: "availability:read", label: "Availability (read)" },
  { value: "patients:read", label: "Patients (read)" },
  { value: "patients:write", label: "Patients (write)" },
  { value: "appointments:write", label: "Appointments (write)" },
  { value: "appointments:read", label: "Appointments (read)" },
];

export function IntegrationsSection() {
  const { clinicId, clinicTimezone } = useClinic();
  const { showToast } = useToast();

  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [apiKeys, setApiKeys] = useState([]);

  // Create API key modal
  const [createOpen, setCreateOpen] = useState(false);
  const [keyName, setKeyName] = useState("");
  const [selectedScopes, setSelectedScopes] = useState([
    "availability:read",
    "patients:read",
    "patients:write",
    "appointments:write",
  ]);
  const [creatingKey, setCreatingKey] = useState(false);
  const [createKeyError, setCreateKeyError] = useState(null);

  // Ephemeral one-time raw key display (memory only, never persisted)
  const [revealedApiKey, setRevealedApiKey] = useState(null);
  const [copiedSecret, setCopiedSecret] = useState("");

  // Confirm rotate / revoke
  const [rotateTarget, setRotateTarget] = useState(null);
  const [rotating, setRotating] = useState(false);
  const [rotateError, setRotateError] = useState(null);
  const [revokeTarget, setRevokeTarget] = useState(null);
  const [revoking, setRevoking] = useState(false);
  const [revokeError, setRevokeError] = useState(null);

  // Webhook state
  const [webhookMeta, setWebhookMeta] = useState(null);
  const [webhookUrl, setWebhookUrl] = useState("");
  const [webhookEnabled, setWebhookEnabled] = useState(false);
  const [rotateWebhookSecret, setRotateWebhookSecret] = useState(false);
  const [revealedWebhookSecret, setRevealedWebhookSecret] = useState(null);
  const [savingWebhook, setSavingWebhook] = useState(false);
  const [webhookError, setWebhookError] = useState(null);
  const [testingWebhook, setTestingWebhook] = useState(false);
  const [testResult, setTestResult] = useState(null);

  const loadIntegrations = useCallback(async () => {
    if (!clinicId) return;
    setLoading(true);
    setError(null);
    try {
      const data = await getClinicIntegrations(clinicId);
      setApiKeys(data.api_keys || []);
      setWebhookMeta(data.webhook);
      setWebhookUrl(data.webhook?.webhook_url || "");
      setWebhookEnabled(Boolean(data.webhook?.webhook_enabled));
    } catch (err) {
      setError(err?.message || "Failed to load clinic integrations.");
    } finally {
      setLoading(false);
    }
  }, [clinicId]);

  useEffect(() => {
    loadIntegrations();
  }, [loadIntegrations]);

  const handleCopy = async (label, value) => {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedSecret(label);
      showToast(`${label} copied to clipboard.`);
      window.setTimeout(() => setCopiedSecret(""), 2500);
    } catch {
      showToast("Clipboard unavailable — copy the value manually.", "error");
    }
  };

  const toggleScope = (scopeValue) => {
    setSelectedScopes((prev) =>
      prev.includes(scopeValue)
        ? prev.filter((item) => item !== scopeValue)
        : [...prev, scopeValue]
    );
  };

  const handleCreateKey = async (e) => {
    e.preventDefault();
    if (creatingKey) return;
    setCreateKeyError(null);

    if (!keyName.trim()) {
      setCreateKeyError("Enter a descriptive name for this API key.");
      return;
    }
    if (selectedScopes.length === 0) {
      setCreateKeyError("Select at least one integration permission scope.");
      return;
    }

    setCreatingKey(true);
    try {
      const result = await createApiKey(clinicId, {
        name: keyName.trim(),
        scopes: selectedScopes,
      });
      setRevealedApiKey({
        name: result.key.name,
        raw: result.api_key,
      });
      setApiKeys((prev) => [result.key, ...prev]);
      setKeyName("");
      setCreateOpen(false);
      showToast("API key generated. Save it now — it will not be shown again.");
    } catch (err) {
      setCreateKeyError(err?.message || "Failed to generate API key.");
    } finally {
      setCreatingKey(false);
    }
  };

  const handleConfirmRotate = async () => {
    if (!rotateTarget || rotating) return;
    setRotateError(null);
    setRotating(true);
    try {
      const result = await rotateApiKey(clinicId, rotateTarget.id);
      setRevealedApiKey({
        name: result.key.name,
        raw: result.api_key,
      });
      setRotateTarget(null);
      await loadIntegrations();
      showToast("API key rotated and previous key revoked.");
    } catch (err) {
      setRotateError(err?.message || "Failed to rotate API key.");
    } finally {
      setRotating(false);
    }
  };

  const handleConfirmRevoke = async () => {
    if (!revokeTarget || revoking) return;
    setRevokeError(null);
    setRevoking(true);
    try {
      await revokeApiKey(clinicId, revokeTarget.id);
      setRevokeTarget(null);
      await loadIntegrations();
      showToast("API key revoked.");
    } catch (err) {
      setRevokeError(err?.message || "Failed to revoke API key.");
    } finally {
      setRevoking(false);
    }
  };

  const handleSaveWebhook = async (e) => {
    e.preventDefault();
    if (savingWebhook) return;
    setWebhookError(null);
    setSavingWebhook(true);
    try {
      const trimmedUrl = webhookUrl.trim() || null;
      const updated = await updateClinicWebhook(clinicId, {
        webhook_url: trimmedUrl,
        webhook_enabled: webhookEnabled,
        rotate_secret: rotateWebhookSecret,
      });
      setWebhookMeta(updated);
      setWebhookUrl(updated.webhook_url || "");
      setWebhookEnabled(Boolean(updated.webhook_enabled));
      setRotateWebhookSecret(false);
      if (updated.generated_secret) {
        setRevealedWebhookSecret(updated.generated_secret);
        showToast("Webhook saved and new signing secret generated.");
      } else {
        showToast("Webhook settings saved.");
      }
    } catch (err) {
      setWebhookError(err?.message || "Failed to save webhook configuration.");
    } finally {
      setSavingWebhook(false);
    }
  };

  const handleTestWebhook = async () => {
    if (testingWebhook) return;
    setWebhookError(null);
    setTestResult(null);
    setTestingWebhook(true);
    try {
      const outcome = await testClinicWebhook(clinicId);
      setTestResult(outcome);
      await loadIntegrations();
      if (outcome.ok) {
        showToast(`Webhook test succeeded (HTTP ${outcome.status_code}).`);
      } else {
        showToast(outcome.error || "Webhook test delivery failed.", "error");
      }
    } catch (err) {
      setWebhookError(err?.message || "Failed to trigger webhook test.");
    } finally {
      setTestingWebhook(false);
    }
  };

  if (loading) {
    return (
      <Card className="p-5">
        <LoadingState label="Loading API keys & webhook integrations..." />
      </Card>
    );
  }

  return (
    <div className="space-y-6">
      {error ? (
        <ErrorAlert message={error} onDismiss={() => setError(null)} />
      ) : null}

      {/* API Keys Card */}
      <Card>
        <CardHeader
          title="Clinic API Keys (n8n / WhatsApp Integrations)"
          description="Scoped machine credentials for automated booking and patient lookup workflows."
          action={
            <Button
              size="sm"
              onClick={() => {
                setCreateKeyError(null);
                setCreateOpen(true);
              }}
            >
              <Plus className="w-3.5 h-3.5" />
              Create API key
            </Button>
          }
        />

        <div className="p-5 space-y-4">
          {revealedApiKey ? (
            <div
              role="region"
              aria-label="New API key secret"
              className="rounded-md border border-amber-300 bg-amber-50 p-4 space-y-2"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-xs font-semibold text-amber-900">
                    Copy your new API key for &ldquo;{revealedApiKey.name}&rdquo;
                  </p>
                  <p className="text-xs text-amber-800 mt-0.5">
                    Shown once only. Valoxis Clinic OS stores only the SHA-256
                    hash and cannot retrieve this key after you dismiss it.
                  </p>
                </div>
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => setRevealedApiKey(null)}
                >
                  Dismiss
                </Button>
              </div>
              <div className="flex items-center gap-2">
                <code className="flex-1 bg-white border border-amber-200 rounded px-3 py-1.5 text-xs font-mono text-slate-900 break-all">
                  {revealedApiKey.raw}
                </code>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => handleCopy("API key", revealedApiKey.raw)}
                >
                  {copiedSecret === "API key" ? (
                    <Check className="w-3.5 h-3.5" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" />
                  )}
                  Copy
                </Button>
              </div>
            </div>
          ) : null}

          {apiKeys.length === 0 ? (
            <div className="text-sm text-slate-500 py-4 text-center">
              No API keys configured yet. Create a scoped API key to connect n8n
              or WhatsApp automation.
            </div>
          ) : (
            <div className="overflow-x-auto -mx-5 px-5">
              <table className="w-full text-left border-collapse">
                <thead>
                  <tr className="border-b border-slate-200 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    <th className="py-2 pr-3">Name &amp; Prefix</th>
                    <th className="py-2 px-3">Scopes</th>
                    <th className="py-2 px-3">Last used</th>
                    <th className="py-2 px-3">Status</th>
                    <th className="py-2 pl-3 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-200 text-sm">
                  {apiKeys.map((keyItem) => (
                    <tr key={keyItem.id}>
                      <td className="py-3 pr-3">
                        <div className="flex items-center gap-2">
                          <KeyRound className="w-3.5 h-3.5 text-slate-400 shrink-0" />
                          <div>
                            <p className="font-medium text-slate-900">
                              {keyItem.name}
                            </p>
                            <p className="text-xs font-mono text-slate-500">
                              {keyItem.key_prefix}…
                            </p>
                          </div>
                        </div>
                      </td>
                      <td className="py-3 px-3">
                        <div className="flex flex-wrap gap-1 max-w-[260px]">
                          {(keyItem.scopes || []).map((scope) => (
                            <Badge key={scope} variant="neutral">
                              {scope}
                            </Badge>
                          ))}
                        </div>
                      </td>
                      <td className="py-3 px-3 text-xs text-slate-500 tabular-nums whitespace-nowrap">
                        {keyItem.last_used_at
                          ? formatZonedDateTime(
                              keyItem.last_used_at,
                              clinicTimezone
                            )
                          : "Never"}
                      </td>
                      <td className="py-3 px-3">
                        {keyItem.is_active ? (
                          <Badge variant="emerald">Active</Badge>
                        ) : (
                          <Badge variant="neutral">Revoked</Badge>
                        )}
                      </td>
                      <td className="py-3 pl-3 text-right whitespace-nowrap">
                        {keyItem.is_active ? (
                          <div className="inline-flex items-center gap-1.5">
                            <Button
                              size="xs"
                              variant="secondary"
                              onClick={() => {
                                setRotateError(null);
                                setRotateTarget(keyItem);
                              }}
                            >
                              <RefreshCw className="w-3 h-3" />
                              Rotate
                            </Button>
                            <Button
                              size="xs"
                              variant="dangerOutline"
                              onClick={() => {
                                setRevokeError(null);
                                setRevokeTarget(keyItem);
                              }}
                            >
                              <Trash2 className="w-3 h-3" />
                              Revoke
                            </Button>
                          </div>
                        ) : (
                          <span className="text-xs text-slate-400">
                            Revoked
                          </span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </Card>

      {/* Outbound Webhooks Card */}
      <Card>
        <CardHeader
          title="Outbound Webhooks (n8n Event Notifications)"
          description="Sends signed appointment.created, appointment.status_updated, and appointment.cancelled payloads."
          action={
            webhookMeta?.has_secret ? (
              <Badge variant="teal">
                <ShieldCheck className="w-3 h-3 mr-1" />
                HMAC Signing Active
              </Badge>
            ) : null
          }
        />

        <form onSubmit={handleSaveWebhook} className="p-5 space-y-4">
          {webhookError ? (
            <ErrorAlert
              message={webhookError}
              onDismiss={() => setWebhookError(null)}
            />
          ) : null}

          {revealedWebhookSecret ? (
            <div
              role="region"
              aria-label="New webhook signing secret"
              className="rounded-md border border-teal-300 bg-teal-50 p-4 space-y-2"
            >
              <div className="flex items-start justify-between gap-3">
                <div>
                  <p className="text-xs font-semibold text-teal-900">
                    Webhook Signing Secret (HMAC-SHA256)
                  </p>
                  <p className="text-xs text-teal-800 mt-0.5">
                    Use this secret in n8n to verify{" "}
                    <code>X-Valoxis-Signature</code> over{" "}
                    <code>timestamp + &quot;.&quot; + raw_body</code>. Shown once
                    only.
                  </p>
                </div>
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => setRevealedWebhookSecret(null)}
                >
                  Dismiss
                </Button>
              </div>
              <div className="flex items-center gap-2">
                <code className="flex-1 bg-white border border-teal-200 rounded px-3 py-1.5 text-xs font-mono text-slate-900 break-all">
                  {revealedWebhookSecret}
                </code>
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() =>
                    handleCopy("Webhook secret", revealedWebhookSecret)
                  }
                >
                  {copiedSecret === "Webhook secret" ? (
                    <Check className="w-3.5 h-3.5" />
                  ) : (
                    <Copy className="w-3.5 h-3.5" />
                  )}
                  Copy
                </Button>
              </div>
            </div>
          ) : null}

          <Input
            label="Webhook destination URL (HTTPS)"
            type="url"
            placeholder="https://n8n.yourdomain.com/webhook/valoxis-clinic"
            value={webhookUrl}
            onChange={(e) => setWebhookUrl(e.target.value)}
            hint="Public HTTPS endpoint only; localhost, private networks, and metadata IPs are blocked."
          />

          <div className="flex flex-wrap items-center gap-6 text-xs text-slate-700">
            <label className="inline-flex items-center gap-2 cursor-pointer font-medium">
              <input
                type="checkbox"
                checked={webhookEnabled}
                onChange={(e) => setWebhookEnabled(e.target.checked)}
                className="rounded border-slate-300 text-teal-700 focus:ring-teal-600"
              />
              Enable outbound webhook delivery
            </label>

            <label className="inline-flex items-center gap-2 cursor-pointer font-medium">
              <input
                type="checkbox"
                checked={rotateWebhookSecret}
                onChange={(e) => setRotateWebhookSecret(e.target.checked)}
                className="rounded border-slate-300 text-teal-700 focus:ring-teal-600"
              />
              Rotate HMAC signing secret on save
            </label>
          </div>

          {webhookMeta?.last_attempted_at ? (
            <div className="rounded-md bg-slate-50 border border-slate-200 px-3.5 py-2.5 text-xs space-y-1">
              <p className="font-medium text-slate-800 flex items-center gap-1.5">
                <Webhook className="w-3.5 h-3.5 text-slate-500" />
                Last delivery status:{" "}
                {webhookMeta.last_status_code
                  ? `HTTP ${webhookMeta.last_status_code}`
                  : "Network / configuration error"}
              </p>
              <p className="text-slate-500 tabular-nums">
                Attempted:{" "}
                {formatZonedDateTime(
                  webhookMeta.last_attempted_at,
                  clinicTimezone
                )}
                {webhookMeta.last_succeeded_at
                  ? ` · Last succeeded: ${formatZonedDateTime(
                      webhookMeta.last_succeeded_at,
                      clinicTimezone
                    )}`
                  : ""}
              </p>
              {webhookMeta.last_error ? (
                <p className="text-rose-700">{webhookMeta.last_error}</p>
              ) : null}
            </div>
          ) : null}

          {testResult ? (
            <div
              className={`rounded-md px-3.5 py-2.5 text-xs border ${
                testResult.ok
                  ? "bg-emerald-50 border-emerald-200 text-emerald-900"
                  : "bg-rose-50 border-rose-200 text-rose-900"
              }`}
            >
              Test event <code>{testResult.event_id}</code>:{" "}
              {testResult.ok
                ? `Delivered (HTTP ${testResult.status_code})`
                : testResult.error || `Failed (HTTP ${testResult.status_code})`}
            </div>
          ) : null}

          <div className="flex flex-wrap items-center justify-end gap-2 pt-2 border-t border-slate-200">
            <Button
              type="button"
              variant="secondary"
              size="sm"
              loading={testingWebhook}
              disabled={!webhookMeta?.webhook_url || !webhookMeta?.has_secret}
              onClick={handleTestWebhook}
            >
              <Send className="w-3.5 h-3.5" />
              Test webhook delivery
            </Button>
            <Button type="submit" size="sm" loading={savingWebhook}>
              Save webhook settings
            </Button>
          </div>
        </form>
      </Card>

      {/* Create API Key Modal */}
      <Modal
        open={createOpen}
        onClose={() => {
          if (!creatingKey) setCreateOpen(false);
        }}
        title="Create Clinic API Key"
        description="Assign least-privilege scopes for your automation workflow."
        size="sm"
        footer={
          <>
            <Button
              variant="secondary"
              onClick={() => setCreateOpen(false)}
              disabled={creatingKey}
            >
              Cancel
            </Button>
            <Button type="submit" form="create-apikey-form" loading={creatingKey}>
              Generate key
            </Button>
          </>
        }
      >
        <form
          id="create-apikey-form"
          onSubmit={handleCreateKey}
          noValidate
          className="space-y-4"
        >
          {createKeyError ? (
            <ErrorAlert
              message={createKeyError}
              onDismiss={() => setCreateKeyError(null)}
            />
          ) : null}

          <Input
            label="Key label"
            required
            placeholder="e.g. n8n WhatsApp Receptionist"
            value={keyName}
            onChange={(e) => setKeyName(e.target.value)}
          />

          <div className="space-y-2">
            <p className="text-xs font-medium text-slate-700">
              Permission scopes
            </p>
            <div className="space-y-1.5 bg-slate-50 border border-slate-200 rounded-md p-3">
              {AVAILABLE_SCOPES.map((item) => (
                <label
                  key={item.value}
                  className="flex items-center gap-2 text-xs text-slate-700 cursor-pointer"
                >
                  <input
                    type="checkbox"
                    checked={selectedScopes.includes(item.value)}
                    onChange={() => toggleScope(item.value)}
                    className="rounded border-slate-300 text-teal-700 focus:ring-teal-600"
                  />
                  <span>{item.label}</span>
                  <code className="ml-auto text-[11px] text-slate-400">
                    {item.value}
                  </code>
                </label>
              ))}
            </div>
          </div>
        </form>
      </Modal>

      <ConfirmDialog
        open={Boolean(rotateTarget)}
        onClose={() => setRotateTarget(null)}
        onConfirm={handleConfirmRotate}
        loading={rotating}
        error={rotateError}
        title="Rotate API key"
        confirmLabel="Rotate key"
        message={
          rotateTarget
            ? `Generate a replacement key for "${rotateTarget.name}"? The existing key (${rotateTarget.key_prefix}…) will immediately stop working.`
            : ""
        }
      />

      <ConfirmDialog
        open={Boolean(revokeTarget)}
        onClose={() => setRevokeTarget(null)}
        onConfirm={handleConfirmRevoke}
        loading={revoking}
        error={revokeError}
        title="Revoke API key"
        confirmLabel="Revoke key"
        message={
          revokeTarget
            ? `Permanently revoke "${revokeTarget.name}" (${revokeTarget.key_prefix}…)? Any workflow using this key will immediately receive 401 Unauthorized.`
            : ""
        }
      />
    </div>
  );
}
