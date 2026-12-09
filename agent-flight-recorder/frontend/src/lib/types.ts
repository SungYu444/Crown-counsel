export type RunStatus = "running" | "completed" | "failed" | "interrupted" | "unknown";

export interface EventSummary {
  event_id: string;
  ingest_seq?: number;
  schema_version: string;
  agent_id: string;
  session_id: string;
  run_id: string;
  trace_id: string;
  span_id: string;
  parent_span_id: string | null;
  event_type: string;
  kind: string;
  is_known_type: boolean;
  status: string;
  occurred_at: string;
  ingested_at: string;
  sequence_number: number;
  producer_id: string;
  name: string | null;
  duration_ms: number | null;
  error_type: string | null;
  error_message: string | null;
  tool_name: string | null;
  model_name: string | null;
  provider: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  usage_source: string | null;
  reported_cost: string | null;
  computed_cost: string | null;
  computed_cost_currency: string | null;
  approval_id: string | null;
  checkpoint_id: string | null;
  attempt: number | null;
  retry_of_span_id: string | null;
  metadata: Record<string, unknown> | null;
  position?: number;
}

export interface Run {
  run_id: string;
  agent_id: string;
  session_id: string;
  trace_id: string;
  name: string | null;
  status: RunStatus;
  started_at: string | null;
  ended_at: string | null;
  start_missing: boolean;
  first_event_at: string | null;
  last_event_at: string | null;
  duration_ms: number | null;
  event_count: number;
  error_count: number;
  tool_call_count: number;
  model_call_count: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  estimated_cost: string;
  unpriced_model_calls: number;
  terminal_event_type: string | null;
  terminal_event_id: string | null;
  interrupted_evidence_event_id: string | null;
  is_demo: boolean;
}

export interface Detection {
  id: number;
  rule_id: string;
  run_id: string;
  agent_id: string;
  severity: string;
  title: string;
  explanation: string;
  suggestion: string;
  evidence_event_ids: string[];
  details: Record<string, unknown>;
  detected_at: string;
  last_seen_at: string;
  suppressed_by: number | null;
}

export interface Approval {
  approval_id: string;
  run_id: string;
  agent_id: string;
  state: "PENDING" | "APPROVED" | "DENIED" | "EXPIRED" | "CANCELLED";
  requested_action: string | null;
  requested_at: string | null;
  decided_at: string | null;
  decision_metadata: Record<string, unknown> | null;
  request_event_id: string | null;
  decision_event_id: string | null;
  request_missing: boolean;
  wait_ms: number | null;
}

export interface Checkpoint {
  checkpoint_id: string;
  run_id: string;
  agent_id: string;
  event_id: string;
  created_at: string;
  storage_ref: string | null;
  state_version: string | null;
  integrity_hash: string | null;
  size_bytes: number | null;
  restorable: boolean | null;
  restore_note: string;
}

export interface RunDetail extends Run {
  detections: Detection[];
  approvals: Approval[];
  checkpoints: Checkpoint[];
}

export interface SpanNode {
  span_id: string;
  parent_span_id: string | null;
  kind: string;
  name: string | null;
  tool_name: string | null;
  model_name: string | null;
  status: string;
  start_event_id: string | null;
  end_event_id: string | null;
  start_time: string | null;
  end_time: string | null;
  duration_ms: number | null;
  start_missing: boolean;
  missing: boolean;
  attempt: number | null;
  retry_of_span_id: string | null;
  error_type: string | null;
  error_message: string | null;
  input_tokens?: number | null;
  output_tokens?: number | null;
  open_for_ms?: number;
  point_event_ids: string[];
  anomalies: Anomaly[];
  children: SpanNode[];
}

export interface Gap {
  producer_id: string | null;
  after_sequence: number;
  before_sequence: number;
  missing_count: number;
  after_event_id: string;
  before_event_id: string;
}

export interface Anomaly {
  type: string;
  detail?: string;
  span_id?: string;
  referenced_by?: string;
  [k: string]: unknown;
}

export interface Tree {
  ordering: { method: string; multi_producer: boolean; gaps: Gap[]; truncated: boolean };
  events: string[];
  roots: SpanNode[];
  span_count: number;
  retries: Array<Record<string, unknown>>;
  anomalies: Anomaly[];
}

export interface Timeline {
  run_id: string;
  status: RunStatus;
  total: number;
  offset: number;
  items: EventSummary[];
  gaps: Gap[];
  multi_producer: boolean;
  truncated: boolean;
}

export interface Page<T> {
  items: T[];
  next_cursor?: string | null;
}

export interface UsageSource {
  provider_reported: number;
  estimated: number;
  unknown: number;
}

export interface CostRow {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cached_tokens: number;
  estimated_cost: string;
  unpriced_calls: number;
  usage_source: UsageSource;
  [k: string]: unknown;
}
