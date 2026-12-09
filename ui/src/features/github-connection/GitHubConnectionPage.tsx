import {
  useCallback,
  useEffect,
  useMemo,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";

import { ConnectionPageSkeleton, LoadingButtonContent } from "@/components/common/Loading";
import { ApiError } from "@/services/apiClient";
import {
  connectGitHub,
  disconnectGitHubConnection,
  getGitHubStatus,
  validateGitHubConnection,
} from "@/services/githubIntegrationApi";
import type {
  GitHubConnectionSummary,
  GitHubStatus,
  OrganisationOption,
} from "@/types/github";

function formatTimestamp(value: string | null): string | null {
  if (!value) {
    return null;
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString();
}

function organisationLabel(option: OrganisationOption): string {
  const kind = option.owner_type === "user" ? "personal account" : "organisation";
  if (option.name && option.name !== option.login) {
    return `${option.name} (${option.login}) · ${kind}`;
  }
  return `${option.login} · ${kind}`;
}

function ownerDisplayName(connection: {
  organisation_name?: string | null;
  organisation?: string | null;
  account_login?: string | null;
  owner_type?: string | null;
}): string {
  const label =
    connection.organisation_name ||
    connection.organisation ||
    connection.account_login ||
    "GitHub";
  if (connection.owner_type === "user") {
    return `${label} (personal account)`;
  }
  return label;
}

function connectionStatusTone(
  status: string,
): "success" | "info" | "warning" | "neutral" | "danger" {
  const normalised = status.toLowerCase();
  if (normalised === "connected") {
    return "success";
  }
  if (normalised === "invalid") {
    return "danger";
  }
  if (normalised === "error") {
    return "warning";
  }
  if (normalised === "disconnected") {
    return "neutral";
  }
  return "neutral";
}

function connectionStatusLabel(status: string): string {
  const normalised = status.toLowerCase();
  if (normalised === "connected") {
    return "Connected";
  }
  if (normalised === "invalid") {
    return "Invalid / expired";
  }
  if (normalised === "error") {
    return "Error";
  }
  if (normalised === "disconnected") {
    return "Disconnected";
  }
  return status;
}

function deriveConnections(status: GitHubStatus | null): GitHubConnectionSummary[] {
  if (!status) {
    return [];
  }
  if (status.connections?.length) {
    return status.connections;
  }
  // Backward-compatible single-PAT status payloads without connections[].
  if (status.connected && (status.organisation || status.connection_id)) {
    return [
      {
        connection_id: status.connection_id || "primary",
        organisation: status.organisation,
        organisation_name: status.organisation_name,
        account_login: status.account_login,
        membership_verified: status.membership_verified,
        last_validated_at: status.last_validated_at,
        status: status.connection_status || "connected",
        owner_type: status.owner_type || "organisation",
      },
    ];
  }
  return [];
}

type HealthSummary = {
  label: string;
  tone: "success" | "warning" | "danger" | "neutral";
  detail: string;
};

function deriveConnectionHealth(
  connections: GitHubConnectionSummary[],
  selectionRequired: boolean,
): HealthSummary {
  if (selectionRequired && connections.length === 0) {
    return {
      label: "Pending",
      tone: "warning",
      detail: "Owner selection required to finish connecting.",
    };
  }
  if (connections.length === 0) {
    return {
      label: "Disconnected",
      tone: "neutral",
      detail: "No GitHub connections configured.",
    };
  }

  const active = connections.filter((item) => item.status.toLowerCase() === "connected");
  const unhealthy = connections.filter((item) => {
    const status = item.status.toLowerCase();
    return status === "invalid" || status === "error";
  });

  if (active.length === connections.length) {
    return {
      label: "Healthy",
      tone: "success",
      detail: "All connections are valid.",
    };
  }
  if (active.length === 0) {
    return {
      label: "Unhealthy",
      tone: "danger",
      detail: "No active connections. Re-validate or reconnect.",
    };
  }
  return {
    label: "Degraded",
    tone: "warning",
    detail: `${unhealthy.length} of ${connections.length} connection(s) need attention.`,
  };
}

export function GitHubConnectionPage() {
  const [status, setStatus] = useState<GitHubStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState<string | null>(null);

  const [token, setToken] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [showAddForm, setShowAddForm] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const [validatingId, setValidatingId] = useState<string | null>(null);
  const [disconnectingId, setDisconnectingId] = useState<string | null>(null);

  const [eligibleOrganisations, setEligibleOrganisations] = useState<OrganisationOption[]>(
    [],
  );
  const [selectedOrganisation, setSelectedOrganisation] = useState("");
  const [selectionAccountLogin, setSelectionAccountLogin] = useState<string | null>(null);

  const selectionRequired = eligibleOrganisations.length > 1;
  const connections = useMemo(() => deriveConnections(status), [status]);
  const hasConnections = connections.length > 0;

  const organisationCount = useMemo(() => {
    const orgs = new Set(
      connections
        .map((item) => item.organisation)
        .filter((value): value is string => Boolean(value)),
    );
    return orgs.size;
  }, [connections]);

  const activeConnectionCount = useMemo(
    () => connections.filter((item) => item.status.toLowerCase() === "connected").length,
    [connections],
  );

  const health = useMemo(
    () => deriveConnectionHealth(connections, selectionRequired),
    [connections, selectionRequired],
  );

  const clearSelectionState = useCallback(() => {
    setEligibleOrganisations([]);
    setSelectedOrganisation("");
    setSelectionAccountLogin(null);
  }, []);

  const loadStatus = useCallback(async () => {
    setStatusLoading(true);
    setStatusError(null);
    try {
      const next = await getGitHubStatus();
      setStatus(next);
      return next;
    } catch (err) {
      setStatusError(err instanceof ApiError ? err.message : "Unable to load GitHub status.");
      return null;
    } finally {
      setStatusLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadStatus();
  }, [loadStatus]);

  async function completeConnection(pat: string, organisation?: string) {
    const next = await connectGitHub({
      personal_access_token: pat,
      ...(organisation ? { organisation } : {}),
    });

    if (next.connection_status === "selection_required") {
      const options = next.eligible_organisations ?? [];
      setEligibleOrganisations(options);
      setSelectedOrganisation(options[0]?.login ?? "");
      setSelectionAccountLogin(next.account_login);
      setShowAddForm(true);
      setSuccessMessage(null);
      setFormError(null);
      return;
    }

    setStatus(next);
    setToken("");
    setShowToken(false);
    setShowAddForm(false);
    clearSelectionState();
    setSuccessMessage(
      next.message ||
        `Connected to ${ownerDisplayName({
          organisation_name: next.organisation_name,
          organisation: next.organisation,
          account_login: next.account_login,
          owner_type: next.owner_type,
        })}.`,
    );
  }

  async function handleConnect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setFormError(null);
    setSuccessMessage(null);

    const pat = token.trim();
    if (!pat) {
      setFormError("Enter a fine-grained GitHub personal access token.");
      return;
    }

    if (selectionRequired && !selectedOrganisation) {
      setFormError("Select a GitHub organisation or personal account to continue.");
      return;
    }

    if (connecting) {
      return;
    }

    setConnecting(true);
    try {
      await completeConnection(
        pat,
        selectionRequired ? selectedOrganisation : undefined,
      );
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Unable to connect GitHub.",
      );
    } finally {
      setConnecting(false);
    }
  }

  async function handleValidateConnection(connectionId: string) {
    setFormError(null);
    setSuccessMessage(null);
    setValidatingId(connectionId);
    try {
      const result = await validateGitHubConnection(connectionId);
      const next = await getGitHubStatus();
      setStatus(next);
      if (!result.valid) {
        setFormError(result.message || "GitHub connection validation failed.");
        return;
      }
      setSuccessMessage(result.message || "GitHub connection validated successfully.");
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Unable to validate GitHub connection.",
      );
    } finally {
      setValidatingId(null);
    }
  }

  async function handleDisconnectConnection(connection: GitHubConnectionSummary) {
    const label =
      connection.organisation_name ||
      connection.organisation ||
      connection.account_login ||
      "this connection";
    const confirmed = window.confirm(
      `Disconnect ${label}? Other GitHub connections will remain intact.`,
    );
    if (!confirmed) {
      return;
    }

    setFormError(null);
    setSuccessMessage(null);
    setDisconnectingId(connection.connection_id);
    try {
      const next = await disconnectGitHubConnection(connection.connection_id);
      setStatus(next);
      setSuccessMessage(next.message || "GitHub connection disconnected.");
    } catch (err) {
      setFormError(
        err instanceof ApiError ? err.message : "Unable to disconnect GitHub connection.",
      );
    } finally {
      setDisconnectingId(null);
    }
  }

  function openAddForm() {
    setShowAddForm(true);
    setFormError(null);
    setSuccessMessage(null);
  }

  function closeAddForm() {
    setShowAddForm(false);
    setToken("");
    setShowToken(false);
    clearSelectionState();
    setFormError(null);
  }

  if (statusLoading && !status) {
    return <ConnectionPageSkeleton />;
  }

  if (statusError && !status) {
    return (
      <section className="connection-page">
        <ConnectionPageHeader onAdd={undefined} addDisabled />
        <div className="connection-card connection-card-error" role="alert">
          <div className="connection-banner connection-banner-error">
            <span className="connection-banner-icon" aria-hidden="true">
              <IconAlert />
            </span>
            <div>
              <h2>Unable to load connection status</h2>
              <p>{statusError}</p>
            </div>
          </div>
          <div className="connection-actions connection-actions-start">
            <button type="button" className="button secondary" onClick={() => void loadStatus()}>
              Retry
            </button>
          </div>
        </div>
      </section>
    );
  }

  const showTokenForm = !hasConnections || showAddForm || selectionRequired;
  const busy = connecting || validatingId !== null || disconnectingId !== null;

  return (
    <section className="connection-page">
      <ConnectionPageHeader
        onAdd={openAddForm}
        addDisabled={busy || showTokenForm}
        addHidden={!hasConnections && showTokenForm}
      />

      <section
        className="connection-overview"
        data-testid="connection-overview"
        aria-label="Connection overview"
      >
        <article className="connection-overview-card connection-overview-orgs">
          <div className="connection-overview-copy">
            <p className="connection-overview-label">Connected owners</p>
            <p className="connection-overview-hint">Unique organisations or personal accounts</p>
          </div>
          <div className="connection-overview-metric">
            <span className="connection-overview-icon" aria-hidden="true">
              <IconOrg />
            </span>
            <p className="connection-overview-value" data-testid="overview-org-count">
              {organisationCount}
            </p>
          </div>
        </article>
        <article className="connection-overview-card connection-overview-active">
          <div className="connection-overview-copy">
            <p className="connection-overview-label">Active connections</p>
            <p className="connection-overview-hint">
              of {connections.length} configured token{connections.length === 1 ? "" : "s"}
            </p>
          </div>
          <div className="connection-overview-metric">
            <span className="connection-overview-icon" aria-hidden="true">
              <IconPlug />
            </span>
            <p className="connection-overview-value" data-testid="overview-active-count">
              {activeConnectionCount}
            </p>
          </div>
        </article>
        <article
          className={`connection-overview-card connection-overview-health connection-overview-health-${health.tone}`}
          data-testid="overview-health"
        >
          <div className="connection-overview-copy">
            <p className="connection-overview-label">Connection health</p>
            <p className="connection-overview-hint">{health.detail}</p>
          </div>
          <div className="connection-overview-metric">
            <span className="connection-overview-icon" aria-hidden="true">
              {health.tone === "success" ? <IconCheck /> : <IconAlert />}
            </span>
            <p className="connection-overview-value">{health.label}</p>
          </div>
        </article>
      </section>

      {successMessage ? (
        <p className="success-text connection-feedback" role="status">
          {successMessage}
        </p>
      ) : null}
      {formError && !showTokenForm ? (
        <p className="error-text connection-feedback" role="alert">
          {formError}
        </p>
      ) : null}

      <section className="connection-card" data-testid="connection-status">
        <div className="connection-section-header">
          <div>
            <h2>Connected GitHub owners</h2>
            <p className="muted">
              Manage personal access tokens for organisations and personal accounts.
            </p>
          </div>
        </div>

        {hasConnections ? (
          <ul className="connection-card-list" data-testid="connection-list">
            {connections.map((connection) => {
              const tone = connectionStatusTone(connection.status);
              const isValidating = validatingId === connection.connection_id;
              const isDisconnecting = disconnectingId === connection.connection_id;
              const statusClass =
                connection.status.toLowerCase() === "connected"
                  ? "connected"
                  : connection.status.toLowerCase() === "invalid"
                    ? "invalid"
                    : connection.status.toLowerCase() === "disconnected"
                      ? "disconnected"
                      : "attention";

              return (
                <li
                  key={connection.connection_id}
                  className={`connection-item connection-item-${statusClass}`}
                  data-testid={`connection-card-${connection.connection_id}`}
                >
                  <div className="connection-item-body">
                    <div className="connection-item-main">
                      <div className="connection-item-title-row">
                        <div className="connection-item-heading">
                          <span className="connection-item-avatar" aria-hidden="true">
                            <IconOrg />
                          </span>
                          <div>
                            <strong className="connection-item-name">
                              {ownerDisplayName(connection)}
                            </strong>
                            <p className="connection-item-org muted">
                              {connection.organisation || "Owner unavailable"}
                              {connection.owner_type === "user"
                                ? " · personal account"
                                : " · organisation"}
                            </p>
                          </div>
                        </div>
                        <InfoBadge
                          tone={tone}
                          label={connectionStatusLabel(connection.status)}
                          icon={
                            connection.status.toLowerCase() === "connected" ? (
                              <IconCheck />
                            ) : (
                              <IconAlert />
                            )
                          }
                        />
                      </div>
                      <dl className="connection-item-meta">
                        <div>
                          <dt>Authenticated account</dt>
                          <dd>{connection.account_login || "—"}</dd>
                        </div>
                        <div>
                          <dt>Owner type</dt>
                          <dd>
                            {connection.owner_type === "user"
                              ? "Personal account"
                              : "Organisation"}
                          </dd>
                        </div>
                        <div>
                          <dt>Last validated</dt>
                          <dd>{formatTimestamp(connection.last_validated_at) || "—"}</dd>
                        </div>
                      </dl>
                    </div>
                    <div className="connection-item-actions">
                      <button
                        type="button"
                        className="button secondary"
                        onClick={() => void handleValidateConnection(connection.connection_id)}
                        disabled={busy}
                      >
                        <LoadingButtonContent loading={isValidating} loadingLabel="Validating">
                          Validate Connection
                        </LoadingButtonContent>
                      </button>
                      <button
                        type="button"
                        className="button danger"
                        onClick={() => void handleDisconnectConnection(connection)}
                        disabled={busy}
                      >
                        <LoadingButtonContent
                          loading={isDisconnecting}
                          loadingLabel="Disconnecting"
                        >
                          Disconnect
                        </LoadingButtonContent>
                      </button>
                    </div>
                  </div>
                </li>
              );
            })}
          </ul>
        ) : selectionRequired ? (
          <div className="connection-empty" data-testid="connection-empty">
            <h3>Finish owner selection</h3>
            <p className="muted">
              Multiple eligible GitHub owners were detected
              {selectionAccountLogin ? ` for ${selectionAccountLogin}` : ""}. Choose an
              organisation or personal account below to complete the connection.
            </p>
          </div>
        ) : (
          <div className="connection-empty" data-testid="connection-empty">
            <h3>No GitHub connections yet</h3>
            <p className="muted">
              Add a fine-grained personal access token to connect a GitHub organisation or personal
              account. Repository discovery stays on the Repositories screen.
            </p>
          </div>
        )}

        {showTokenForm ? (
          <form
            className="connect-form"
            onSubmit={handleConnect}
            noValidate
            data-testid="add-token-form"
          >
            <div className="connection-list-header">
              <h3>
                {selectionRequired
                  ? "Select GitHub owner"
                  : hasConnections
                    ? "Add GitHub connection"
                    : "Connect with a personal access token"}
              </h3>
              {hasConnections && !selectionRequired ? (
                <button
                  type="button"
                  className="button ghost"
                  disabled={connecting}
                  onClick={closeAddForm}
                >
                  Cancel
                </button>
              ) : null}
            </div>

            <label className="field">
              <span>Fine-grained personal access token</span>
              <div className="token-field">
                <input
                  name="personal_access_token"
                  type={showToken ? "text" : "password"}
                  autoComplete="off"
                  placeholder="github_pat_…"
                  value={token}
                  onChange={(event) => setToken(event.target.value)}
                  disabled={connecting || selectionRequired}
                  required
                />
                <button
                  type="button"
                  className="button ghost"
                  onClick={() => setShowToken((value) => !value)}
                  disabled={connecting}
                >
                  {showToken ? "Hide" : "Show"}
                </button>
              </div>
            </label>

            {selectionRequired ? (
              <label className="field" data-testid="organisation-select">
                <span>Select organisation or personal account</span>
                <select
                  name="organisation"
                  value={selectedOrganisation}
                  onChange={(event) => setSelectedOrganisation(event.target.value)}
                  disabled={connecting}
                  required
                >
                  {eligibleOrganisations.map((option) => (
                    <option key={`${option.owner_type || "organisation"}:${option.login}`} value={option.login}>
                      {organisationLabel(option)}
                    </option>
                  ))}
                </select>
                <span className="field-hint muted">
                  Owner names are never typed manually. Choose from organisations or the personal
                  account detected for this token.
                </span>
              </label>
            ) : null}

            <div className="connection-actions connection-actions-start">
              <button type="submit" className="button primary" disabled={connecting}>
                <LoadingButtonContent loading={connecting} loadingLabel="Connecting">
                  {selectionRequired
                    ? "Connect selected organisation"
                    : hasConnections
                      ? "Add connection"
                      : "Connect GitHub"}
                </LoadingButtonContent>
              </button>
              {selectionRequired ? (
                <button
                  type="button"
                  className="button ghost"
                  disabled={connecting}
                  onClick={() => {
                    clearSelectionState();
                    setFormError(null);
                    setSuccessMessage(null);
                    if (!hasConnections) {
                      setShowAddForm(false);
                    }
                  }}
                >
                  Use a different token
                </button>
              ) : null}
            </div>

            {formError ? (
              <p className="error-text" role="alert">
                {formError}
              </p>
            ) : null}
          </form>
        ) : null}
      </section>
    </section>
  );
}

