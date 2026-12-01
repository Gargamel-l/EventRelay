import { useCallback, useEffect, useRef, useState } from "react";
import { api, displayDate, post } from "./api";
import { CopyButton, FormError, Icon, StatusBadge } from "./components";
import type { DeliveryDetail } from "./types";

export default function DeliveryDrawer({
  id,
  onClose,
  onChanged,
}: {
  id: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [detail, setDetail] = useState<DeliveryDetail | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const load = useCallback(
    async (signal?: AbortSignal) => {
      try {
        setDetail(
          await api<DeliveryDetail>(`/api/v1/deliveries/${id}`, { signal }),
        );
        setError("");
      } catch (e) {
        if (!(e instanceof DOMException && e.name === "AbortError"))
          setError(e instanceof Error ? e.message : "Could not load delivery");
      }
    },
    [id],
  );
  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    const interval = setInterval(() => {
      if (!document.hidden) void load(controller.signal);
    }, 2500);
    return () => {
      controller.abort();
      clearInterval(interval);
    };
  }, [load]);
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    panel.current?.focus();
    document.body.style.overflow = "hidden";
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
      if (event.key === "Tab" && panel.current) {
        const nodes = [
          ...panel.current.querySelectorAll<HTMLElement>(
            'button:not(:disabled), input, textarea, a[href], [tabindex="0"]',
          ),
        ];
        if (
          event.shiftKey &&
          (document.activeElement === nodes[0] ||
            document.activeElement === panel.current)
        ) {
          event.preventDefault();
          nodes[nodes.length - 1]?.focus();
        } else if (
          !event.shiftKey &&
          document.activeElement === nodes[nodes.length - 1]
        ) {
          event.preventDefault();
          nodes[0]?.focus();
        }
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.body.style.overflow = "";
      document.removeEventListener("keydown", onKey);
      previous?.focus();
    };
  }, [onClose]);
  async function replay() {
    setBusy(true);
    setError("");
    try {
      await post(`/api/v1/deliveries/${id}/replay`);
      await load();
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : "Replay failed");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div
      className="drawer-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <aside
        className="delivery-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="drawer-title"
        tabIndex={-1}
        ref={panel}
      >
        <header className="drawer-header">
          <span className="eyebrow">DELIVERY INSPECTOR</span>
          <button
            className="icon-button"
            onClick={onClose}
            aria-label="Close delivery inspector"
          >
            <Icon name="close" />
          </button>
        </header>
        <div className="drawer-body">
          <div className="drawer-title">
            <span className="event-symbol large">
              <Icon name="arrow" size={24} />
            </span>
            <h2 id="drawer-title">
              {detail?.event.event_type || "Delivery details"}
            </h2>
            <p className="mono">{id}</p>
          </div>
          <FormError message={error} />
          {!detail ? (
            <div className="loading-inline">
              <span className="spinner" />
              Loading delivery…
            </div>
          ) : (
            <>
              <div className="drawer-status">
                <StatusBadge status={detail.delivery.status} />
                {["dead", "succeeded"].includes(detail.delivery.status) && (
                  <button
                    className="button secondary compact"
                    onClick={() => void replay()}
                    disabled={busy}
                  >
                    <Icon name="refresh" size={14} />
                    {busy ? "Replaying…" : "Replay delivery"}
                  </button>
                )}
              </div>
              <dl className="detail-grid">
                <div>
                  <dt>Destination</dt>
                  <dd>{detail.delivery.endpoint_name}</dd>
                </div>
                <div>
                  <dt>Total attempts</dt>
                  <dd className="mono">{detail.delivery.attempts}</dd>
                </div>
                <div className="detail-wide">
                  <dt>Endpoint URL</dt>
                  <dd className="mono break">{detail.delivery.endpoint_url}</dd>
                </div>
                <div>
                  <dt>Created</dt>
                  <dd>{displayDate(detail.delivery.created_at)}</dd>
                </div>
                <div>
                  <dt>Manual replays</dt>
                  <dd className="mono">{detail.delivery.replay_count}</dd>
                </div>
              </dl>
              {detail.delivery.last_error && (
                <div className="delivery-error">
                  <Icon name="warning" size={16} />
                  <span>{detail.delivery.last_error}</span>
                </div>
              )}
              <section className="drawer-section">
                <div className="section-title">
                  <h3>Attempt timeline</h3>
                  <span className="count-badge">{detail.attempts.length}</span>
                </div>
                {detail.attempts.length === 0 ? (
                  <p className="muted small-text">
                    No attempts yet. The delivery is waiting for a worker.
                  </p>
                ) : (
                  <ol className="attempt-timeline">
                    {[...detail.attempts]
                      .sort((a, b) => b.number - a.number)
                      .map((attempt) => (
                        <li key={attempt.id}>
                          <span
                            className={`attempt-dot ${attempt.status_code && attempt.status_code >= 200 && attempt.status_code < 300 ? "ok" : "bad"}`}
                          >
                            <Icon
                              name={
                                attempt.status_code &&
                                attempt.status_code >= 200 &&
                                attempt.status_code < 300
                                  ? "check"
                                  : "close"
                              }
                              size={12}
                            />
                          </span>
                          <div className="attempt-content">
                            <div className="attempt-heading">
                              <b>
                                Attempt{" "}
                                {attempt.number.toString().padStart(2, "0")}
                              </b>
                              <span
                                className={`http-code ${attempt.status_code && attempt.status_code >= 200 && attempt.status_code < 300 ? "ok" : "bad"}`}
                              >
                                {attempt.status_code || "ERROR"}
                              </span>
                              <span className="mono dim">
                                {Math.round(attempt.duration_ms)} ms
                              </span>
                            </div>
                            <p>{displayDate(attempt.started_at)}</p>
                            {attempt.error && (
                              <div className="attempt-error">
                                {attempt.error}
                              </div>
                            )}
                            {attempt.response_body && (
                              <details>
                                <summary>Response body</summary>
                                <pre>{attempt.response_body}</pre>
                              </details>
                            )}
                          </div>
                        </li>
                      ))}
                  </ol>
                )}
              </section>
              <section className="drawer-section">
                <div className="section-title">
                  <h3>Event payload</h3>
                  <CopyButton
                    value={JSON.stringify(detail.event.payload, null, 2)}
                  />
                </div>
                <pre className="code-block payload">
                  {JSON.stringify(detail.event.payload, null, 2)}
                </pre>
                <div className="payload-footnote">
                  <Icon name="key" size={13} />
                  Requests are signed with your endpoint secret.
                </div>
              </section>
            </>
          )}
        </div>
        <footer className="drawer-footer">
          <span className="live-dot" />
          Delivery state refreshes every 2.5 seconds
        </footer>
      </aside>
    </div>
  );
}
