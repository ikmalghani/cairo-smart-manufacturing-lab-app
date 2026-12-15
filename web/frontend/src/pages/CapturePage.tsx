import { useEffect, useRef, useState, type MouseEvent } from "react";
import { useOutletContext } from "react-router-dom";
import {
  ApiError,
  captureFrame,
  createSku,
  deleteSample,
  listSamples,
  listModels,
  listSkus,
  saveBBox,
  trainStatus,
} from "../api";
import type { OutletContext } from "../components/Shell";
import { TrainDialog } from "../components/TrainDialog";
import { Button, Field, Notice, SelectInput, TextInput } from "../components/ui";
import type { Sample, Sku, TrainStatus, WorkerModel } from "../types";

type Point = { x: number; y: number };

function formatElapsed(seconds: number) {
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function CapturePage() {
  const [skus, setSkus] = useState<Sku[]>([]);
  const [skuId, setSkuId] = useState<number | null>(null);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [active, setActive] = useState<Sample | null>(null);
  const [draft, setDraft] = useState({ sku: "", name: "", barcode: "", uom: "EA" });
  const [first, setFirst] = useState<Point | null>(null);
  const [hover, setHover] = useState<Point | null>(null);
  const [train, setTrain] = useState<TrainStatus | null>(null);
  const [dialog, setDialog] = useState<"finetune" | "scratch" | null>(null);
  const [workerModels, setWorkerModels] = useState<WorkerModel[]>([]);
  const [workerError, setWorkerError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { status } = useOutletContext<OutletContext>();
  const stageRef = useRef<HTMLDivElement>(null);
  const imgRef = useRef<HTMLImageElement>(null);
  const [fit, setFit] = useState({ left: 0, top: 0, width: 0, height: 0 });

  async function loadSkus(prefer?: number) {
    const data = await listSkus();
    setSkus(data.skus);
    const next = prefer ?? skuId ?? data.skus[0]?.id ?? null;
    setSkuId(next);
    return next;
  }

  async function loadSamples(id: number) {
    const data = await listSamples(id);
    setSamples(data.samples);
    setActive((current) => data.samples.find((sample) => sample.id === current?.id) ?? data.samples[0] ?? null);
  }

  function refreshModels() {
    listModels()
      .then((data) => {
        setWorkerModels(data.models);
        setWorkerError(null);
      })
      .catch((err: unknown) => setWorkerError(err instanceof Error ? err.message : "Inference worker not found"));
  }

  useEffect(refreshModels, []);

  useEffect(() => {
    trainStatus()
      .then(setTrain)
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    loadSkus().catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load SKUs"));
    // initial catalog only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    if (skuId == null) return;
    loadSamples(skuId).catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load samples"));
  }, [skuId]);

  useEffect(() => {
    if (train?.status !== "running") return;
    const id = window.setInterval(() => {
      trainStatus()
        .then((next) => {
          setTrain(next);
          if (next.status !== "running") {
            refreshModels();
            if (skuId != null) loadSkus(skuId).catch(() => undefined);
          }
        })
        .catch(() => undefined);
    }, 700);
    return () => window.clearInterval(id);
  }, [train?.status, skuId]);

  async function onCreate() {
    setBusy(true);
    setError(null);
    try {
      const created = await createSku(draft);
      setDraft({ sku: "", name: "", barcode: "", uom: "EA" });
      await loadSkus(created.id);
      setMessage(`Created ${created.sku}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the SKU");
    } finally {
      setBusy(false);
    }
  }

  async function onSnap() {
    if (skuId == null) return;
    setBusy(true);
    setError(null);
    try {
      const sample = await captureFrame(skuId);
      await loadSamples(skuId);
      setActive(sample);
      setFirst(null);
      setMessage("Frame snapped");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Capture failed");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    const stage = stageRef.current;
    const img = imgRef.current;
    if (!stage || !img) return;
    const measure = () => {
      const rect = stage.getBoundingClientRect();
      const nw = img.naturalWidth || 1280;
      const nh = img.naturalHeight || 720;
      const scale = Math.min(rect.width / nw, rect.height / nh);
      const width = nw * scale;
      const height = nh * scale;
      setFit({ left: (rect.width - width) / 2, top: (rect.height - height) / 2, width, height });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(stage);
    img.addEventListener("load", measure);
    return () => {
      observer.disconnect();
      img.removeEventListener("load", measure);
    };
  }, [active?.id]);

  function pointFrom(event: MouseEvent<HTMLDivElement>): Point | null {
    const rect = event.currentTarget.getBoundingClientRect();
    const x = (event.clientX - rect.left) / rect.width;
    const y = (event.clientY - rect.top) / rect.height;
    if (x < 0 || y < 0 || x > 1 || y > 1) return null;
    return { x, y };
  }

  async function onClick(event: MouseEvent<HTMLDivElement>) {
    if (!active) return;
    const point = pointFrom(event);
    if (!point) return;
    if (!first) {
      setFirst(point);
      return;
    }
    const bbox = [Math.min(first.x, point.x), Math.min(first.y, point.y), Math.max(first.x, point.x), Math.max(first.y, point.y)];
    setFirst(null);
    setHover(null);
    try {
      const saved = await saveBBox(active.id, bbox);
      setActive(saved);
      setSamples((current) => current.map((sample) => (sample.id === saved.id ? saved : sample)));
      setMessage("Box saved");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the box");
    }
  }

  async function onDelete(sample: Sample) {
    await deleteSample(sample.id);
    if (skuId != null) await loadSamples(skuId);
  }

  async function onTrainStarted() {
    setDialog(null);
    setError(null);
    try {
      setTrain(await trainStatus());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not read the training status");
    }
  }

  const activeModel = workerModels.find((model) => model.active) ?? null;
  const running = train?.status === "running";

  const previewBox = (() => {
    if (first && hover) {
      return [Math.min(first.x, hover.x), Math.min(first.y, hover.y), Math.max(first.x, hover.x), Math.max(first.y, hover.y)];
    }
    return active?.bbox ?? null;
  })();

  return (
    <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[280px_minmax(0,1fr)_300px]">
      <section className="panel flex flex-col gap-4 p-4">
        <h1 className="font-medium">Product</h1>
        <Field label="Existing SKU">
          <SelectInput value={skuId ?? ""} onChange={(event) => setSkuId(Number(event.target.value))}>
            {skus.length === 0 ? <option value="">No SKUs yet</option> : null}
            {skus.map((sku) => (
              <option key={sku.id} value={sku.id}>
                {sku.sku}
              </option>
            ))}
          </SelectInput>
        </Field>
        <div className="h-px bg-[rgba(237,237,237,0.08)]" />
        <h2 className="font-medium">New SKU</h2>
        <Field label="SKU">
          <TextInput value={draft.sku} onChange={(event) => setDraft({ ...draft, sku: event.target.value })} />
        </Field>
        <Field label="Product name">
          <TextInput value={draft.name} onChange={(event) => setDraft({ ...draft, name: event.target.value })} />
        </Field>
        <Field label="Barcode">
          <TextInput className="num" value={draft.barcode} onChange={(event) => setDraft({ ...draft, barcode: event.target.value })} />
        </Field>
        <Field label="UOM">
          <SelectInput value={draft.uom} onChange={(event) => setDraft({ ...draft, uom: event.target.value })}>
            {["EA", "CTN", "PK", "RL"].map((uom) => (
              <option key={uom}>{uom}</option>
            ))}
          </SelectInput>
        </Field>
        <Button type="button" onClick={onCreate} disabled={busy || !draft.sku || !draft.name || !draft.barcode}>
          Create SKU
        </Button>
        <Button type="button" tone="quiet" onClick={onSnap} disabled={busy || skuId == null || !status?.pi_online || Boolean(status?.camera_error)}>
          Snap frame
        </Button>
        {status?.camera_error || status?.pi_error ? (
          <Notice tone="err">{status.camera_error || status.pi_error}</Notice>
        ) : null}
        {message ? <Notice tone="ok">{message}</Notice> : null}
        {error ? <Notice tone="err">{error}</Notice> : null}
      </section>

      <section className="panel flex flex-col overflow-hidden">
        <div className="border-b border-[rgba(237,237,237,0.08)] px-4 py-3">
          <h2 className="font-medium">Frame</h2>
          <p className="text-[13px] text-secondary">
            {active ? "Click two corners to mark the product" : "Snap a frame, then mark the product"}
          </p>
        </div>
        <div ref={stageRef} className="relative aspect-video w-full bg-sidebar">
          {active ? (
            <>
              <img ref={imgRef} src={active.image_url} alt="Captured frame" className="h-full w-full object-contain" />
              <div
                className="absolute cursor-crosshair"
                style={fit}
                onClick={onClick}
                onMouseMove={(event) => first && setHover(pointFrom(event))}
              >
                {previewBox ? (
                  <div
                    className="absolute border border-signal"
                    style={{
                      left: `${previewBox[0] * 100}%`,
                      top: `${previewBox[1] * 100}%`,
                      width: `${(previewBox[2] - previewBox[0]) * 100}%`,
                      height: `${(previewBox[3] - previewBox[1]) * 100}%`,
                    }}
                  />
                ) : null}
              </div>
            </>
          ) : !status?.pi_online || status.camera_error ? (
            <div className="flex h-full w-full items-center justify-center px-8 text-center text-[13px] text-secondary">
              {status?.camera_error || status?.pi_error || ""}
            </div>
          ) : (
            <img src="/api/camera/stream" alt="Live camera preview" className="h-full w-full object-contain" />
          )}
        </div>
      </section>

      <section className="panel flex min-h-0 flex-col gap-4 p-4">
        <div className="flex items-baseline justify-between">
          <h2 className="font-medium">Samples</h2>
          <span className="num text-[13px] text-muted">{samples.length}</span>
        </div>
        <div className="flex max-h-64 flex-col gap-2 overflow-auto">
          {samples.length === 0 ? <p className="text-[13px] text-secondary">No samples for this SKU</p> : null}
          {samples.map((sample) => (
            <div key={sample.id} className={`flex items-center gap-2 rounded-[8px] p-1 ${active?.id === sample.id ? "bg-raised" : ""}`}>
              <button type="button" className="min-w-0 flex-1 text-left" onClick={() => { setActive(sample); setFirst(null); }}>
                <img src={sample.image_url} alt="" className="h-14 w-full rounded-[4px] object-cover" />
                <span className="num mt-1 block text-[12px] text-secondary">{sample.bbox ? "Boxed" : "Unmarked"}</span>
              </button>
              <button type="button" className="press px-2 text-[13px] text-secondary hover:text-ink" onClick={() => onDelete(sample)}>
                Delete
              </button>
            </div>
          ))}
        </div>
        <div className="mt-auto flex flex-col gap-3">
          <p className="text-[13px] text-secondary">
            Trains on every annotated SKU. Train continues the active model; train from scratch starts from yolov8n.pt.
          </p>
          <p className="text-[13px] text-secondary">
            Active model: <span className="num text-ink">{activeModel ? activeModel.name : "none"}</span>
          </p>
          <div className="flex flex-wrap gap-2">
            <Button type="button" onClick={() => setDialog("finetune")} disabled={busy || running || Boolean(workerError) || !activeModel}>
              Train {activeModel ? activeModel.name : ""}
            </Button>
            <Button type="button" tone="quiet" onClick={() => setDialog("scratch")} disabled={busy || running || Boolean(workerError)}>
              Train from scratch
            </Button>
          </div>
          {!activeModel && !workerError ? <Notice tone="err">No active model. Set one on the Models page, or train from scratch.</Notice> : null}
          {workerError ? <Notice tone="err">{workerError}</Notice> : null}
          {train?.model_name ? (
            <p className="text-[13px] text-secondary">
              {train.status === "running" ? "Training " : train.status === "done" ? "Trained " : train.status === "failed" ? "Failed: " : ""}
              <span className="num text-ink">{train.model_name}</span>
              {train.base ? <span className="num text-muted">{" from " + train.base}</span> : null}
            </p>
          ) : null}
          {train?.status === "running" ? (
            <p className="num text-[12px] text-secondary">
              {train.elapsed_s != null ? formatElapsed(train.elapsed_s) : ""}
              {train.epoch && train.epochs ? ` · epoch ${train.epoch}/${train.epochs}` : train.epochs ? ` · ${train.epochs} epochs, starting` : ""}
            </p>
          ) : null}
          {train?.status === "running" && train.worker_reachable === false ? <Notice tone="err">Worker not reachable, retrying</Notice> : null}
          {train?.backup ? (
            <p className="text-[13px] text-secondary">
              Backup kept as <span className="num text-ink">{train.backup}</span>
            </p>
          ) : null}
          <div className="h-1 overflow-hidden rounded-[4px] bg-raised">
            <div className="h-full bg-ink" style={{ width: `${Math.round((train?.progress ?? 0) * 100)}%`, transition: "width 150ms cubic-bezier(0.22, 1, 0.36, 1)" }} />
          </div>
          {train?.log ? (
            <pre className="num max-h-52 overflow-auto whitespace-pre-wrap text-[12px] text-secondary">{train.log}</pre>
          ) : (
            <p className="text-[13px] text-muted">No training run yet</p>
          )}
        </div>
      </section>
      {dialog ? <TrainDialog mode={dialog} onClose={() => setDialog(null)} onStarted={onTrainStarted} /> : null}
    </div>
  );
}