function ConnectionPageHeader({
  onAdd,
  addDisabled = false,
  addHidden = false,
}: {
  onAdd?: () => void;
  addDisabled?: boolean;
  addHidden?: boolean;
}) {
  return (
    <header className="connection-header">
      <div className="connection-header-main">
        <div className="connection-header-icon" aria-hidden="true">
          <GitHubMark />
        </div>
        <div>
          <h1>Connection</h1>
          <p className="connection-lead">
            Manage your GitHub connections and organisation access.
          </p>
        </div>
      </div>
      {!addHidden && onAdd ? (
        <button
          type="button"
          className="button primary"
          onClick={onAdd}
          disabled={addDisabled}
          data-testid="add-github-token"
        >
          Add GitHub Connection
        </button>
      ) : null}
    </header>
  );
}

function InfoBadge({
  label,
  tone,
  icon,
}: {
  label: string;
  tone: "success" | "info" | "warning" | "neutral" | "danger";
  icon: ReactNode;
}) {
  return (
    <span className={`info-badge info-badge-${tone}`}>
      <span className="info-badge-icon" aria-hidden="true">
        {icon}
      </span>
      <span>{label}</span>
    </span>
  );
}

function GitHubMark() {
  return (
    <svg
      className="github-mark"
      viewBox="0 0 98 96"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      focusable="false"
    >
      <path
        fill="currentColor"
        fillRule="evenodd"
        d="M48.854 0C21.839 0 0 22 0 49.217c0 21.756 13.993 40.172 33.405 46.69 2.427.49 3.316-1.059 3.316-2.362 0-1.141-.08-5.052-.08-9.127-13.59 2.934-16.42-5.867-16.42-5.867-2.184-5.704-5.42-7.17-5.42-7.17-4.448-3.015.324-3.015.324-3.015 4.934.326 7.523 5.052 7.523 5.052 4.367 7.496 11.404 5.378 14.235 4.074.404-3.178 1.699-5.378 3.074-6.6-10.839-1.141-22.243-5.378-22.243-24.283 0-5.378 1.94-9.778 5.014-13.2-.485-1.222-2.184-6.275.486-13.038 0 0 4.125-1.304 13.426 5.052a46.97 46.97 0 0 1 12.214-1.63c4.125 0 8.33.571 12.213 1.63 9.302-6.356 13.427-5.052 13.427-5.052 2.67 6.763.97 11.816.485 13.038 3.155 3.422 5.015 7.822 5.015 13.2 0 18.905-11.404 23.06-22.324 24.283 1.78 1.548 3.316 4.481 3.316 9.126 0 6.6-.08 11.897-.08 13.526 0 1.304.89 2.853 3.316 2.364 19.412-6.52 33.405-24.935 33.405-46.691C97.707 22 75.788 0 48.854 0z"
        clipRule="evenodd"
      />
    </svg>
  );
}

function IconCheck() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M9.7 16.3 5.4 12l1.4-1.4 2.9 2.9 7.5-7.5L18.6 7l-8.9 9.3z"
      />
    </svg>
  );
}

function IconAlert() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M11 7h2v7h-2V7zm0 9h2v2h-2v-2zm1-14C6.5 2 2 6.5 2 12s4.5 10 10 10 10-4.5 10-10S17.5 2 12 2z"
      />
    </svg>
  );
}

function IconOrg() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M4 21V7l8-4 8 4v14h-6v-5h-4v5H4zm2-2h2v-5h8v5h2V8.3l-6-3-6 3V19z"
      />
    </svg>
  );
}

function IconPlug() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true" focusable="false">
      <path
        fill="currentColor"
        d="M9 2v4H7a2 2 0 0 0-2 2v2a5 5 0 0 0 4 4.9V21h2v-6.1A5 5 0 0 0 15 10V8a2 2 0 0 0-2-2h-2V2H9zm2 6h2v2a3 3 0 1 1-6 0V8h2v2h2V8z"
      />
    </svg>
  );
}
