export type StationMode = "ui" | "responder";

export type Stacklight = {
  red: boolean;
  amber: boolean;
  green: boolean;
  buzzer: boolean;
  blinking?: boolean;
  available?: boolean;
  backend?: string | null;
  error?: string | null;
  chip?: string | null;
};

export type Detection = {
  label: string;
  conf: number;
  bbox: number[];
};

export type Status = {
  station_mode: StationMode;
  stacklight: Stacklight;
  telemetry: { temp_c: number; humidity: number; ts: string } | null;
  pi_host: string;
  pi_port: number;
  pi_url: string;
  pi_online: boolean;
  pi_error: string | null;
  pi_error_kind: "timeout" | "refused" | "auth" | "unreachable" | null;
  pi_last_seen: string | null;
  config_sync: {
    state: "up_to_date" | "not_pushed" | "unknown";
    pushed_at: string | null;
    differs: string[];
    detail: string;
  };
  camera_error: string | null;
  dht_error: string | null;
  mqtt_connected: boolean;
  mqtt_error: string | null;
  inference_error: string | null;
  detection: Detection | null;
  server_time: string;
};

export type Settings = {
  station_mode: StationMode;
  pi_host: string;
  pi_port: number;
  pi_token_set: boolean;
  mqtt_host: string;
  mqtt_port: number;
  mqtt_username: string;
  mqtt_password_set: boolean;
  identify_delay: number;
  topic_identify: string;
  topic_ack: string;
  topic_master: string;
  topic_control: string;
  topic_status: string;
  trainserver_url: string;
  inference_url: string;
  inference_model_name: string;
  inference_conf: number;
  inference_timeout_ms: number;
};

export type Sku = {
  id: number;
  sku: string;
  name: string;
  barcode: string;
  uom: string;
  model_status: string;
  samples: number;
};

export type Sample = {
  id: number;
  sku_id: number;
  bbox: number[] | null;
  image_url: string;
  created_at: string;
};

export type TelemetryPoint = {
  ts: string;
  temp_c: number;
  humidity: number;
};

export type Trial = {
  index: number;
  ts: string;
  latency_ms: number;
  error: string | null;
  reason: string;
  label: string | null;
  sku_match: boolean;
  barcode: string | null;
  device: string | null;
  model_name: string | null;
  model_loaded: boolean | null;
  frame_bytes: number;
  detections: { label: string | null; conf: number | null; bbox: number[] | null }[];
  response?: { message?: string; barcode?: string | null; result?: number };
};

export type TrainStatus = {
  status: string;
  progress: number;
  log: string;
};

export type WorkerModel = {
  name: string;
  origin: "trained" | "imported";
  size: number;
  modified: string;
  classes: string[] | null;
  active: boolean;
};

export type Benchmark = {
  ok: boolean;
  path: string;
  status: string;
  device: string | null;
  gpu_name: string | null;
  model_loaded: boolean;
  model_path: string;
  latency_ms: number;
  detections: Detection[];
  model_name?: string | null;
  error?: string | null;
};

export type PiTest = {
  ok: boolean;
  host: string;
  port: number;
  detail: string;
  capabilities?: Record<string, unknown>;
  error?: string;
};

export type BrokerTest = {
  ok: boolean;
  host: string;
  port: number;
  detail: string;
  probe?: string;
};
