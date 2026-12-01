export type Page = "overview" | "deliveries" | "endpoints" | "settings";
export type Status = "pending" | "in_flight" | "retry" | "succeeded" | "dead";
export type ReceiverMode = "healthy" | "failing" | "slow";

export interface ReceiverState {
  mode: ReceiverMode;
}

export interface DemoSeedResponse {
  project_id: string;
  endpoint_id: string;
  message: string;
}

export interface DemoBurstResponse {
  created: number;
}

export interface Session {
  name: string;
  demo_mode: boolean;
  transport: string;
}

export interface Project {
  id: string;
  name: string;
  created_at: string;
  endpoint_count: number;
  event_count: number;
}

export interface ProjectCreateResponse extends Project {
  api_key: string;
}

export interface Endpoint {
  id: string;
  project_id: string;
  name: string;
  url: string;
  event_types: string[];
  enabled: boolean;
  rate_limit_per_second: number;
  created_at: string;
}

export interface EndpointCreateResponse extends Endpoint {
  secret: string;
}

export interface RelayEvent {
  id: string;
  project_id: string;
  event_type: string;
  payload: Record<string, unknown>;
  created_at: string;
  delivery_count?: number;
}

export interface EventPublishResponse {
  event: RelayEvent;
  deliveries: number;
  duplicate: boolean;
}

export interface Delivery {
  id: string;
  event_id: string;
  endpoint_id: string;
  project_id: string;
  event_type: string;
  endpoint_name: string;
  endpoint_url: string;
  status: Status;
  attempts: number;
  replay_count: number;
  last_status_code: number | null;
  last_error: string | null;
  created_at: string;
  updated_at: string;
  due_at: string;
}

export interface Attempt {
  id: string;
  number: number;
  status_code: number | null;
  error: string | null;
  duration_ms: number;
  response_body: string;
  started_at: string;
  completed_at: string;
}

export interface DeliveryDetail {
  delivery: Delivery;
  event: RelayEvent;
  attempts: Attempt[];
}

export interface Activity {
  bucket: string;
  succeeded: number;
  failed: number;
  pending: number;
}

export interface Overview {
  totals: {
    events: number;
    deliveries: number;
    succeeded: number;
    pending: number;
    retry: number;
    in_flight: number;
    dead: number;
  };
  success_rate: number;
  avg_latency_ms: number;
  activity: Activity[];
  recent_deliveries: Delivery[];
  transport: string;
}
