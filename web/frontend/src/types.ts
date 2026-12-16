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
  wms_base_url: string;
  wms_username: string;
  wms_password_set: boolean;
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
  asm_sku: string;
  asm_description: string;
  model_status: string;
  samples: number;
  wms_entity_id?: number | null;
  wms_created_at?: string | null;
  in_asm_list?: boolean;
};

export type WmsFields = {
  wms_sku: string;
  material_number: string;
  description: string;
  category_id: string;
  uom: string;
  uom_id: number | null;
  barcode: string;
};

export type WmsPlan = {
  fields: WmsFields;
  body: unknown;
  master: { checked: boolean; received_at?: string; count?: number };
  warnings: string[];
  blockers: string[];
  blocked: string | null;
  note: string;
};

export type WmsCreated = {
  ok: boolean;
  entity_id: number;
  sku: Sku;
  warnings: string[];
  note: string;
};

export type WmsTest = { ok: boolean; detail: string };

export type WaveLine = {
  sku_id: number;
  qty: number;
  uom: string;
};

export type WaveDraftOrder = {
  orderNo: string;
  consigneeId: string;
  route: string;
  stop: string;
  lines: WaveLine[];
};

export type WaveDraft = {
  waveNo: string;
  warehouseId: string;
  orders: WaveDraftOrder[];
};

export type WaveItem = {
  orderLineNo: number;
  sku: string;
  skuDescription: string;
  qty: number;
  uom: string;
  volume: number;
};

export type WaveOrderResult = {
  orderNo: string;
  consigneeId: string;
  route: string;
  stop: string;
  gridNo: string | number | null;
  complete: boolean;
  items: WaveItem[];
};

export type WaveRecord = {
  id: number;
  wave_no: string;
  warehouse_id: string;
  sent_at: string;
  status: "sending" | "accepted" | "rejected" | "no_reply" | "failed";
  message: string;
  payload: { waveNo: string; warehouseId: string; orders: { orderNo: string; items: WaveItem[] }[] } | null;
  ack: { waveNo?: string; result?: number; message?: string; gridAssignments?: { orderNo: string; gridNo: string | number }[] } | null;
  request: WaveDraft | null;
  orders: WaveOrderResult[];
  order_count: number;
  complete_count: number;
  events: { id: number; received_at: string; topic: string; payload: unknown }[];
};

export type WaveStatus = {
  listening: boolean;
  client_id: string;
  broker: string;
  warning: string | null;
  warehouse_id: string;
  wave_no?: string;
  order_no?: string;
  consignee_id?: string;
  route?: string;
  stop?: string;
};

export type Sample = {
  id: number;
  sku_id: number;
  bbox: number[] | null;
  image_url: string;
  created_at: string;
  source_id?: number | null;
  origin?: string;
};

export type TelemetryPoint = {
  ts: string;
  temp_c: number;
  humidity: number;
};

export type TrainStatus = {
  status: string;
  progress: number;
  log: string;
  mode?: "finetune" | "scratch" | null;
  base?: string | null;
  model_name?: string | null;
  backup?: string | null;
  epoch?: number | null;
  epochs?: number | null;
  elapsed_s?: number | null;
  worker_reachable?: boolean;
  idle_s?: number | null;
  stall_after_s?: number | null;
  error?: string | null;
};

export type TrainPlan = {
  mode: "finetune" | "scratch";
  active: string | null;
  target: string;
  target_editable: boolean;
  target_exists: boolean;
  will_backup: boolean;
  blocked: string | null;
  confirm: string;
};

export type WorkerModel = {
  name: string;
  origin: "trained" | "imported" | "backup";
  trained_at?: string | null;
  backup_of?: string | null;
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

export type WmsMatchRow = {
  id: number;
  sku: string;
  name: string;
  barcode: string;
  current: { asm_sku: string; uom: string; asm_description: string };
  proposed: { asm_sku: string; uom: string; asm_description: string };
  changes: { asm_sku: boolean; uom: boolean; asm_description: boolean };
  changed: boolean;
};

export type WmsMatchPreview = {
  available: boolean;
  detail: string | null;
  source: { log_id: number; received_at: string; message_id: string | null; count: number } | null;
  live_wms?: boolean;
  note?: string | null;
  matched: WmsMatchRow[];
  not_in_app: { asm_sku: string; barcode: string; uom: string }[];
  unmatched_app: { id: number; sku: string; name: string; barcode: string; asm_sku: string }[];
  change_count: number;
  applied?: number;
};
