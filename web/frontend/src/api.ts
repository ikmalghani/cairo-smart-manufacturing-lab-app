import type {
  Benchmark,
  BrokerTest,
  Detection,
  PiTest,
  Sample,
  Settings,
  Sku,
  Status,
  TelemetryPoint,
  TrainStatus,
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
export const setRunMode = (run_mode: "demo" | "live") =>
  request<{ run_mode: string }>("/api/run-mode", { method: "POST", body: JSON.stringify({ run_mode }) });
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
  request<{ current: TelemetryPoint | null; history: TelemetryPoint[]; simulated: boolean }>("/api/telemetry");
export const getDetections = () => request<{ detections: Detection[]; simulated: boolean }>("/api/detections");
export const listSkus = (q?: string) => request<{ skus: Sku[] }>(`/api/skus${q ? `?q=${encodeURIComponent(q)}` : ""}`);
export const createSku = (body: { sku: string; name: string; barcode: string; uom: string }) =>
  request<Sku>("/api/skus", { method: "POST", body: JSON.stringify(body) });
export const updateSku = (id: number, body: { sku: string; name: string; barcode: string; uom: string }) =>
  request<Sku>(`/api/skus/${id}`, { method: "PUT", body: JSON.stringify(body) });
export const deleteSku = (id: number) => request<{ ok: boolean }>(`/api/skus/${id}`, { method: "DELETE" });
export const exportSkus = () => request<{ skus: Sku[] }>("/api/skus/export");
export const importSkus = (file: File) => {
  const body = new FormData();
  body.append("file", file);
  return request<{ ok: boolean; upserted: number }>("/api/skus/import", { method: "POST", body });
};
export const syncSkus = () =>
  request<{ ok: boolean; simulated: boolean; payload: unknown; detail?: string }>("/api/skus/sync", { method: "POST" });
export const listSamples = (skuId: number) => request<{ samples: Sample[] }>(`/api/samples?sku_id=${skuId}`);
export const captureFrame = (sku_id: number) =>
  request<Sample>("/api/capture", { method: "POST", body: JSON.stringify({ sku_id }) });
export const saveBBox = (id: number, bbox: number[]) =>
  request<Sample>(`/api/samples/${id}`, { method: "PUT", body: JSON.stringify({ bbox }) });
export const deleteSample = (id: number) => request<{ ok: boolean }>(`/api/samples/${id}`, { method: "DELETE" });
export const startTrain = () =>
  request<{ ok: boolean; job_id: number; simulated: boolean; classes: string[]; images: number }>("/api/train", {
    method: "POST",
  });
export const trainStatus = () => request<TrainStatus>("/api/train/status");
export const simulateNoread = (sku_id?: number) =>
  request<{
    ok: boolean;
    simulated: boolean;
    ack: { id: string; result: number; barcode: string | null; message: string; timestamp: string };
    latency_ms: number;
    device: string;
    topic: string;
    detection: Detection;
  }>(`/api/simulate-noread${sku_id ? `?sku_id=${sku_id}` : ""}`, { method: "POST" });
export const saveInference = (body: Record<string, unknown>) =>
  request<Settings>("/api/inference", { method: "PUT", body: JSON.stringify(body) });
export const benchmark = (body: Record<string, unknown>) =>
  request<Benchmark>("/api/inference/benchmark", { method: "POST", body: JSON.stringify(body) });
export const testPi = (body: Record<string, unknown>) =>
  request<PiTest>("/api/connect/test-pi", { method: "POST", body: JSON.stringify(body) });
export const testBroker = (body: Record<string, unknown>) =>
  request<BrokerTest>("/api/connect/test-broker", { method: "POST", body: JSON.stringify(body) });
export const pushConfig = (body: Record<string, unknown>) =>
  request<{ ok: boolean; simulated: boolean; detail: string }>("/api/connect/push", {
    method: "POST",
    body: JSON.stringify(body),
  });
