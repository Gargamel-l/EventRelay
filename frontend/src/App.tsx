import { useCallback, useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError, getToken, post, removeToken, saveToken } from "./api";
import {
  ActivityChart,
  CopyButton,
  DeliveryTable,
  EmptyState,
  FormError,
  Icon,
  Logo,
} from "./components";
import type { IconName } from "./components";
import DeliveryDrawer from "./DeliveryDrawer";
import {
  CredentialsModal,
  EndpointForm,
  EventForm,
  ProjectForm,
} from "./Forms";
import type {
  Delivery,
  Endpoint,
  Overview,
  Page,
  Project,
  ReceiverMode,
  Session,
  Status,
} from "./types";

const pages: { id: Page; label: string; icon: IconName }[] = [
  { id: "overview", label: "Overview", icon: "grid" },
  { id: "deliveries", label: "Deliveries", icon: "arrow" },
  { id: "endpoints", label: "Endpoints", icon: "endpoint" },
  { id: "settings", label: "API & settings", icon: "code" },
];
type Dialog = "project" | "endpoint" | "event" | null;
type Credentials = {
  kind: "project" | "endpoint";
  value: string;
  title: string;
};
const num = (value: number | undefined) =>
  value === undefined ? "—" : new Intl.NumberFormat("en-US").format(value);
function errorText(error: unknown) {
  return error instanceof Error
    ? error.message
    : "Something went wrong. Please try again.";
}

