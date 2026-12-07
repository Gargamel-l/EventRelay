import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";
import type { Activity, Delivery, Status } from "./types";
import { relativeTime } from "./api";

export type IconName =
  | "grid"
  | "arrow"
  | "endpoint"
  | "code"
  | "plus"
  | "chevron"
  | "external"
  | "check"
  | "close"
  | "copy"
  | "search"
  | "refresh"
  | "activity"
  | "clock"
  | "send"
  | "key"
  | "logout"
  | "menu"
  | "box"
  | "warning"
  | "pause"
  | "play"
  | "filter";
const paths: Record<IconName, ReactNode> = {
  grid: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="1.5" />
      <rect x="14" y="3" width="7" height="7" rx="1.5" />
      <rect x="3" y="14" width="7" height="7" rx="1.5" />
      <rect x="14" y="14" width="7" height="7" rx="1.5" />
    </>
  ),
  arrow: (
    <>
      <path d="M4 12h15m-6-6 6 6-6 6" />
    </>
  ),
  endpoint: (
    <>
      <rect x="3" y="3" width="7" height="7" rx="2" />
      <rect x="14" y="14" width="7" height="7" rx="2" />
      <path d="M10 6h5a3 3 0 0 1 3 3v5M6 10v5a3 3 0 0 0 3 3h5" />
    </>
  ),
  code: (
    <>
      <path d="m8 6-6 6 6 6m8-12 6 6-6 6m-3-15-2 18" />
    </>
  ),
  plus: <path d="M12 5v14M5 12h14" />,
  chevron: <path d="m7 10 5 5 5-5" />,
  external: (
    <>
      <path d="M14 3h7v7m0-7L10 14" />
      <path d="M10 3H6a3 3 0 0 0-3 3v12a3 3 0 0 0 3 3h12a3 3 0 0 0 3-3v-4" />
    </>
  ),
  check: <path d="m5 12 4 4L19 6" />,
  close: <path d="m6 6 12 12M6 18 18 6" />,
  copy: (
    <>
      <rect x="8" y="8" width="12" height="13" rx="2" />
      <path d="M16 8V5a2 2 0 0 0-2-2H5a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h3" />
    </>
  ),
  search: (
    <>
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="m16 16 5 5" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 7v5h-5M4 17v-5h5" />
      <path d="M6 7a7 7 0 0 1 11-2l3 3M4 16l3 3a7 7 0 0 0 11-2" />
    </>
  ),
  activity: <path d="M2 12h5l3-8 4 16 3-8h5" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  send: (
    <>
      <path d="m21 3-7 18-4-7-7-4L21 3Z" />
      <path d="m21 3-11 11" />
    </>
  ),
  key: (
    <>
      <circle cx="8" cy="8" r="5" />
      <path d="m12 12 9 9m-4-4 3-3m-6 0 3-3" />
    </>
  ),
  logout: (
    <>
      <path d="M10 4H5v16h5m5-12 4 4-4 4m-6-4h10" />
    </>
  ),
  menu: <path d="M4 6h16M4 12h16M4 18h16" />,
  box: (
    <>
      <path d="m12 3 9 5-9 5-9-5 9-5Zm-9 5v9l9 5 9-5V8M12 13v9" />
    </>
  ),
  warning: (
    <>
      <path d="M10.3 4a2 2 0 0 1 3.4 0l8 14a2 2 0 0 1-1.7 3H4a2 2 0 0 1-1.7-3l8-14Z" />
      <path d="M12 9v4m0 4h.01" />
    </>
  ),
  pause: (
    <>
      <path d="M8 5v14M16 5v14" />
    </>
  ),
  play: <path d="m7 4 14 8-14 8V4Z" />,
  filter: (
    <>
      <path d="M4 5h16M7 12h10m-7 7h4" />
    </>
  ),
};
export function Icon({
  name,
  size = 18,
  className = "",
}: {
  name: IconName;
  size?: number;
  className?: string;
}) {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      className={className}
    >
      {paths[name]}
    </svg>
  );
}
export function Logo({ small = false }: { small?: boolean }) {
  return (
    <div className={`brand ${small ? "small" : ""}`}>
      <span className="brand-mark">
        <svg viewBox="0 0 40 40" aria-hidden="true">
          <path
            d="M11 12h10l-5 8h13l-11 10 3-8H10l6-8h-5z"
            fill="currentColor"
          />
        </svg>
      </span>
      <span>
        EventRelay<span className="brand-dot">.</span>
      </span>
    </div>
  );
}
export const statusLabels: Record<Status, string> = {
  pending: "Queued",
  in_flight: "In flight",
  retry: "Retrying",
  succeeded: "Delivered",
  dead: "Failed",
};
export function StatusBadge({ status }: { status: Status }) {
  return (
    <span className={`status-badge ${status}`}>
      <span />
      {statusLabels[status] || status}
    </span>
  );
}

