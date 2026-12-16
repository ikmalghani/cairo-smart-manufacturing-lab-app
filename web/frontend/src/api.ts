import type {
  Benchmark,
  BrokerTest,
  Detection,
  PiTest,
  Sample,
  Settings,
  Sku,
  Status,
  WaveDraft,
  WmsCreated,
  WmsPlan,
  WmsTest,
  WaveRecord,
  WaveStatus,
  TelemetryPoint,
  TrainPlan,
  TrainStatus,
  WorkerModel,
  WmsMatchPreview,
} from "./types";

export class ApiError extends Error {}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const headers = new Headers(init?.headers);
  if (init?.body && typeof init.body === "string" && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  const response = await fetch(path, { ...init, headers });
  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { detail: text };
    }
  }
  if (!response.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data && typeof (data as { detail: unknown }).detail === "string"
        ? (data as { detail: string }).detail
        : response.statusText;
    throw new ApiError(detail);
  }
  return data as T;
}

export const getStatus = () => request<Status>("/api/status");
export const getSettings = () => request<Settings>("/api/settings");
export const saveSettings = (body: Record<string, unknown>) =>
  request<Settings>("/api/settings", { method: "PUT", body: JSON.stringify(body) });
export const setMode = (mode: "ui" | "responder") =>
  request<{ mode: string; stacklight: Status["stacklight"] }>("/api/mode", {
    method: "POST",
    body: JSON.stringify({ mode }),
  });
export const setLamps = (body: Partial<Status["stacklight"]>) =>
  request<Status["stacklight"]>("/api/stacklight", { method: "POST", body: JSON.stringify(body) });
export const blinkLamps = () => request<{ ok: boolean }>("/api/stacklight/blink", { method: "POST" });
export const lampsOff = () => request<Status["stacklight"]>("/api/stacklight/off", { method: "POST" });
export const getTelemetry = () =>
  request<{ current: TelemetryPoint | null; history: TelemetryPoint[]; error: string | null }>("/api/telemetry");
export const getDetections = () => request<{ detections: Detection[]; error?: string | null }>("/api/detections");
export const listSkus = (q?: string) => request<{ skus: Sku[]; master_logged?: boolean }>(`/api/skus${q ? `?q=${encodeURIComponent(q)}` : ""}`);
export const createSku = (body: { sku: string; name: string; barcode: string; uom: string; asm_sku?: string; asm_description?: string }) =>
  request<Sku>("/api/skus", { method: "POST", body: JSON.stringify(body) });
export const updateSku = (id: number, body: { sku: string; name: string; barcode: string; uom: string; asm_sku: string; asm_description: string }) =>
  request<Sku>(`/api/skus/${id}`, { method: "PUT", body: JSON.stringify(body) });
export const deleteSkuInWms = (id: number, entityId: number) =>
  request<{ ok: boolean; was_already_deleted: boolean }>(`/api/skus/${id}/delete-wms`, { method: "POST", body: JSON.stringify({ entity_id: entityId }) });
export const deleteSku = (id: number) => request<{ ok: boolean }>(`/api/skus/${id}`, { method: "DELETE" });
export const exportSkus = () => request<{ skus: Sku[] }>("/api/skus/export");
export const importSkus = (file: File) => {
  const body = new FormData();
  body.append("file", file);
  return request<{ ok: boolean; upserted: number }>("/api/skus/import", { method: "POST", body });
};
export const previewWmsMatch = () => request<WmsMatchPreview>("/api/skus/wms-match");
export const applyWmsMatch = () => request<WmsMatchPreview>("/api/skus/wms-match/apply", { method: "POST" });
export const waveDefaults = () => request<WaveStatus>("/api/waves/defaults");
export const waveStatus = () => request<WaveStatus>("/api/waves/status");
export const listWaves = () => request<{ waves: WaveRecord[] }>("/api/waves");
export const getWave = (id: number) => request<WaveRecord>(`/api/waves/${id}`);
export const previewWave = (body: WaveDraft) =>
  request<{ payload: unknown }>("/api/waves/preview", { method: "POST", body: JSON.stringify(body) });
export const sendWave = (body: WaveDraft) =>
  request<WaveRecord>("/api/waves", { method: "POST", body: JSON.stringify(body) });
