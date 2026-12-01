import { useState } from "react";
import type { FormEvent } from "react";
import { post } from "./api";
import { CopyButton, FormError, FormFooter, Icon, Modal } from "./components";
import type {
  Endpoint,
  EndpointCreateResponse,
  EventPublishResponse,
  Project,
  ProjectCreateResponse,
} from "./types";

export function ProjectForm({
  onClose,
  onCreated,
}: {
  onClose: () => void;
  onCreated: (project: Project, key: string) => void;
}) {
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const project = await post<ProjectCreateResponse>(
        "/api/v1/projects",
        { name: name.trim() },
      );
      onCreated(project, project.api_key);
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not create project");
      setBusy(false);
    }
  }
  return (
    <Modal
      title="Give your events a home."
      subtitle="A project keeps your endpoints, API key and event history together."
      onClose={onClose}
    >
      <form onSubmit={(e) => void submit(e)}>
        <label className="field-label" htmlFor="project-name">
          Project name
        </label>
        <input
          id="project-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="e.g. Acme platform"
          maxLength={100}
          required
          autoComplete="off"
        />
        <p className="field-hint">
          You can create separate projects for each application.
        </p>
        <FormError message={error} />
        <FormFooter busy={busy} label="Create project" onClose={onClose} />
      </form>
    </Modal>
  );
}

export function EndpointForm({
  projectId,
  onClose,
  onCreated,
}: {
  projectId: string;
  onClose: () => void;
  onCreated: (endpoint: Endpoint, secret: string) => void;
}) {
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [eventTypes, setEventTypes] = useState("*");
  const [rateLimit, setRateLimit] = useState(5);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      const endpoint = await post<EndpointCreateResponse>(
        "/api/v1/endpoints",
        {
          project_id: projectId,
          name: name.trim(),
          url: url.trim(),
          event_types: eventTypes
            .split(",")
            .map((eventType) => eventType.trim())
            .filter(Boolean),
          rate_limit_per_second: rateLimit,
        },
      );
      onCreated(endpoint, endpoint.secret);
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not create endpoint");
      setBusy(false);
    }
  }
  return (
    <Modal
      title="Connect a destination."
      subtitle="EventRelay will send a signed HTTP POST to this URL."
      onClose={onClose}
    >
      <form onSubmit={(e) => void submit(e)}>
        <label className="field-label" htmlFor="endpoint-name">
          Endpoint name
        </label>
        <input
          id="endpoint-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="e.g. Order service"
          maxLength={100}
          required
        />
        <label className="field-label" htmlFor="endpoint-url">
          Destination URL
        </label>
        <input
          id="endpoint-url"
          type="url"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          placeholder="https://api.example.com/webhooks"
          maxLength={2048}
          required
        />
        <p className="field-hint">
          Public HTTP(S) addresses only, unless private targets are explicitly
          enabled on the server.
        </p>
        <div className="form-two-col">
          <div>
            <label className="field-label" htmlFor="endpoint-events">
              Event types
            </label>
            <input
              id="endpoint-events"
              value={eventTypes}
              onChange={(e) => setEventTypes(e.target.value)}
              required
              placeholder="order.created, order.updated"
            />
            <p className="field-hint">Comma-separated. Use * for all events.</p>
          </div>
          <div>
            <label className="field-label" htmlFor="endpoint-rate">
              Delivery rate / second
            </label>
            <input
              id="endpoint-rate"
              type="number"
              min="1"
              max="1000"
              value={rateLimit}
              onChange={(e) => setRateLimit(Number(e.target.value))}
              required
            />
            <p className="field-hint">Applied independently per endpoint.</p>
          </div>
        </div>
        <FormError message={error} />
        <FormFooter busy={busy} label="Create endpoint" onClose={onClose} />
      </form>
    </Modal>
  );
}