export function EmptyState({
  icon = "box",
  title,
  description,
  children,
}: {
  icon?: IconName;
  title: string;
  description: string;
  children?: ReactNode;
}) {
  return (
    <div className="empty-state">
      <span className="empty-icon">
        <Icon name={icon} size={26} />
      </span>
      <h3>{title}</h3>
      <p>{description}</p>
      {children}
    </div>
  );
}

export function CopyButton({
  value,
  label = "Copy",
}: {
  value: string;
  label?: string;
}) {
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState(false);
  const timeout = useRef<ReturnType<typeof setTimeout> | null>(null);
  useEffect(
    () => () => {
      if (timeout.current) clearTimeout(timeout.current);
    },
    [],
  );
  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setError(false);
      if (timeout.current) clearTimeout(timeout.current);
      timeout.current = setTimeout(() => setCopied(false), 1800);
    } catch {
      setError(true);
    }
  }
  return (
    <button
      className="button ghost compact"
      onClick={copy}
      type="button"
      title={error ? "Clipboard unavailable. Select and copy the text." : label}
    >
      <Icon name={copied ? "check" : "copy"} size={14} />
      {copied ? "Copied" : error ? "Select to copy" : label}
    </button>
  );
}

export function Modal({
  title,
  subtitle,
  children,
  onClose,
  wide = false,
  closeDisabled = false,
}: {
  title: string;
  subtitle?: string;
  children: ReactNode;
  onClose: () => void;
  wide?: boolean;
  closeDisabled?: boolean;
}) {
  const dialogRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const previousFocus = document.activeElement as HTMLElement | null;
    const initialFocus = dialogRef.current?.querySelector<HTMLElement>(
      "input, textarea, select, button",
    );
    initialFocus?.focus();
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = "";
      previousFocus?.focus();
    };
  }, []);

  useEffect(() => {
    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape" && !closeDisabled) onClose();
      if (event.key !== "Tab" || !dialogRef.current) return;

      const focusableElements = [
        ...dialogRef.current.querySelectorAll<HTMLElement>(
          'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]',
        ),
      ];
      const firstElement = focusableElements[0];
      const lastElement = focusableElements[focusableElements.length - 1];
      const activeElement = document.activeElement;
      if (!focusableElements.some((element) => element === activeElement)) {
        event.preventDefault();
        (event.shiftKey ? lastElement : firstElement)?.focus();
      } else if (event.shiftKey && activeElement === firstElement) {
        event.preventDefault();
        lastElement?.focus();
      } else if (!event.shiftKey && activeElement === lastElement) {
        event.preventDefault();
        firstElement?.focus();
      }
    }
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, [onClose, closeDisabled]);
  return (
    <div
      className="modal-backdrop"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget && !closeDisabled) onClose();
      }}
    >
      <div
        className={`modal ${wide ? "wide" : ""}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby="modal-title"
        ref={dialogRef}
      >
        <div className="modal-heading">
          <div>
            <span className="eyebrow">EVENTRELAY CONSOLE</span>
            <h2 id="modal-title">{title}</h2>
            {subtitle && <p>{subtitle}</p>}
          </div>
          <button
            className="icon-button"
            onClick={onClose}
            aria-label="Close dialog"
            disabled={closeDisabled}
          >
            <Icon name="close" />
          </button>
        </div>
        {children}
      </div>
    </div>
  );
}

export function FormError({ message }: { message: string }) {
  return message ? (
    <div className="form-error" role="alert">
      <Icon name="warning" size={16} />
      {message}
    </div>
  ) : null;
}
export function FormFooter({
  busy,
  label,
  onClose,
}: {
  busy: boolean;
  label: string;
  onClose: () => void;
}) {
  return (
    <div className="modal-footer">
      <button
        type="button"
        className="button secondary"
        onClick={onClose}
        disabled={busy}
      >
        Cancel
      </button>
      <button type="submit" className="button primary" disabled={busy}>
        {busy && <span className="spinner" />}
        {busy ? "Working…" : label}
        {!busy && <Icon name="arrow" size={16} />}
      </button>
    </div>
  );
}
export type FormHandler = (event: FormEvent<HTMLFormElement>) => void;

export function ActivityChart({ data }: { data: Activity[] }) {
  const [hover, setHover] = useState<number | null>(null);
  const container = useRef<HTMLDivElement>(null);
  const [layout, setLayout] = useState({ width: 780, paddingLeft: 0 });
  useEffect(() => {
    const node = container.current;
    if (!node) return;
    function measure(contentWidth?: number) {
      if (!node) return;
      const style = window.getComputedStyle(node);
      const paddingLeft = Number.parseFloat(style.paddingLeft) || 0;
      const paddingRight = Number.parseFloat(style.paddingRight) || 0;
      const measured = contentWidth ?? node.clientWidth - paddingLeft - paddingRight;
      // A hidden panel may briefly have no width; its observer will measure
      // again when visible, without collapsing the SVG coordinate system.
      if (measured <= 0) return;
      const width = Math.max(1, Math.floor(measured));
      setLayout((previous) =>
        previous.width === width && previous.paddingLeft === paddingLeft
          ? previous
          : { width, paddingLeft },
      );
    }
    measure();
    if (typeof ResizeObserver !== "undefined") {
      const observer = new ResizeObserver((entries) => {
        const entry = entries[0];
        if (entry) measure(entry.contentRect.width);
      });
      observer.observe(node);
      return () => observer.disconnect();
    }
    // Older browsers still get an initial measurement and resize updates.
    const onResize = () => measure();
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, []);
  const width = layout.width,
    height = 190,
    top = 14,
    bottom = 164,
    left = 2;
  const points = data.length ? data : [];
  const max = Math.max(
    4,
    ...points.map((p) => p.succeeded + p.failed + p.pending),
  );
  const right = Math.max(left, width - Math.max(34, String(Math.round(max)).length * 7 + 8));
  const x = (i: number) =>
    left + (i / Math.max(1, points.length - 1)) * (right - left);
  const y = (v: number) => bottom - (v / max) * (bottom - top);
  const coords = points.map((p, i) => `${x(i)},${y(p.succeeded)}`);
  const failCoords = points.map((p, i) => `${x(i)},${y(p.failed)}`);
  const total = points.reduce(
    (sum, p) => sum + p.succeeded + p.failed + p.pending,
    0,
  );
  const tickCount = Math.min(points.length, width < 420 ? 3 : width < 640 ? 4 : 5);
  const ticks = Array.from({ length: tickCount }, (_, index) =>
    Math.round((index / Math.max(1, tickCount - 1)) * (points.length - 1)),
  );
  const tooltipWidth = Math.min(280, width);
  const tooltipLeft =
    layout.paddingLeft +
    Math.max(0, Math.min(x(hover ?? 0) - tooltipWidth / 2, width - tooltipWidth));
  return (
    <div className="chart-wrap" ref={container}>
      <svg
        viewBox={`0 0 ${width} ${height}`}
        height={height}
        style={{ height }}
        preserveAspectRatio="none"
        role="img"
        aria-label={`Delivery activity over the last 24 hours: ${total} deliveries`}
        onPointerMove={(event) => {
          if (!points.length) return;
          const bounds = event.currentTarget.getBoundingClientRect();
          const pointerX = ((event.clientX - bounds.left) / Math.max(1, bounds.width)) * width;
          if (pointerX < left || pointerX > right) {
            setHover(null);
            return;
          }
          const index = Math.round(
            ((pointerX - left) / Math.max(1, right - left)) * (points.length - 1),
          );
          setHover(Math.max(0, Math.min(points.length - 1, index)));
        }}
        onPointerLeave={() => setHover(null)}
      >
        <defs>
          <linearGradient id="success-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="#b7cda5" stopOpacity="0.16" />
            <stop offset="100%" stopColor="#b7cda5" stopOpacity="0" />
          </linearGradient>
        </defs>
        {[0, 0.25, 0.5, 0.75, 1].map((f) => (
          <g key={f}>
            <line
              x1={left}
              x2={right}
              y1={y(max * f)}
              y2={y(max * f)}
              stroke="#2b302d"
              strokeDasharray={f === 0 ? undefined : "3 6"}
            />
            <text
              x={width - 4}
              y={y(max * f) + 4}
              textAnchor="end"
              className="chart-axis"
            >
              {Math.round(max * f)}
            </text>
          </g>
        ))}
        {coords.length > 0 && (
          <>
            <polygon
              points={`${left},${bottom} ${coords.join(" ")} ${right},${bottom}`}
              fill="url(#success-fill)"
            />
            <polyline
              points={coords.join(" ")}
              stroke="#b7cda5"
              strokeWidth="2.3"
              fill="none"
              strokeLinejoin="round"
            />
            <polyline
              points={failCoords.join(" ")}
              stroke="#df8f7b"
              strokeWidth="1.7"
              fill="none"
              strokeLinejoin="round"
            />
            {points.map((point, i) => (
              <rect
                key={point.bucket}
                x={i === 0 ? left : (x(i - 1) + x(i)) / 2}
                y={0}
                width={Math.max(
                  1,
                  (i === points.length - 1 ? right : (x(i) + x(i + 1)) / 2) -
                    (i === 0 ? left : (x(i - 1) + x(i)) / 2),
                )}
                height={height}
                fill="transparent"
              >
                <title>
                  {new Date(point.bucket).toLocaleTimeString([], {
                    hour: "2-digit",
                    minute: "2-digit",
                  })}
                  : {point.succeeded} delivered, {point.failed} failed,{" "}
                  {point.pending} queued
                </title>
              </rect>
            ))}
            {hover !== null && points[hover] && (
              <>
                <line
                  x1={x(hover)}
                  x2={x(hover)}
                  y1={top}
                  y2={bottom}
                  stroke="#787f76"
                  strokeDasharray="4 4"
                />
                <circle
                  cx={x(hover)}
                  cy={y(points[hover].succeeded)}
                  r="4"
                  fill="#b7cda5"
                  stroke="#1a1e1b"
                  strokeWidth="3"
                />
              </>
            )}
          </>
        )}
        {ticks.map(
          (i) =>
            points[i] && (
              <text
                key={i}
                x={x(i)}
                y={height - 3}
                textAnchor={i === 0 ? "start" : i === points.length - 1 ? "end" : "middle"}
                className="chart-axis"
              >
                {new Date(points[i].bucket).toLocaleTimeString([], {
                  hour: "2-digit",
                  minute: "2-digit",
                  hour12: false,
                })}
              </text>
            ),
        )}
      </svg>
      {total === 0 && (
        <div className="chart-zero">Your first event starts the story.</div>
      )}
      {hover !== null && points[hover] && total > 0 && (
        <div
          className="chart-tooltip"
          style={{
            left: tooltipLeft,
            right: "auto",
            width: tooltipWidth,
            maxWidth: "100%",
            boxSizing: "border-box",
            flexWrap: "wrap",
          }}
        >
          <span>
            {new Date(points[hover].bucket).toLocaleTimeString([], {
              hour: "2-digit",
              minute: "2-digit",
            })}
          </span>
          <b>{points[hover].succeeded}</b> delivered{" "}
          <b>{points[hover].failed}</b> failed
        </div>
      )}
    </div>
  );
}

export function DeliveryTable({
  deliveries,
  onSelect,
  compact = false,
}: {
  deliveries: Delivery[];
  onSelect: (id: string) => void;
  compact?: boolean;
}) {
  return (
    <div className="table-scroll">
      <table className={`delivery-table ${compact ? "compact-table" : ""}`}>
        <thead>
          <tr>
            <th>Event / delivery</th>
            <th>Destination</th>
            <th>Status</th>
            <th className="align-right">Attempts</th>
            <th className="align-right">Created</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {deliveries.map((d) => (
            <tr key={d.id} onClick={() => onSelect(d.id)}>
              <td>
                <button
                  className="table-event"
                  onClick={(event) => {
                    event.stopPropagation();
                    onSelect(d.id);
                  }}
                >
                  <span className="event-symbol">
                    <Icon name="arrow" size={14} />
                  </span>
                  <span>
                    <b>{d.event_type || "event"}</b>
                    <small>{d.id.slice(0, 8)}</small>
                  </span>
                </button>
              </td>
              <td>
                <span className="endpoint-cell" title={d.endpoint_url}>
                  {d.endpoint_name || "Endpoint"}
                </span>
                <small className="table-url">
                  {formatHost(d.endpoint_url)}
                </small>
              </td>
              <td>
                <StatusBadge status={d.status} />
              </td>
              <td className="align-right mono dim">
                {d.attempts.toString().padStart(2, "0")}
              </td>
              <td className="align-right dim nowrap" title={d.created_at}>
                {relativeTime(d.created_at)}
              </td>
              <td className="table-arrow">
                <Icon name="arrow" size={15} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export function formatHost(url?: string) {
  try {
    const value = new URL(url || "");
    return value.host + (value.pathname === "/" ? "" : value.pathname);
  } catch {
    return url || "—";
  }
}