export default function App() {
  const [session, setSession] = useState<Session | null>(null);
  const [authLoading, setAuthLoading] = useState(true);
  const [authMessage, setAuthMessage] = useState("");
  const [page, setPage] = useState<Page>("overview");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState(
    sessionStorage.getItem("eventrelay.project") || "",
  );
  const [overview, setOverview] = useState<Overview | null>(null);
  const [deliveries, setDeliveries] = useState<Delivery[]>([]);
  const [endpoints, setEndpoints] = useState<Endpoint[]>([]);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [projectLoading, setProjectLoading] = useState(true);
  const [error, setError] = useState("");
  const [refreshTick, setRefreshTick] = useState(0);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [credentials, setCredentials] = useState<Credentials | null>(null);
  const [selectedDelivery, setSelectedDelivery] = useState<string | null>(null);
  const [toast, setToast] = useState("");
  const [navOpen, setNavOpen] = useState(false);
  const [receiverMode, setReceiverMode] = useState<ReceiverMode>("healthy");
  const [demoBusy, setDemoBusy] = useState(false);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const project = projects.find((p) => p.id === projectId);
  const refresh = useCallback(() => setRefreshTick((value) => value + 1), []);
  const closeDialog = useCallback(() => setDialog(null), []);
  const closeDrawer = useCallback(() => setSelectedDelivery(null), []);
  const closeCredentials = useCallback(() => setCredentials(null), []);
  const notify = useCallback((message: string) => {
    setToast(message);
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(""), 5500);
  }, []);
  useEffect(
    () => () => {
      if (toastTimer.current) clearTimeout(toastTimer.current);
    },
    [],
  );

  const expireSession = useCallback(() => {
    removeToken();
    setSession(null);
    setAuthMessage(
      "Your session expired. Enter the server admin token to reconnect.",
    );
    setAuthLoading(false);
  }, []);
  useEffect(() => {
    const token = getToken();
    if (!token) {
      setAuthLoading(false);
      return;
    }
    const controller = new AbortController();
    api<Session>("/api/v1/session", { signal: controller.signal }, token)
      .then(setSession)
      .catch((e) => {
        if (e instanceof DOMException && e.name === "AbortError") return;
        setAuthMessage(errorText(e));
        removeToken();
      })
      .finally(() => {
        if (!controller.signal.aborted) setAuthLoading(false);
      });
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!session) return;
    const controller = new AbortController();
    setProjectLoading(true);
    api<Project[]>("/api/v1/projects", { signal: controller.signal })
      .then((values) => {
        setProjects(values);
        setProjectId((current) =>
          values.some((p) => p.id === current) ? current : values[0]?.id || "",
        );
        setError("");
      })
      .catch((e) => {
        if (e instanceof DOMException && e.name === "AbortError") return;
        if (e instanceof ApiError && e.status === 401) expireSession();
        else setError(errorText(e));
      })
      .finally(() => {
        if (!controller.signal.aborted) setProjectLoading(false);
      });
    return () => controller.abort();
  }, [session, expireSession]);

  useEffect(() => {
    sessionStorage.setItem("eventrelay.project", projectId);
    setOverview(null);
    setDeliveries([]);
    setEndpoints([]);
    setSelectedDelivery(null);
  }, [projectId]);
  useEffect(() => {
    if (!session || !projectId) return;
    const controller = new AbortController();
    let inProgress = false;
    let first = true;
    async function load() {
      if (inProgress) return;
      inProgress = true;
      if (first) setLoading(true);
      else setRefreshing(true);
      const suffix = `?project_id=${encodeURIComponent(projectId)}`;
      try {
        const [stats, items, targets] = await Promise.all([
          api<Overview>(`/api/v1/overview${suffix}`, {
            signal: controller.signal,
          }),
          api<Delivery[]>(`/api/v1/deliveries${suffix}&limit=100`, {
            signal: controller.signal,
          }),
          api<Endpoint[]>(`/api/v1/endpoints${suffix}`, {
            signal: controller.signal,
          }),
        ]);
        if (!controller.signal.aborted) {
          setOverview(stats);
          setDeliveries(items);
          setEndpoints(targets);
          setLastUpdated(new Date());
          setError("");
        }
        if (session?.demo_mode) {
          const mode = await api<{ mode: ReceiverMode }>(
            "/api/v1/demo/receiver",
            { signal: controller.signal },
          );
          if (!controller.signal.aborted) setReceiverMode(mode.mode);
        }
      } catch (e) {
        if (e instanceof DOMException && e.name === "AbortError") return;
        if (e instanceof ApiError && e.status === 401) expireSession();
        else if (!controller.signal.aborted) setError(errorText(e));
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
          setRefreshing(false);
        }
        inProgress = false;
        first = false;
      }
    }
    void load();
    const interval = setInterval(() => {
      if (!document.hidden) void load();
    }, 3000);
    return () => {
      controller.abort();
      clearInterval(interval);
    };
  }, [session, projectId, refreshTick, expireSession]);

  function navigate(next: Page) {
    setPage(next);
    setNavOpen(false);
  }
  async function seedDemo() {
    setDemoBusy(true);
    try {
      const result = await post<{ project_id: string; message: string }>(
        "/api/v1/demo/seed",
      );
      const values = await api<Project[]>("/api/v1/projects");
      setProjects(values);
      setProjectId(result.project_id);
      refresh();
      notify("Demo workspace ready. Six real events are being delivered.");
    } catch (e) {
      notify(errorText(e));
    } finally {
      setDemoBusy(false);
    }
  }
  async function burst() {
    if (!projectId) return;
    setDemoBusy(true);
    try {
      const result = await post<{ created: number }>("/api/v1/demo/burst", {
        project_id: projectId,
        count: 20,
      });
      notify(
        `${result.created} real events accepted. Watch the delivery queue.`,
      );
      refresh();
    } catch (e) {
      notify(errorText(e));
    } finally {
      setDemoBusy(false);
    }
  }
  async function changeMode(mode: ReceiverMode) {
    setDemoBusy(true);
    try {
      await post("/api/v1/demo/receiver", { mode });
      setReceiverMode(mode);
      notify(
        mode === "healthy"
          ? "Receiver restored. Scheduled retries will continue."
          : `Demo receiver set to ${mode}.`,
      );
    } catch (e) {
      notify(errorText(e));
    } finally {
      setDemoBusy(false);
    }
  }
  async function toggleEndpoint(endpoint: Endpoint) {
    try {
      await api(`/api/v1/endpoints/${endpoint.id}`, {
        method: "PATCH",
        body: JSON.stringify({ enabled: !endpoint.enabled }),
      });
      refresh();
      notify(
        endpoint.enabled
          ? "Endpoint disabled. Queued deliveries stop; re-enable before replaying."
          : "Endpoint enabled.",
      );
    } catch (e) {
      notify(errorText(e));
    }
  }

  if (authLoading)
    return (
      <div className="initial-loading">
        <Logo />
        <span className="spinner" />
        <p>Connecting to your relay…</p>
      </div>
    );
  if (!session)
    return (
      <Login
        message={authMessage}
        onConnected={(value) => {
          setSession(value);
          setAuthMessage("");
        }}
      />
    );
  return (
    <div className="app-shell">
      {navOpen && (
        <div className="nav-scrim" onClick={() => setNavOpen(false)} />
      )}
      <aside className={`sidebar ${navOpen ? "open" : ""}`}>
        <div className="sidebar-top">
          <Logo />
          <button
            className="icon-button mobile-only"
            onClick={() => setNavOpen(false)}
            aria-label="Close navigation"
          >
            <Icon name="close" />
          </button>
        </div>
        <div className="workspace-label">WORKSPACE</div>
        <div className="project-picker">
          <span className="project-avatar">
            {(project?.name || "ER").slice(0, 2).toUpperCase()}
          </span>
          <select
            aria-label="Select project"
            value={projectId}
            onChange={(e) => setProjectId(e.target.value)}
            disabled={projects.length === 0}
          >
            <option value="" disabled>
              {projectLoading ? "Loading…" : "No projects yet"}
            </option>
            {projects.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name}
              </option>
            ))}
          </select>
          <Icon name="chevron" size={14} />
          <button
            className="icon-button"
            onClick={() => setDialog("project")}
            aria-label="Create project"
          >
            <Icon name="plus" size={16} />
          </button>
        </div>
        <nav className="main-nav" aria-label="Main navigation">
          {pages.map((p) => (
            <button
              key={p.id}
              className={page === p.id ? "active" : ""}
              onClick={() => navigate(p.id)}
            >
              <Icon name={p.icon} size={18} />
              <span>{p.label}</span>
              {p.id === "deliveries" &&
                overview &&
                overview.totals.retry + overview.totals.dead > 0 && (
                  <span className="nav-count">
                    {overview.totals.retry + overview.totals.dead}
                  </span>
                )}
            </button>
          ))}
        </nav>
        <div className="sidebar-bottom">
          <div className="relay-illustration" aria-hidden="true">
            <svg viewBox="0 0 170 95">
              <path d="M15 48h44m51 0h44M85 14v18m0 32v18" />
              <rect x="64" y="27" width="42" height="42" rx="12" />
              <circle cx="15" cy="48" r="4" />
              <circle cx="154" cy="48" r="4" />
              <circle cx="85" cy="14" r="4" />
              <circle cx="85" cy="82" r="4" />
              <path
                className="relay-bolt"
                d="m84 36-9 13h9l-3 10 14-14h-9l4-9Z"
              />
            </svg>
          </div>
          <p>
            Every event.
            <br />
            <strong>A reliable arrival.</strong>
          </p>
          <span className="sidebar-version">EVENTRELAY / v0.1.0</span>
          <div className="sidebar-account">
            <span className="account-avatar">A</span>
            <div>
              <b>Administrator</b>
              <span>Current browser session</span>
            </div>
            <button
              className="icon-button"
              onClick={() => {
                removeToken();
                setSession(null);
                setAuthMessage("");
              }}
              title="Disconnect"
              aria-label="Disconnect"
            >
              <Icon name="logout" size={17} />
            </button>
          </div>
        </div>
      </aside>
      <div className="main-shell">
        <header className="topbar">
          <div className="breadcrumb">
            <button
              className="icon-button mobile-only"
              onClick={() => setNavOpen(true)}
              aria-label="Open navigation"
            >
              <Icon name="menu" />
            </button>
            <span>Workspace</span>
            <span className="breadcrumb-slash">/</span>
            <b>{pages.find((p) => p.id === page)?.label}</b>
          </div>
          <div className="topbar-right">
            <span className="environment">
              <span /> {session.demo_mode ? "Development" : "Workspace"}
            </span>
            <a
              href="/docs"
              target="_blank"
              rel="noreferrer"
              className="docs-link"
            >
              API docs
              <Icon name="external" size={13} />
            </a>
          </div>
        </header>
        <main className="page-content">
          <div className="page-heading">
            <div>
              <div className="eyebrow">YOUR EVENTS, IN MOTION</div>
              <h1>
                {page === "overview"
                  ? "Delivery overview"
                  : page === "deliveries"
                    ? "Every delivery, traced."
                    : page === "endpoints"
                      ? "Connected destinations."
                      : "Built for your application."}
              </h1>
              <p>
                {page === "overview"
                  ? "A clear view of what’s moving, what’s arrived, and what needs attention."
                  : page === "deliveries"
                    ? "Follow an event from its first attempt to its final destination."
                    : page === "endpoints"
                      ? "Connect your services. Keep each destination moving at its own pace."
                      : "Everything you need to connect, publish and verify."}
              </p>
            </div>
            <div className="heading-actions">
              <button
                className={`icon-button refresh-button ${refreshing ? "refreshing" : ""}`}
                onClick={refresh}
                disabled={!projectId || loading}
                aria-label="Refresh data"
                title="Refresh data"
              >
                <Icon name="refresh" size={17} />
              </button>
              <button
                className="button primary"
                onClick={() =>
                  setDialog(
                    page === "endpoints"
                      ? "endpoint"
                      : projectId
                        ? "event"
                        : "project",
                  )
                }
                disabled={page === "endpoints" && !projectId}
              >
                <Icon name={page === "endpoints" ? "plus" : "send"} size={15} />
                {page === "endpoints"
                  ? "Add endpoint"
                  : projectId
                    ? "Publish event"
                    : "Create project"}
              </button>
            </div>
          </div>
          {error && (
            <div className="page-error" role="alert">
              <Icon name="warning" size={18} />
              <span>{error}</span>
              <button className="button ghost compact" onClick={refresh}>
                Try again
                <Icon name="refresh" size={13} />
              </button>
            </div>
          )}
          {projectLoading ? (
            <div className="loading-inline">
              <span className="spinner" />
              Loading workspace…
            </div>
          ) : !projectId ? (
            <Welcome
              demo={session.demo_mode}
              busy={demoBusy}
              onCreate={() => setDialog("project")}
              onDemo={() => void seedDemo()}
            />
          ) : (
            <>
              {page === "overview" && (
                <>
                  <OverviewPage
                    overview={overview}
                    endpoints={endpoints}
                    loading={loading}
                    onSelect={setSelectedDelivery}
                    onViewAll={() => navigate("deliveries")}
                    onPublish={() => setDialog("event")}
                    onEndpoint={() => setDialog("endpoint")}
                  />
                  {session.demo_mode && (
                    <DemoLab
                      mode={receiverMode}
                      busy={demoBusy}
                      onMode={(mode) => void changeMode(mode)}
                      onBurst={() => void burst()}
                      onSeed={() => void seedDemo()}
                    />
                  )}
                </>
              )}
              {page === "deliveries" && (
                <DeliveriesPage
                  deliveries={deliveries}
                  loading={loading}
                  onSelect={setSelectedDelivery}
                  onPublish={() => setDialog("event")}
                />
              )}
              {page === "endpoints" && (
                <EndpointsPage
                  endpoints={endpoints}
                  onCreate={() => setDialog("endpoint")}
                  onToggle={(endpoint) => void toggleEndpoint(endpoint)}
                  loading={loading}
                />
              )}
              {page === "settings" && (
                <SettingsPage project={project} session={session} />
              )}
            </>
          )}
          <footer className="page-footer">
            <span>
              <span className={`live-dot ${error ? "offline" : ""}`} />
              {error
                ? "Connection needs attention"
                : lastUpdated
                  ? "Connected · updates every 3s"
                  : "Console connected"}
            </span>
            <span className="mono">
              {lastUpdated
                ? `LAST SYNC ${lastUpdated.toLocaleTimeString([], { hour12: false })}`
                : "EVENTRELAY CONSOLE"}
              <span className="footer-separator">/</span>
              {session.transport === "rabbitmq" ? "RABBITMQ" : "DATABASE"}{" "}
              TRANSPORT
            </span>
          </footer>
        </main>
      </div>
      {dialog === "project" && (
        <ProjectForm
          onClose={closeDialog}
          onCreated={(created, key) => {
            setProjects((current) => [...current, created]);
            setProjectId(created.id);
            setDialog(null);
            setCredentials({
              kind: "project",
              value: key,
              title: "A new project, ready to go.",
            });
            notify("Project created. Add your first endpoint next.");
          }}
        />
      )}
      {dialog === "endpoint" && projectId && (
        <EndpointForm
          projectId={projectId}
          onClose={closeDialog}
          onCreated={(endpoint, secret) => {
            setEndpoints((current) => [...current, endpoint]);
            setDialog(null);
            setCredentials({
              kind: "endpoint",
              value: secret,
              title: "Destination connected.",
            });
            refresh();
          }}
        />
      )}
      {dialog === "event" && projectId && (
        <EventForm
          projectId={projectId}
          endpointCount={endpoints.filter((e) => e.enabled).length}
          onClose={closeDialog}
          onCreated={(message) => {
            setDialog(null);
            refresh();
            notify(message);
          }}
        />
      )}
      {credentials && (
        <CredentialsModal
          title={credentials.title}
          kind={credentials.kind}
          secret={credentials.value}
          onClose={closeCredentials}
        />
      )}
      {selectedDelivery && (
        <DeliveryDrawer
          id={selectedDelivery}
          onClose={closeDrawer}
          onChanged={() => {
            refresh();
            notify("Delivery queued for replay.");
          }}
        />
      )}
      {toast && (
        <div className="toast" role="status">
          <span>
            <Icon name="activity" size={17} />
          </span>
          <p>{toast}</p>
          <button
            className="icon-button"
            onClick={() => setToast("")}
            aria-label="Dismiss notification"
          >
            <Icon name="close" size={15} />
          </button>
        </div>
      )}
    </div>
  );
}

