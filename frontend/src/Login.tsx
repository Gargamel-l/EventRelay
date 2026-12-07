import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api, errorText, saveToken } from "./api";
import { FormError, Icon, Logo } from "./components";
import type { Session } from "./types";

export default function Login({
  message,
  onConnected,
}: {
  message: string;
  onConnected: (session: Session) => void;
}) {
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(message);
  const requestRef = useRef<AbortController | null>(null);

  useEffect(() => () => requestRef.current?.abort(), []);

  async function connect(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    if (requestRef.current) return;

    const controller = new AbortController();
    const { signal } = controller;
    const adminToken = token.trim();
    requestRef.current = controller;
    setBusy(true);
    setError("");
    try {
      const session = await api<Session>("/api/v1/session", { signal }, adminToken);
      if (signal.aborted) return;

      saveToken(adminToken);
      onConnected(session);
    } catch (error) {
      if (!signal.aborted) setError(errorText(error));
    } finally {
      if (!signal.aborted) {
        requestRef.current = null;
        setBusy(false);
      }
    }
  }

  return (
    <main className="auth-page">
      <section className="auth-card" aria-labelledby="auth-title">
        <div className="auth-brand">
          <Logo />
        </div>
        <header className="auth-heading">
          <span className="eyebrow">DELIVERY CONSOLE</span>
          <h1 id="auth-title">Open your console.</h1>
          <p>Use your server's admin token. No username is required.</p>
        </header>
        <form className="auth-form" onSubmit={(event) => void connect(event)}>
          <label className="field-label" htmlFor="admin-token">
            Admin token
          </label>
          <input
            id="admin-token"
            type="password"
            value={token}
            onChange={(event) => setToken(event.target.value)}
            autoComplete="current-password"
            placeholder="Enter your server admin token"
            required
            autoFocus
          />
          <FormError message={error} />
          <button className="button primary auth-submit" disabled={busy}>
            <span>{busy ? "Connecting…" : "Open console"}</span>
            {busy ? (
              <span className="spinner" />
            ) : (
              <Icon name="arrow" size={17} />
            )}
          </button>
        </form>
        <div className="auth-help">
          <Icon name="code" size={17} />
          <div>
            <strong>Find your local token</strong>
            <p>
              Copy the value after <code>Admin token:</code> in the terminal
              where you started EventRelay. Use the token from your latest
              launch.
            </p>
          </div>
        </div>
        <p className="auth-session">
          <Icon name="key" size={13} />
          Stored only for this browser tab's session.
        </p>
      </section>
      <p className="auth-footer">EventRelay · reliable event delivery</p>
    </main>
  );
}