export const copyWave = (id: number) => request<WaveDraft>(`/api/waves/${id}/copy`, { method: "POST" });
export const listSamples = (skuId: number) => request<{ samples: Sample[] }>(`/api/samples?sku_id=${skuId}`);
export const captureFrame = (sku_id: number) =>
  request<Sample>("/api/capture", { method: "POST", body: JSON.stringify({ sku_id }) });
export const saveBBox = (id: number, bbox: number[]) =>
  request<Sample>(`/api/samples/${id}`, { method: "PUT", body: JSON.stringify({ bbox }) });
export const clearBBox = (id: number) => request<Sample>(`/api/samples/${id}/bbox`, { method: "DELETE" });
export const cancelTrain = () => request<TrainStatus>("/api/train/cancel", { method: "POST" });
export const deleteSample = (id: number) => request<{ ok: boolean }>(`/api/samples/${id}`, { method: "DELETE" });
export const trainPlan = (mode: "finetune" | "scratch", model_name = "") =>
  request<TrainPlan>(`/api/train/plan?mode=${mode}&model_name=${encodeURIComponent(model_name)}`);
export const startTrain = (mode: "finetune" | "scratch", model_name = "") =>
  request<{ ok: boolean; job_id: number; classes: string[]; images: number; model_name: string }>(
    `/api/train?mode=${mode}&model_name=${encodeURIComponent(model_name)}`,
    { method: "POST" },
  );
export const listModels = () => request<{ active: string | null; models: WorkerModel[] }>("/api/models");
export const activateModel = (name: string) =>
  request<WorkerModel>("/api/models/active", { method: "POST", body: JSON.stringify({ name }) });
export const importModel = (file: File, name: string) => {
  const body = new FormData();
  body.append("file", file);
  body.append("name", name);
  return request<WorkerModel>("/api/models/import", { method: "POST", body });
};
export const trainStatus = () => request<TrainStatus>("/api/train/status");
export const saveInference = (body: Record<string, unknown>) =>
  request<Settings>("/api/inference", { method: "PUT", body: JSON.stringify(body) });
export const benchmark = (body: Record<string, unknown>) =>
  request<Benchmark>("/api/inference/benchmark", { method: "POST", body: JSON.stringify(body) });
export const testPi = (body: Record<string, unknown>) =>
  request<PiTest>("/api/connect/test-pi", { method: "POST", body: JSON.stringify(body) });
export const testBroker = (body: Record<string, unknown>) =>
  request<BrokerTest>("/api/connect/test-broker", { method: "POST", body: JSON.stringify(body) });
export const pushConfig = (body: Record<string, unknown>) =>
  request<{ ok: boolean; detail: string }>("/api/connect/push", {
    method: "POST",
    body: JSON.stringify(body),
  });

export type WmsCreateInput = { wms_sku?: string; description?: string; category_id?: string; barcode?: string };
export const testWms = (body: { wms_base_url: string; wms_username: string; wms_password: string }) =>
  request<WmsTest>("/api/wms/test", { method: "POST", body: JSON.stringify(body) });
export const previewCreateInWms = (id: number, body: WmsCreateInput) =>
  request<WmsPlan>("/api/skus/" + id + "/create-in-wms/preview", { method: "POST", body: JSON.stringify(body) });
export const createInWms = (id: number, body: WmsCreateInput) =>
  request<WmsCreated>("/api/skus/" + id + "/create-in-wms", { method: "POST", body: JSON.stringify(body) });

export type SyncEntry = { sku: string; uom: string; barcode: string; qtyPerUom: number; name?: string; code_source?: string; code_note?: string };
export type SyncRecord = {
  id: number;
  sent_at: string;
  sync_id: number | null;
  barcode_count: number;
  added: number;
  removed: number;
  changed: number;
  result: string;
  message: string;
};
export type SyncPlan = {
  payload: { id: number; syncType: string; barcodes: SyncEntry[] };
  id_source: string;
  source: string;
  latest: { received_at: string; id: number | null; count: number } | null;
  counts: { wms: number; latest: number | null; added: number; removed: number; changed: number; unchanged: number };
  added: SyncEntry[];
  removed: SyncEntry[];
  changed: { barcode: string; before: SyncEntry; after: SyncEntry }[];
  code_changes: { barcode: string; before: SyncEntry; after: SyncEntry }[];
  code_rule: { rule: string | null; text: string; known: number };
  needs_removal_confirm: boolean;
  needs_code_change_confirm: boolean;
  blocked: string | null;
  warning: string;
  history: SyncRecord[];
};
export type SyncResult = { ok: boolean; result: string; message: string; counts: SyncPlan["counts"]; history: SyncRecord[] };
export const previewSyncNow = () => request<SyncPlan>("/api/wms/sync-now/preview", { method: "POST", body: "{}" });
export const sendSyncNow = (confirmRemovals: boolean, confirmCodeChanges = false) =>
  request<SyncResult>("/api/wms/sync-now", {
    method: "POST",
    body: JSON.stringify({ confirm_removals: confirmRemovals, confirm_code_changes: confirmCodeChanges }),
  });