function Login({
  message,
  onConnected,
}: {
  message: string;
  onConnected: (session: Session) => void;
}) {
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(message);
  async function connect(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const session = await api<Session>("/api/v1/session", {}, token.trim());
      saveToken(token.trim());
      onConnected(session);
    } catch (e) {
      setError(errorText(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="login-page">
      <div className="login-decor" aria-hidden="true">
        <svg viewBox="0 0 600 700">
          <g fill="none" stroke="currentColor">
            <rect x="100" y="180" width="400" height="350" rx="110" />
            <rect x="145" y="225" width="310" height="260" rx="90" />
            <path d="M0 355h235m130 0h235M300 0v290m0 130v280" />
            <circle cx="300" cy="355" r="65" />
            <circle cx="100" cy="355" r="9" />
            <circle cx="500" cy="355" r="9" />
            <circle cx="300" cy="180" r="9" />
            <circle cx="300" cy="530" r="9" />
          </g>
          <path fill="#e6b96b" d="m303 312-37 47h29l-10 38 51-53h-32l14-32Z" />
        </svg>
      </div>
      <div className="login-content">
        <Logo />
        <span className="eyebrow">RELIABLE BY DESIGN</span>
        <h1>
          Your events.
          <br />
          Their destination.
          <br />
          <em>Connected.</em>
        </h1>
        <p>
          Inspect every attempt, recover from failures,
          <br />
          and keep your webhooks moving.
        </p>
        <div className="login-footnote">
          <span className="live-dot" />
          Built to handle the unexpected.
        </div>
      </div>
      <div className="login-form-area">
        <div className="login-card">
          <span className="small-key">
            <Icon name="key" size={22} />
          </span>
          <span className="eyebrow">DELIVERY CONSOLE</span>
          <h2>Welcome to your relay.</h2>
          <p>Connect with the admin token configured on your server.</p>
          <form onSubmit={(event) => void connect(event)}>
            <label className="field-label" htmlFor="admin-token">
              Admin token
            </label>
            <input
              id="admin-token"
              type="password"
              value={token}
              onChange={(e) => setToken(e.target.value)}
              autoComplete="current-password"
              placeholder="Enter your server admin token"
              required
              autoFocus
            />
            <FormError message={error} />
            <button className="button primary login-submit" disabled={busy}>
              {busy ? (
                <span className="spinner" />
              ) : (
                <Icon name="arrow" size={17} />
              )}{" "}
              {busy ? "Connecting…" : "Open console"}
            </button>
          </form>
          <div className="login-hint">
            <Icon name="code" size={16} />
            <p>
              Local setup?
              <br />
              <span>
                Use the value of <code>EVENTRELAY_ADMIN_TOKEN</code> from your
                server environment.
              </span>
            </p>
          </div>
          <span className="session-note">
            Stored for this browser tab’s session only.
          </span>
        </div>
        <span className="login-version">
          EVENTRELAY / OPEN SOURCE DELIVERY INFRASTRUCTURE
        </span>
      </div>
    </div>
  );
}

function Welcome({
  demo,
  busy,
  onCreate,
  onDemo,
}: {
  demo: boolean;
  busy: boolean;
  onCreate: () => void;
  onDemo: () => void;
}) {
  return (
    <section className="welcome-panel">
      <div className="welcome-copy">
        <span className="welcome-pill">
          <span />
          YOUR RELAY IS READY
        </span>
        <h2>
          Let’s get your first
          <br />
          event moving.
        </h2>
        <p>
          Create a project, connect a destination, and publish an event. Every
          delivery gets a traceable history.
        </p>
        <div className="welcome-actions">
          <button className="button primary" onClick={onCreate}>
            <Icon name="plus" size={16} />
            Create your first project
          </button>
          {demo && (
            <button
              className="button secondary"
              onClick={onDemo}
              disabled={busy}
            >
              {busy ? (
                <span className="spinner" />
              ) : (
                <Icon name="play" size={15} />
              )}
              Explore with real demo events
            </button>
          )}
        </div>
      </div>
      <div className="welcome-steps">
        <div>
          <span>01</span>
          <Icon name="box" size={20} />
          <b>A home for your events</b>
          <p>Projects separate your applications.</p>
        </div>
        <div>
          <span>02</span>
          <Icon name="endpoint" size={20} />
          <b>A connected destination</b>
          <p>Subscribe endpoints to event types.</p>
        </div>
        <div>
          <span>03</span>
          <Icon name="send" size={20} />
          <b>A reliable arrival</b>
          <p>Publish, inspect, and recover.</p>
        </div>
      </div>
    </section>
  );
}

function OverviewPage({
  overview,
  endpoints,
  loading,
  onSelect,
  onViewAll,
  onPublish,
  onEndpoint,
}: {
  overview: Overview | null;
  endpoints: Endpoint[];
  loading: boolean;
  onSelect: (id: string) => void;
  onViewAll: () => void;
  onPublish: () => void;
  onEndpoint: () => void;
}) {
  const stats = overview?.totals;
  const queued = stats
    ? stats.pending + stats.in_flight + stats.retry
    : undefined;
  return (
    <>
      <div className={`stats-grid ${loading ? "is-loading" : ""}`}>
        <StatCard
          label="Events accepted"
          value={num(stats?.events)}
          icon="box"
          note="Persisted before delivery"
        />
        <StatCard
          label="Successfully delivered"
          value={num(stats?.succeeded)}
          icon="check"
          note="Confirmed by destination"
          tone="sage"
        />
        <StatCard
          label="In the queue"
          value={num(queued)}
          icon="clock"
          note={
            stats
              ? `${stats.retry} retrying · ${stats.in_flight} in flight`
              : "Waiting for delivery data"
          }
          tone="amber"
        />
        <StatCard
          label="Needs attention"
          value={num(stats?.dead)}
          icon="warning"
          note="Retry budget exhausted"
          tone="rose"
        />
      </div>
      <div className="overview-middle">
        <section className="panel activity-panel">
          <div className="panel-heading">
            <div>
              <h2>Delivery activity</h2>
              <p>Every arrival and every retry, in view.</p>
            </div>
            <span className="time-period">
              <Icon name="clock" size={12} />
              Last 24 hours
            </span>
          </div>
          <div className="chart-legend">
            <span>
              <i className="legend-dot success" />
              Delivered
            </span>
            <span>
              <i className="legend-dot failure" />
              Failed
            </span>
            <span className="chart-timezone">
              {Intl.DateTimeFormat().resolvedOptions().timeZone}
            </span>
          </div>
          <ActivityChart data={overview?.activity || []} />
        </section>
        <section className="panel health-panel">
          <div className="panel-heading">
            <h2>Delivery health</h2>
            <Icon name="activity" size={16} />
          </div>
          <div className="health-core">
            <div className="health-ring">
              <svg viewBox="0 0 130 130" aria-hidden="true">
                <circle
                  cx="65"
                  cy="65"
                  r="53"
                  fill="none"
                  stroke="#2b322c"
                  strokeWidth="6"
                />
                <circle
                  cx="65"
                  cy="65"
                  r="53"
                  fill="none"
                  stroke={stats?.dead ? "#e6b96b" : "#b7cda5"}
                  strokeWidth="6"
                  strokeLinecap="round"
                  strokeDasharray={`${((overview?.success_rate || 0) / 100) * 333} 333`}
                  transform="rotate(-90 65 65)"
                />
              </svg>
              <div>
                <b>
                  {overview && stats && stats.deliveries > 0
                    ? `${overview.success_rate.toFixed(1)}%`
                    : "—"}
                </b>
                <span>success rate</span>
              </div>
            </div>
            <p>
              {stats && stats.deliveries > 0
                ? stats.dead > 0
                  ? "Some deliveries need a closer look."
                  : "Keeping your events moving."
                : "Ready for your first delivery."}
            </p>
          </div>
          <div className="health-detail">
            <span>Average attempt latency</span>
            <strong className="mono">
              {overview ? `${Math.round(overview.avg_latency_ms)} ms` : "—"}
            </strong>
          </div>
          <div className="health-detail">
            <span>Active endpoints</span>
            <strong className="mono">
              {endpoints.filter((e) => e.enabled).length}
              <span> / {endpoints.length}</span>
            </strong>
          </div>
        </section>
      </div>
      <section className="panel recent-panel">
        <div className="panel-heading">
          <div className="section-title">
            <h2>Recent deliveries</h2>
            <span className="count-badge">{num(stats?.deliveries)}</span>
          </div>
          <button className="text-button" onClick={onViewAll}>
            View all deliveries
            <Icon name="arrow" size={14} />
          </button>
        </div>
        {overview?.recent_deliveries.length ? (
          <DeliveryTable
            compact
            deliveries={overview.recent_deliveries.slice(0, 6)}
            onSelect={onSelect}
          />
        ) : loading ? (
          <div className="loading-inline">
            <span className="spinner" />
            Loading deliveries…
          </div>
        ) : (
          <EmptyState
            icon="send"
            title="Good things start with an event."
            description={
              endpoints.length
                ? "Publish your first event to see its journey here."
                : "Connect an endpoint, then send your first event."
            }
          >
            <button
              className="button secondary compact"
              onClick={endpoints.length ? onPublish : onEndpoint}
            >
              <Icon name={endpoints.length ? "send" : "plus"} size={14} />
              {endpoints.length ? "Publish an event" : "Connect an endpoint"}
            </button>
          </EmptyState>
        )}
      </section>
    </>
  );
}
function StatCard({
  label,
  value,
  icon,
  note,
  tone = "neutral",
}: {
  label: string;
  value: string;
  icon: IconName;
  note: string;
  tone?: string;
}) {
  return (
    <article className={`stat-card ${tone}`}>
      <div className="stat-label">
        {label}
        <span>
          <Icon name={icon} size={16} />
        </span>
      </div>
      <strong className="stat-value">{value}</strong>
      <p>
        <span className="stat-mini-dot" />
        {note}
      </p>
    </article>
  );
}

function DemoLab({
  mode,
  busy,
  onMode,
  onBurst,
  onSeed,
}: {
  mode: ReceiverMode;
  busy: boolean;
  onMode: (mode: ReceiverMode) => void;
  onBurst: () => void;
  onSeed: () => void;
}) {
  return (
    <section className="demo-lab">
      <div className="demo-intro">
        <span className="lab-icon">
          <Icon name="activity" size={20} />
        </span>
        <div>
          <h3>
            Failure lab <span>DEMO</span>
          </h3>
          <p>Break a receiver. Watch retries. Bring it back.</p>
        </div>
      </div>
      <div className="receiver-control">
        <span className="eyebrow">DEMO RECEIVER</span>
        <div className="segmented" aria-label="Demo receiver mode">
          {(["healthy", "failing", "slow"] as ReceiverMode[]).map((value) => (
            <button
              key={value}
              className={mode === value ? `selected ${value}` : ""}
              onClick={() => onMode(value)}
              disabled={busy}
              aria-pressed={mode === value}
            >
              <span />
              {value === "healthy"
                ? "Healthy"
                : value === "failing"
                  ? "503 errors"
                  : "Timeouts"}
            </button>
          ))}
        </div>
      </div>
      <div className="demo-actions">
        <button
          className="button secondary compact"
          onClick={onBurst}
          disabled={busy}
        >
          {busy ? <span className="spinner" /> : <Icon name="send" size={14} />}
          Send 20 events
        </button>
        <button className="text-button subtle" onClick={onSeed} disabled={busy}>
          Open demo project
          <Icon name="arrow" size={13} />
        </button>
      </div>
    </section>
  );
}

function DeliveriesPage({
  deliveries,
  loading,
  onSelect,
  onPublish,
}: {
  deliveries: Delivery[];
  loading: boolean;
  onSelect: (id: string) => void;
  onPublish: () => void;
}) {
  const [query, setQuery] = useState("");
  const [status, setStatus] = useState("all");
  const filtered = deliveries.filter(
    (d) =>
      (status === "all" || d.status === status) &&
      (!query ||
        `${d.id} ${d.event_type} ${d.endpoint_name} ${d.endpoint_url}`
          .toLowerCase()
          .includes(query.toLowerCase())),
  );
  const filters: { value: "all" | Status; label: string }[] = [
    { value: "all", label: "All deliveries" },
    { value: "succeeded", label: "Delivered" },
    { value: "retry", label: "Retrying" },
    { value: "dead", label: "Failed" },
    { value: "pending", label: "Queued" },
    { value: "in_flight", label: "In flight" },
  ];
  return (
    <section className="panel deliveries-panel">
      <div className="table-toolbar">
        <div className="search-box">
          <Icon name="search" size={17} />
          <input
            aria-label="Search deliveries"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Search events, IDs or destinations…"
          />
          {query && (
            <button
              className="icon-button"
              onClick={() => setQuery("")}
              aria-label="Clear search"
            >
              <Icon name="close" size={14} />
            </button>
          )}
        </div>
        <span className="small-text dim">
          Showing latest {deliveries.length} deliveries
        </span>
      </div>
      <div className="filter-tabs">
        {filters.map((f) => (
          <button
            key={f.value}
            className={status === f.value ? "selected" : ""}
            onClick={() => setStatus(f.value)}
          >
            {f.label}
            <span>
              {f.value === "all"
                ? deliveries.length
                : deliveries.filter((d) => d.status === f.value).length}
            </span>
          </button>
        ))}
      </div>
      {filtered.length ? (
        <DeliveryTable deliveries={filtered} onSelect={onSelect} />
      ) : loading ? (
        <div className="loading-inline">
          <span className="spinner" />
          Loading deliveries…
        </div>
      ) : (
        <EmptyState
          icon={query || status !== "all" ? "search" : "arrow"}
          title={
            query || status !== "all"
              ? "No matching deliveries."
              : "Your delivery history starts here."
          }
          description={
            query || status !== "all"
              ? "Try a different search or status filter."
              : "Publish an event to a connected endpoint to see every delivery attempt."
          }
        >
          {!query && status === "all" && (
            <button className="button secondary compact" onClick={onPublish}>
              <Icon name="send" size={14} />
              Publish event
            </button>
          )}
        </EmptyState>
      )}
      <div className="table-bottom">
        <span>
          <span className="live-dot" />
          Live delivery history
        </span>
        <span>
          {filtered.length} result{filtered.length === 1 ? "" : "s"}
        </span>
      </div>
    </section>
  );
}

function EndpointsPage({
  endpoints,
  onCreate,
  onToggle,
  loading,
}: {
  endpoints: Endpoint[];
  onCreate: () => void;
  onToggle: (endpoint: Endpoint) => void;
  loading: boolean;
}) {
  return (
    <>
      <div className="endpoints-summary">
        <span className="live-dot" />
        {endpoints.filter((e) => e.enabled).length} active
        <span className="summary-divider">/</span>
        {endpoints.length} destinations
        <span className="summary-right">
          <Icon name="key" size={13} />
          HMAC-SHA256 signed requests
        </span>
      </div>
      {loading && !endpoints.length ? (
        <div className="loading-inline">
          <span className="spinner" />
          Loading endpoints…
        </div>
      ) : endpoints.length ? (
        <div className="endpoint-grid">
          {endpoints.map((endpoint) => (
            <article
              className={`endpoint-card ${endpoint.enabled ? "" : "paused"}`}
              key={endpoint.id}
            >
              <div className="endpoint-card-top">
                <span className="endpoint-icon">
                  <Icon name="endpoint" size={21} />
                </span>
                <span
                  className={`endpoint-state ${endpoint.enabled ? "enabled" : ""}`}
                >
                  <span />
                  {endpoint.enabled ? "Active" : "Disabled"}
                </span>
              </div>
              <h2>{endpoint.name}</h2>
              <p className="endpoint-url mono">{endpoint.url}</p>
              <div className="endpoint-tags">
                {endpoint.event_types.map((type) => (
                  <span key={type}>
                    {type === "*" ? "All event types" : type}
                  </span>
                ))}
              </div>
              <div className="endpoint-info">
                <span>Rate limit</span>
                <strong className="mono">
                  {endpoint.rate_limit_per_second}
                  <small> requests / sec</small>
                </strong>
              </div>
              <div className="endpoint-card-bottom">
                <span className="mono dim">{endpoint.id.slice(0, 8)}</span>
                <button
                  className="button ghost compact"
                  onClick={() => onToggle(endpoint)}
                >
                  <Icon name={endpoint.enabled ? "pause" : "play"} size={14} />
                  {endpoint.enabled ? "Disable" : "Enable"}
                </button>
              </div>
            </article>
          ))}
          <button className="add-endpoint-card" onClick={onCreate}>
            <span>
              <Icon name="plus" size={23} />
            </span>
            <b>Add a destination</b>
            <p>Connect another service to your events.</p>
          </button>
        </div>
      ) : (
        <section className="panel">
          <EmptyState
            icon="endpoint"
            title="Your events need a destination."
            description="Connect an HTTP endpoint, choose its event types, and let EventRelay handle the delivery."
          >
            <button className="button primary compact" onClick={onCreate}>
              <Icon name="plus" size={14} />
              Add your first endpoint
            </button>
          </EmptyState>
        </section>
      )}
      <div className="info-strip">
        <Icon name="endpoint" size={19} />
        <p>
          <b>Independent destinations. Predictable delivery.</b>
          <br />
          Each endpoint has its own rate limit and retry schedule. Failed
          deliveries remain inspectable and can be replayed manually.
        </p>
      </div>
    </>
  );
}

function SettingsPage({
  project,
  session,
}: {
  project: Project | undefined;
  session: Session;
}) {
  const [tab, setTab] = useState<"publish" | "verify">("publish");
  const origin = window.location.origin;
  const publish = `curl -X POST ${origin}/api/v1/events \\\n  -H "Content-Type: application/json" \\\n  -H "X-API-Key: YOUR_PROJECT_API_KEY" \\\n  -d '{\n    "project_id": "${project?.id || "PROJECT_ID"}",\n    "event_type": "order.created",\n    "idempotency_key": "order-1042-created",\n    "payload": {\n      "order_id": "ord_1042",\n      "amount": 2490\n    }\n  }'`;
  const verify = `import hashlib\nimport hmac\nimport time\n\n# Use the exact raw HTTP request body.\ntimestamp = request.headers["X-EventRelay-Timestamp"]\nsignature = request.headers["X-EventRelay-Signature"]\nif abs(time.time() - float(timestamp)) > 300:\n    raise ValueError("Expired webhook")\n\nsigned = timestamp.encode() + b"." + raw_body\nexpected = "v1=" + hmac.new(\n    endpoint_secret.encode(), signed, hashlib.sha256\n).hexdigest()\n\nif not hmac.compare_digest(expected, signature):\n    raise ValueError("Invalid signature")\n\n# Deduplicate using X-EventRelay-Id before side effects.`;
  return (
    <div className="settings-layout">
      <section className="panel integration-panel">
        <div className="panel-heading">
          <div>
            <h2>From your app to everywhere.</h2>
            <p>Publish once. Let EventRelay take it from here.</p>
          </div>
          <span className="code-badge">REST API</span>
        </div>
        <div className="code-tabs">
          <button
            onClick={() => setTab("publish")}
            className={tab === "publish" ? "selected" : ""}
          >
            Publish an event
          </button>
          <button
            onClick={() => setTab("verify")}
            className={tab === "verify" ? "selected" : ""}
          >
            Verify a webhook
          </button>
          <CopyButton value={tab === "publish" ? publish : verify} />
        </div>
        <pre className="code-block integration-code">
          {tab === "publish" ? publish : verify}
        </pre>
        <div className="integration-footnote">
          <Icon name={tab === "publish" ? "key" : "refresh"} size={16} />
          <p>
            {tab === "publish"
              ? "Project keys can only publish events to their own project. Use the key shown when the project was created."
              : "Delivery is at least once within the retry policy. Make your receiver idempotent and reject stale timestamps."}
          </p>
        </div>
      </section>
      <div className="settings-side">
        <section className="panel project-settings">
          <div className="panel-heading">
            <h2>Project details</h2>
            <Icon name="box" size={17} />
          </div>
          <dl>
            <dt>Name</dt>
            <dd>{project?.name}</dd>
            <dt>Project ID</dt>
            <dd className="mono id-copy">
              {project?.id}
              <CopyButton value={project?.id || ""} label="Copy" />
            </dd>
            <dt>Transport</dt>
            <dd>
              <span className="transport-tag">
                <span />
                {session.transport === "rabbitmq"
                  ? "RabbitMQ"
                  : "Database queue"}
              </span>
            </dd>
            <dt>API base URL</dt>
            <dd className="mono break">{origin}/api/v1</dd>
          </dl>
        </section>
        <a className="docs-card" href="/docs" target="_blank" rel="noreferrer">
          <span>
            <Icon name="code" size={22} />
            <Icon name="external" size={16} />
          </span>
          <h3>Explore the API.</h3>
          <p>
            Interactive reference for events, endpoints and delivery operations.
          </p>
          <b>
            Open API reference
            <Icon name="arrow" size={15} />
          </b>
        </a>
      </div>
    </div>
  );
}
