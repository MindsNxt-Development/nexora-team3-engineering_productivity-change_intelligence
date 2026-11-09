import { useCallback, useEffect, useState, type FormEvent } from "react";

import { StateMessage } from "@/components/common/StateMessage";
import { ApiError } from "@/services/apiClient";
import {
  connectGitHub,
  disconnectGitHub,
  getGitHubStatus,
} from "@/services/githubIntegrationApi";
import type { GitHubStatus, OrganisationOption } from "@/types/github";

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
  if (option.name && option.name !== option.login) {
    return `${option.name} (${option.login})`;
  }
  return option.login;
}

export function GitHubConnectionPage() {
  const [status, setStatus] = useState<GitHubStatus | null>(null);
  const [statusLoading, setStatusLoading] = useState(true);
  const [statusError, setStatusError] = useState<string | null>(null);

  const [token, setToken] = useState("");
  const [showToken, setShowToken] = useState(false);
  const [connecting, setConnecting] = useState(false);
  const [disconnecting, setDisconnecting] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [successMessage, setSuccessMessage] = useState<string | null>(null);

  const [eligibleOrganisations, setEligibleOrganisations] = useState<OrganisationOption[]>(
    [],
  );
  const [selectedOrganisation, setSelectedOrganisation] = useState("");
  const [selectionAccountLogin, setSelectionAccountLogin] = useState<string | null>(null);

  const selectionRequired = eligibleOrganisations.length > 1;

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
    } catch (err) {
      setStatusError(err instanceof ApiError ? err.message : "Unable to load GitHub status.");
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
      setSuccessMessage(null);
      setFormError(null);
      return;
    }

    setStatus(next);
    setToken("");
    setShowToken(false);
    clearSelectionState();
    setSuccessMessage(
      next.message ||
        `Connected to ${next.organisation_name || next.organisation || "GitHub organisation"}.`,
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
      setFormError("Select a GitHub organisation to continue.");
      return;
    }

    setConnecting(true);
    try {
      await completeConnection(
        pat,
        selectionRequired ? selectedOrganisation : undefined,
      );
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Unable to connect GitHub organisation.");
    } finally {
      setConnecting(false);
    }
  }

  async function handleDisconnect() {
    setFormError(null);
    setSuccessMessage(null);
    setDisconnecting(true);
    try {
      const next = await disconnectGitHub();
      setStatus(next);
      setToken("");
      clearSelectionState();
      setSuccessMessage(next.message || "GitHub organisation disconnected.");
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Unable to disconnect GitHub.");
    } finally {
      setDisconnecting(false);
    }
  }

  if (statusLoading && !status) {
    return <StateMessage title="Connect GitHub" description="Loading connection status…" />;
  }

  if (statusError && !status) {
    return <StateMessage title="Connect GitHub" description={statusError} tone="error" />;
  }

  const connected = Boolean(status?.connected);

  return (
    <section className="panel github-panel">
      <div className="github-brand">
        <GitHubMark />
        <div>
          <h1>Connect GitHub</h1>
          <p className="muted">
            Enter a fine-grained personal access token. Nexora validates the token with GitHub,
            detects eligible organisations automatically, and stores the PAT encrypted on the
            backend. The token is never returned in API responses.
          </p>
        </div>
      </div>

      <div className="status-card" data-testid="connection-status">
        <div className="status-row">
          <span className={`chip ${connected ? "" : "warn"}`}>
            {connected ? "Connected" : selectionRequired ? "Selection required" : "Not connected"}
          </span>
          {status?.organisation ? <span className="chip">{status.organisation}</span> : null}
          {(status?.account_login || selectionAccountLogin) ? (
            <span className="chip">
              Account: {status?.account_login || selectionAccountLogin}
            </span>
          ) : null}
          {status?.membership_verified ? <span className="chip">Membership verified</span> : null}
        </div>
        {status?.organisation_name ? (
          <p className="muted status-detail">{status.organisation_name}</p>
        ) : null}
        {status?.last_validated_at ? (
          <p className="muted status-detail">
            Last validated: {formatTimestamp(status.last_validated_at)}
          </p>
        ) : null}
        {status?.message && !selectionRequired ? (
          <p className="muted status-detail">{status.message}</p>
        ) : null}
      </div>

      {connected ? (
        <div className="actions">
          <button
            type="button"
            className="button danger"
            onClick={() => void handleDisconnect()}
            disabled={disconnecting}
          >
            {disconnecting ? "Disconnecting…" : "Disconnect GitHub"}
          </button>
        </div>
      ) : (
        <form className="connect-form" onSubmit={handleConnect} noValidate>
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
              <span>Select organisation</span>
              <select
                name="organisation"
                value={selectedOrganisation}
                onChange={(event) => setSelectedOrganisation(event.target.value)}
                disabled={connecting}
                required
              >
                {eligibleOrganisations.map((option) => (
                  <option key={option.login} value={option.login}>
                    {organisationLabel(option)}
                  </option>
                ))}
              </select>
              <span className="field-hint muted">
                Multiple eligible organisations were detected for this token. Choose one to
                finish connecting. The organisation name is never typed manually.
              </span>
            </label>
          ) : null}

          <div className="actions">
            <button type="submit" className="button primary" disabled={connecting}>
              {connecting
                ? "Validating with GitHub…"
                : selectionRequired
                  ? "Connect selected organisation"
                  : "Connect GitHub"}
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
                }}
              >
                Use a different token
              </button>
            ) : null}
          </div>
        </form>
      )}

      {successMessage ? (
        <p className="success-text" role="status">
          {successMessage}
        </p>
      ) : null}
      {formError ? (
        <p className="error-text" role="alert">
          {formError}
        </p>
      ) : null}
    </section>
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