export type WmsStatusRow = {
  id: number;
  barcode: string;
  state: "in_wms" | "missing" | "no_barcode" | "not_checked";
  in_wms: boolean;
  wms_entity_id: number | null;
  in_asm_list: boolean;
  asm_code: string;
  wms_name?: string;
  wms_code?: string;
  master_code?: string;
  shared_with?: string[];
  notes?: string[];
  fixes?: ("pull" | "push" | "create")[];
  material_match?: { material_id: number | null; material_number: string; count: number; barcodes: string[] } | null;
  update_in_wms?: boolean;
  group?: "in_sync" | "differences" | "only_in_app" | "no_barcode";
};
export type OutsideItem = { barcode: string; name?: string; code: string; wms_entity_id?: number | null; in_asm_list?: boolean };
export type WmsStatus = {
  checked: boolean;
  checked_at?: string | null;
  reason: string | null;
  master_logged: boolean;
  rows: WmsStatusRow[];
  summary?: { in_sync: number; differences: number; only_in_app: number; only_in_wms_or_asm: number };
  only_in_wms?: OutsideItem[];
  only_in_asm?: OutsideItem[];
};
export const getWmsStatus = (refresh = false) => request<WmsStatus>("/api/skus/wms-status" + (refresh ? "?refresh=true" : ""));

export type AsmCodeSuggestion = { barcode: string; asm_sku: string; source: "master" | "wms" | "not_in_wms" | "unknown" | "no_barcode"; hint: string; rule_confirmed: boolean };
export const getAsmCode = (barcode: string) => request<AsmCodeSuggestion>("/api/skus/asm-code?barcode=" + encodeURIComponent(barcode));

export type UpdateInWmsPlan = {
  sku: string;
  barcode: string;
  material: { entity_id: number; material_number: string } | null;
  changes: { field: string; current: string; new: string }[];
  shared_with?: string[];
  blocked: string | null;
  blockers: string[];
};
export const previewUpdateInWms = (id: number) => request<UpdateInWmsPlan>(`/api/skus/${id}/update-in-wms`);
export const updateInWms = (id: number) =>
  request<{ ok: boolean; entity_id: number; note: string }>(`/api/skus/${id}/update-in-wms`, { method: "POST", body: "{}" });

export type UploadResult = {
  added: number;
  boxed: number;
  unboxed: number;
  skipped: number;
  skipped_reasons: Record<string, number>;
  several_boxes: number;
};
export const uploadDataset = (skuId: number, files: File[]) => {
  const body = new FormData();
  for (const file of files) body.append("files", file);
  return request<UploadResult>(`/api/skus/${skuId}/dataset/upload`, { method: "POST", body });
};
export type GrowJob = { job_id: string; sku_id: number; state: "running" | "done" | "failed"; done: number; total: number; made: number; sources: number; error: string | null };
export const currentGrowJob = (skuId: number) => request<{ job: GrowJob | null }>(`/api/skus/${skuId}/dataset/grow`);
export const growJobStatus = (jobId: string) => request<GrowJob>(`/api/dataset/grow/${jobId}`);
export type GrowResult = { made: number; sources: number; originals: number; originals_boxed: number; copies: number };
export const growDataset = (skuId: number, copies: number) =>
  request<GrowJob>(`/api/skus/${skuId}/dataset/grow`, { method: "POST", body: JSON.stringify({ copies }) });
export const removeCopies = (skuId: number) => request<{ removed: number }>(`/api/skus/${skuId}/dataset/copies`, { method: "DELETE" });
