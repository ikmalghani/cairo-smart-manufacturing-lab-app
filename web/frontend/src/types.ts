export type RunMode = "demo" | "live";
export type StationMode = "ui" | "responder";

export type Stacklight = {
  red: boolean;
  amber: boolean;
  green: boolean;
  buzzer: boolean;
  blinking?: boolean;
};

export type Detection = {
  label: string;
  conf: number;
  bbox: number[];
  simulated?: boolean;
};

export type Status = {
  run_mode: RunMode;
  station_mode: StationMode;
  simulated: boolean;
  stacklight: Stacklight;
  telemetry: { temp_c: number; humidity: number; ts: string; simulated: boolean } | null;
  pi_host: string;
  pi_port: number;
  inference_mode: "local" | "remote";
  pi_error: string | null;
  detection: Detection | null;
  server_time: string;
};

export type Settings = {
  run_mode: RunMode;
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
  inference_mode: "local" | "remote";
  inference_url: string;
  inference_model: string;
  inference_model_name: string;
  inference_conf: number;
  inference_timeout_ms: number;
  inference_fallback: boolean;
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
  simulated?: number | boolean;
};

export type TrainStatus = {
  status: string;
  progress: number;
  log: string;
  simulated?: boolean;
};

export type Benchmark = {
  ok: boolean;
  simulated: boolean;
  path: string;
  status: string;
  device: string | null;
  gpu_name: string | null;
  model_loaded: boolean;
  model_path: string;
  latency_ms: number;
  detections: Detection[];
  fallback: boolean;
  fell_back: boolean;
};

export type PiTest = {
  ok: boolean;
  simulated: boolean;
  host: string;
  port: number;
  detail: string;
  capabilities?: Record<string, unknown>;
  error?: string;
};

export type BrokerTest = {
  ok: boolean;
  simulated: boolean;
  host: string;
  port: number;
  detail: string;
  probe?: string;
};
