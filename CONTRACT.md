# EventRelay implementation contract

This file coordinates the first implementation. Public documentation lives in README.md.

## Modules and ownership

- Root: backend/eventrelay/{config,db,models,security,serialization}.py, project packaging, integration.
- API: backend/eventrelay/{api,main,schemas}.py.
- Worker: backend/eventrelay/{worker,broker,delivery}.py.
- UI: frontend/**.
- Operations: compose.yaml, Dockerfiles, scripts/**, docs/**, README.md, .github/**.

## Shared backend interface

- `Settings` (pydantic-settings, prefix EVENTRELAY_) fields: database_url (async SQLAlchemy, default sqlite+aiosqlite:///./eventrelay.db), rabbitmq_url (empty means database transport), admin_token, allow_private_urls (false), demo_mode (false), embedded_worker (false), cors_origins (list[str]), poll_interval (0.5), lease_seconds (60), request_timeout (10), max_attempts (5), retry_base_seconds (2), max_retry_seconds (300), frontend_dist (str), worker_concurrency (8).
- `Database(settings)`: `.engine`, `.sessions` async_sessionmaker, `await .create_schema()`, `await .close()`.
- SQLAlchemy models below use float UTC epoch seconds, UUID string primary keys, no lazy relationships.
- `Project`: id, name, api_key_hash, created_at.
- `Endpoint`: id, project_id, name, url, secret, event_types (JSON list), enabled, rate_limit_per_second, next_slot_at, created_at.
- `Event`: id, project_id, event_type, payload (JSON dict), idempotency_key nullable, payload_hash, created_at. Unique(project_id,idempotency_key).
- `Delivery`: id, project_id, event_id, endpoint_id, status (pending/in_flight/retry/succeeded/dead), attempts, replay_count, due_at, lease_until nullable, claim_token nullable, last_status_code nullable, last_error nullable, created_at, updated_at.
- `Attempt`: id, delivery_id, number, status_code nullable, error nullable, duration_ms, response_body, started_at, completed_at.
- `Outbox`: id, delivery_id unique, available_at, sent_at nullable. One row per delivery. Reset sent_at on retry/replay/recovery; dispatcher publishes due unsent rows and marks sent only after broker confirm.
- `new_id()` in models. `utcnow()` returns time.time().
- security: `hash_api_key(str)->str`, `make_api_key()->str`, `sign_payload(secret, timestamp, body:bytes)->str` returns v1=HMAC-SHA256 of timestamp+'.'+body; async `validate_target(url, allow_private:bool)->None` raises ValueError. Worker must revalidate immediately before each network request and never follow redirects. Security revalidation alone does not pin DNS; document egress isolation requirement for untrusted users.
- serialization: `iso(float|None)->str|None`, `endpoint_dict`, `event_dict`, `delivery_dict`, `attempt_dict`.
- `worker.run_worker(db,settings,stop:asyncio.Event)` main coroutine. Also `worker.process_one(db,settings,delivery_id,client=None)->bool` used by tests. Database transport polls due deliveries; RabbitMQ mode outbox publishes IDs and workers consume with manual acknowledgements. Recover expired leases. Compare-and-swap claims and fenced completion prevent stale workers mutating newer claims. Endpoint next_slot_at enforces spacing across workers. Claim delivery + endpoint reservation atomically, don't count attempts when merely throttled.

## API contract

All operational `/api/v1` routes require X-Admin-Token, except publishing events which also accepts project's X-API-Key. `GET /api/v1/session` validates admin auth. UI stores admin token in sessionStorage. No baked-in privileged token in frontend. Error JSON uses FastAPI detail.

- GET /health/live -> {status:ok}; GET /health/ready verifies database (and broker if configured) -> {status:ok,transport:database|rabbitmq} (503 on failure).
- GET /api/v1/session -> {name:EventRelay,demo_mode:bool,transport:str}.
- GET /api/v1/projects -> array project {id,name,created_at,endpoint_count,event_count}.
- POST /api/v1/projects {name} -> project + api_key (returned only once).
- GET /api/v1/endpoints?project_id= -> array endpoint {id,project_id,name,url,event_types,enabled,rate_limit_per_second,created_at}. Secret omitted.
- POST /api/v1/endpoints {project_id,name,url,event_types:["*"],rate_limit_per_second:5} -> endpoint + secret once.
- PATCH /api/v1/endpoints/{id} {enabled?:bool,name?:str,rate_limit_per_second?:int} -> endpoint.
- GET /api/v1/events?project_id=&limit=50 -> array event {id,project_id,event_type,payload,created_at,delivery_count}.
- POST /api/v1/events {project_id,event_type,payload, idempotency_key?:str} -> {event:event_dict,deliveries:int,duplicate:bool}; 202 new, 200 idempotent repeat, 409 same key different body. Transaction creates event, snapshot deliveries for matching enabled endpoints and outbox atomically.
- GET /api/v1/deliveries?project_id=&status=&limit=50 -> array delivery {id,event_id,endpoint_id,project_id,event_type,endpoint_name,endpoint_url,status,attempts,replay_count,last_status_code,last_error,created_at,updated_at,due_at}.
- GET /api/v1/deliveries/{id} -> {delivery:delivery_dict,event:event_dict,attempts:[attempt_dict]}.
- POST /api/v1/deliveries/{id}/replay -> delivery; only dead/succeeded; set pending, replay_count++, attempts retained; retry budget resets via attempts modulo? Worker counts attempts in current replay cycle from latest replay. Add `cycle_attempts` Delivery int default0 (reset replay, increment actual attempts). Create attempt numbers lifetime monotonic. 409 for active deliveries.
- GET /api/v1/overview?project_id= -> {totals:{events,deliveries,succeeded,pending,retry,in_flight,dead},success_rate:number(0-100),avg_latency_ms:number,activity:[{bucket:ISO,succeeded:int,failed:int,pending:int}] (24 hourly buckets),recent_deliveries:[...],transport:str}.
- GET /metrics -> authenticated Prometheus text (X-Admin-Token).

## Demo (only demo_mode=true; admin authenticated)

- POST /api/v1/demo/seed -> {project_id,endpoint_id,message}; creates a named demo project and endpoint pointing at http://127.0.0.1:8000/demo/receiver (docker override via settings.demo_receiver_url). Do not fake delivery history: seed a few real events, worker delivers them.
- POST /api/v1/demo/burst {project_id,count:1..100} -> {created:int} publishes generated sample events.
- POST /api/v1/demo/receiver {mode:healthy|failing|slow} -> {mode}. Mode stored DB? Use `DemoState` model id='receiver', mode str defaulthealthy so API and worker processes observe same setting.
- GET /api/v1/demo/receiver -> {mode}.
- POST /demo/receiver -> healthy200/failing503/slow wait request_timeout+2. No admin auth, demo only; verify signature against demo endpoint secret before returning. Strict size limit.
- Add Settings.demo_receiver_url default http://127.0.0.1:8000/demo/receiver.

## UI

React + TypeScript + Vite. Same-origin API; Vite proxy to localhost8000. English interface. Dark graphite with warm ivory and amber accent, editorial operational console. Sidebar (Overview, Deliveries, Endpoints, API & Settings), project switcher, charts of REAL API activity, stats, status badges, delivery detail drawer, create endpoint/event modals, demo controls with receiver mode and event burst, error/loading/empty states, responsive. Token gate with clear local setup instructions. No fake production numbers.

## Deployment

`uvicorn eventrelay.main:app` serves built UI if frontend dist exists. `python -m eventrelay.worker` standalone worker. Docker Compose PostgreSQL + RabbitMQ + API + worker; API demo receiver URL http://api:8000/demo/receiver, allow_private_urls only explicit demo setting. API bootstrap schema via lifespan for local; migrations needed before production updates documented. Local quickstart SQLite+embedded worker for zero-infra demo. CLI launch scripts must run hidden background only if needed. No committed credentials; local compose requires EVENTRELAY_ADMIN_TOKEN or .env; .env.example placeholders. Backend package Python>=3.11. CI lint/test/frontend build, integration tests against Postgres+RabbitMQ.