export function EventForm({
  projectId,
  endpointCount,
  onClose,
  onCreated,
}: {
  projectId: string;
  endpointCount: number;
  onClose: () => void;
  onCreated: (message: string) => void;
}) {
  const [eventType, setEventType] = useState("order.created");
  const [payload, setPayload] = useState(
    '{\n  "order_id": "ord_1042",\n  "amount": 2490,\n  "currency": "RUB"\n}',
  );
  const [idempotencyKey, setIdempotencyKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  async function submit(event: FormEvent<HTMLFormElement>): Promise<void> {
    event.preventDefault();
    setError("");
    let parsed: unknown;
    try {
      parsed = JSON.parse(payload);
    } catch {
      setError(
        "Payload must be valid JSON. Check your quotes, commas and brackets.",
      );
      return;
    }
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      setError("Payload must be a JSON object.");
      return;
    }
    setBusy(true);
    try {
      const result = await post<EventPublishResponse>("/api/v1/events", {
        project_id: projectId,
        event_type: eventType.trim(),
        payload: parsed,
        ...(idempotencyKey.trim() ? { idempotency_key: idempotencyKey.trim() } : {}),
      });
      onCreated(
        result.duplicate
          ? "Existing event returned — no duplicate delivery created."
          : `Event accepted. ${result.deliveries} ${result.deliveries === 1 ? "delivery" : "deliveries"} queued.`,
      );
    } catch (error) {
      setError(error instanceof Error ? error.message : "Could not publish event");
      setBusy(false);
    }
  }
  return (
    <Modal
      title="Send your next event."
      subtitle="The event is saved before delivery. You can trace every attempt."
      onClose={onClose}
      wide
    >
      <form onSubmit={(e) => void submit(e)}>
        {endpointCount === 0 && (
          <div className="notice">
            <Icon name="warning" size={16} />
            No active endpoints. The event will be saved with no deliveries.
          </div>
        )}
        <div className="form-two-col">
          <div>
            <label className="field-label" htmlFor="event-type">
              Event type
            </label>
            <input
              id="event-type"
              value={eventType}
              onChange={(e) => setEventType(e.target.value)}
              required
              maxLength={100}
            />
          </div>
          <div>
            <label className="field-label" htmlFor="idempotency">
              Idempotency key <span>optional</span>
            </label>
            <input
              id="idempotency"
              value={idempotencyKey}
              onChange={(e) => setIdempotencyKey(e.target.value)}
              placeholder="e.g. order-1042-created"
              maxLength={128}
            />
          </div>
        </div>
        <label className="field-label" htmlFor="event-payload">
          JSON payload
        </label>
        <textarea
          id="event-payload"
          value={payload}
          onChange={(e) => setPayload(e.target.value)}
          rows={10}
          spellCheck={false}
          required
          className="mono code-input"
        />
        <p className="field-hint">
          Reusing a key with the same event returns the original. A different
          payload returns a conflict.
        </p>
        <FormError message={error} />
        <FormFooter busy={busy} label="Publish event" onClose={onClose} />
      </form>
    </Modal>
  );
}

export function CredentialsModal({
  title,
  secret,
  kind,
  onClose,
}: {
  title: string;
  secret: string;
  kind: "project" | "endpoint";
  onClose: () => void;
}) {
  return (
    <Modal
      title={title}
      subtitle={
        kind === "project"
          ? "Your project is ready. Save its API key before continuing."
          : "Your destination is connected. Save its signing secret before continuing."
      }
      onClose={onClose}
    >
      <div className="credential-notice">
        <span className="credential-icon">
          <Icon name="key" size={22} />
        </span>
        <p>
          This {kind === "project" ? "API key" : "signing secret"} is only shown
          once.
          <br />
          <span>Store it somewhere safe.</span>
        </p>
      </div>
      <div className="secret-value mono">{secret}</div>
      <div className="secret-copy">
        <CopyButton
          value={secret}
          label={kind === "project" ? "Copy API key" : "Copy signing secret"}
        />
      </div>
      <p className="field-hint">
        {kind === "project"
          ? "Use the X-API-Key header to publish events from your application."
          : "Verify the X-EventRelay-Signature header against the exact raw request body."}
      </p>
      <div className="modal-footer">
        <button className="button primary" onClick={onClose}>
          I’ve saved it
          <Icon name="check" size={16} />
        </button>
      </div>
    </Modal>
  );
}
