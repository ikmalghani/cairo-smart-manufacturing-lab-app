import { Camera, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState, type ImgHTMLAttributes } from "react";
import { useOutletContext } from "react-router-dom";
import { ApiError, captureFrame, createSku, currentGrowJob, growDataset, growJobStatus, removeCopies, uploadDataset, deleteSample, listModels, listSamples, listSkus } from "../api";
import { AnnotationEditor } from "../components/AnnotationEditor";
import { CreateInWmsDialog, WmsBadges } from "../components/CreateInWmsDialog";
import type { OutletContext } from "../components/Shell";
import { TrainPanel } from "../components/TrainPanel";
import { Button, Field, Notice, SelectInput, TextInput } from "../components/ui";
import type { Sample, Sku, WorkerModel } from "../types";
import type { GrowJob } from "../api";

function RetryImage(props: ImgHTMLAttributes<HTMLImageElement> & { src: string }) {
  const [attempt, setAttempt] = useState(0);
  useEffect(() => setAttempt(0), [props.src]);
  const src = attempt === 0 ? props.src : `${props.src}${props.src.includes("?") ? "&" : "?"}retry=${attempt}`;
  return (
    <img
      {...props}
      src={src}
      onError={() => {
        if (attempt < 4) window.setTimeout(() => setAttempt((n) => n + 1), 800 * (attempt + 1));
      }}
    />
  );
}

function timeOf(value: string) {
  return value.length >= 19 ? value.slice(11, 19) : value;
}

export function CapturePage() {
  const [skus, setSkus] = useState<Sku[]>([]);
  const [skuId, setSkuId] = useState<number | null>(null);
  const [samples, setSamples] = useState<Sample[]>([]);
  const [editing, setEditing] = useState<number | null>(null);
  const [draft, setDraft] = useState({ sku: "", name: "", barcode: "", uom: "EA" });
  const [workerModels, setWorkerModels] = useState<WorkerModel[]>([]);
  const [workerError, setWorkerError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [wmsOpen, setWmsOpen] = useState(false);
  const [copies, setCopies] = useState(3);
  const [datasetNote, setDatasetNote] = useState<string | null>(null);
  const uploadRef = useRef<HTMLInputElement>(null);
  const [growJob, setGrowJob] = useState<GrowJob | null>(null);
  const growing = growJob?.state === "running";
  const { status } = useOutletContext<OutletContext>();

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
    loadSkus().catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load SKUs"));
    // initial catalog only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    setEditing(null);
    if (skuId == null) {
      setSamples([]);
      return;
    }
    loadSamples(skuId).catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load frames"));
  }, [skuId]);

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

  async function onCapture() {
    if (skuId == null) return;
    setBusy(true);
    setError(null);
    try {
      await captureFrame(skuId);
      await loadSamples(skuId);
      setMessage("Frame captured. Open it to mark the product.");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Capture failed");
    } finally {
      setBusy(false);
    }
  }

  async function onDeleteFrame(sample: Sample) {
    await deleteSample(sample.id);
    // Deleting an original also deletes its copies, so reload the list.
    if (skuId != null) await loadSamples(skuId);
  }

  async function onUpload(files: FileList | null) {
    if (!files || files.length === 0 || skuId == null) return;
    setBusy(true);
    setError(null);
    setDatasetNote(null);
    try {
      const result = await uploadDataset(skuId, Array.from(files));
      await loadSamples(skuId);
      const reasons = Object.entries(result.skipped_reasons)
        .map(([reason, count]) => `${count} ${reason}`)
        .join(", ");
      setDatasetNote(
        `${result.added} added, ${result.boxed} with boxes, ${result.skipped} skipped${reasons ? ` (${reasons})` : ""}` +
          (result.several_boxes ? `. ${result.several_boxes} label ${result.several_boxes === 1 ? "file had" : "files had"} several boxes; the matching or largest box was used.` : "."),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not upload the dataset");
    } finally {
      setBusy(false);
      if (uploadRef.current) uploadRef.current.value = "";
    }
  }

  const followGrow = async (job: GrowJob, id: number) => {
    setGrowJob(job);
    let current = job;
    while (current.state === "running") {
      await new Promise((resolve) => window.setTimeout(resolve, 700));
      try {
        current = await growJobStatus(current.job_id);
      } catch {
        continue;
      }
      setGrowJob(current);
    }
    await loadSamples(id).catch(() => undefined);
    if (current.state === "failed") setError(current.error || "Grow dataset failed");
    else setDatasetNote(`${current.made} copies made from ${current.sources} boxed frames`);
  };

  async function onGrow() {
    if (skuId == null) return;
    setError(null);
    setDatasetNote(null);
    try {
      const job = await growDataset(skuId, copies);
      await followGrow(job, skuId);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not grow the dataset");
    }
  }

  // After a reload, pick up a grow job that is still running for this product.
  useEffect(() => {
    if (skuId == null) return;
    let stale = false;
    currentGrowJob(skuId)
      .then((data) => {
        if (!stale && data.job && data.job.state === "running") void followGrow(data.job, skuId);
      })
      .catch(() => undefined);
    return () => {
      stale = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [skuId]);

  async function onRemoveCopies() {
    if (skuId == null) return;
    setBusy(true);
    setError(null);
    try {
      const result = await removeCopies(skuId);
      await loadSamples(skuId);
      setDatasetNote(`${result.removed} copies removed`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not remove the copies");
    } finally {
      setBusy(false);
    }
  }

  function onChanged(saved: Sample) {
    setSamples((current) => current.map((item) => (item.id === saved.id ? saved : item)));
  }

  const sku = skus.find((item) => item.id === skuId) ?? null;
  const cameraError = status?.camera_error || status?.pi_error || null;
  const boxed = samples.filter((sample) => sample.bbox).length;
  const copyCount = samples.filter((sample) => sample.source_id != null).length;
  const originals = samples.length - copyCount;
  const boxedOriginals = samples.filter((sample) => sample.source_id == null && sample.bbox).length;

  return (
    <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[280px_minmax(0,1fr)_340px]">
      <section className="panel flex flex-col gap-4 p-4">
        <h1 className="font-medium">Product</h1>
        <Field label="Existing SKU">
          <SelectInput value={skuId ?? ""} onChange={(event) => setSkuId(Number(event.target.value))}>
            {skus.length === 0 ? <option value="">No SKUs yet</option> : null}
            {skus.map((item) => (
              <option key={item.id} value={item.id}>
                {item.sku}
              </option>
            ))}
          </SelectInput>
        </Field>
        {skuId != null && skus.find((item) => item.id === skuId) ? (
          skus.find((item) => item.id === skuId)?.wms_entity_id ? (
            <WmsBadges sku={skus.find((item) => item.id === skuId)!} />
          ) : (
            <Button type="button" tone="quiet" onClick={() => setWmsOpen(true)}>
              Create in WMS
            </Button>
          )
        ) : null}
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
        {message ? <Notice tone="ok">{message}</Notice> : null}
        {error ? <Notice tone="err">{error}</Notice> : null}
        {wmsOpen && skus.find((item) => item.id === skuId) ? (
          <CreateInWmsDialog
            sku={skus.find((item) => item.id === skuId)!}
            onClose={() => setWmsOpen(false)}
            onCreated={(saved, entityId) => {
              setWmsOpen(false);
              loadSkus(saved.id).catch(() => undefined);
              setMessage(saved.sku + " is in the WMS (#" + entityId + "). The ASM receives it at the next WMS sync, about every 30 minutes.");
            }}
          />
        ) : null}
      </section>

      <div className="flex min-w-0 flex-col gap-4">
        <section className="panel flex flex-col overflow-hidden">
          <div className="flex items-center justify-between gap-3 border-b border-[rgba(237,237,237,0.08)] px-4 py-3">
            <div>
              <h2 className="font-medium">Live camera</h2>
              <p className="text-[13px] text-secondary">{sku ? <>Capturing for <span className="num text-ink">{sku.sku}</span></> : "Choose or create a SKU first"}</p>
            </div>
            <Button type="button" onClick={onCapture} disabled={busy || skuId == null || !status?.pi_online || Boolean(status?.camera_error)}>
              <span className="inline-flex items-center gap-2">
                <Camera size={16} strokeWidth={1.5} />
                Capture frame
              </span>
            </Button>
          </div>
          <div className="relative aspect-video w-full bg-sidebar">
            {cameraError ? (
              <div className="flex h-full w-full items-center justify-center px-8 text-center text-[13px] text-secondary">{cameraError}</div>
            ) : (
              <img src="/api/camera/stream" alt="Live camera preview" className="h-full w-full object-contain" />
            )}
          </div>
        </section>

        <section className="panel flex flex-col gap-3 p-4">
          <div className="flex items-baseline justify-between">
            <div>
              <h2 className="font-medium">Captured frames</h2>
              <p className="text-[13px] text-secondary">Open a frame to draw the box around the product</p>
            </div>
            <span className="num text-[13px] text-muted">
              {samples.length} frames · {boxed} boxed · {originals} originals · {copyCount} copies
            </span>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <input
              ref={uploadRef}
              type="file"
              multiple
              accept=".jpg,.jpeg,.png,.zip,image/jpeg,image/png,application/zip"
              className="hidden"
              onChange={(event) => void onUpload(event.target.files)}
            />
            <Button type="button" tone="quiet" onClick={() => uploadRef.current?.click()} disabled={busy || skuId == null}>
              <span className="inline-flex items-center gap-2">
                <Upload size={16} strokeWidth={1.5} />
                Upload dataset
              </span>
            </Button>
            <label className="inline-flex items-center gap-2 text-[13px] text-secondary">
              Copies per frame
              <SelectInput value={String(copies)} onChange={(event) => setCopies(Number(event.target.value))}>
                {[2, 3, 5].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </SelectInput>
            </label>
            <Button type="button" tone="quiet" onClick={() => void onGrow()} disabled={busy || growing || skuId == null || boxedOriginals === 0}>
              {growing && growJob ? `Growing ${growJob.done} of ${growJob.total}` : "Grow dataset"}
            </Button>
            {copyCount > 0 ? (
              <Button type="button" tone="quiet" onClick={() => void onRemoveCopies()} disabled={busy}>
                Remove copies
              </Button>
            ) : null}
          </div>
          {datasetNote ? <p className="text-[13px] text-secondary">{datasetNote}</p> : null}
          {samples.length === 0 ? <p className="text-[13px] text-secondary">No frames for this SKU yet. Use Capture frame above.</p> : null}
          <div className="grid grid-cols-2 gap-3 md:grid-cols-3 2xl:grid-cols-4">
            {samples.map((sample) => (
              <div key={sample.id} className="group relative">
                <button
                  type="button"
                  onClick={() => setEditing(sample.id)}
                  className="press block w-full overflow-hidden rounded-[8px] border border-[rgba(237,237,237,0.08)] text-left hover:border-[rgba(237,237,237,0.24)]"
                  aria-label={`Open frame from ${timeOf(sample.created_at)}`}
                >
                  <div className="relative aspect-video bg-sidebar">
                    <RetryImage src={sample.image_url} alt="" loading="lazy" className="h-full w-full object-cover" />
                    {sample.bbox ? (
                      <div
                        className="absolute border border-signal"
                        style={{
                          left: `${sample.bbox[0] * 100}%`,
                          top: `${sample.bbox[1] * 100}%`,
                          width: `${(sample.bbox[2] - sample.bbox[0]) * 100}%`,
                          height: `${(sample.bbox[3] - sample.bbox[1]) * 100}%`,
                        }}
                      />
                    ) : null}
                  </div>
                  <div className="flex items-center justify-between px-2 py-2 text-[12px]">
                    <span className="inline-flex items-center gap-2 text-secondary">
                      <span className="h-1.5 w-1.5 rounded-full" style={{ background: sample.bbox ? "#4cc38a" : "#85858b" }} />
                      {sample.bbox ? "Boxed" : "Not boxed"}
                    </span>
                    {sample.source_id != null ? <span className="text-muted">Copy</span> : null}
                    <span className="num text-muted">{timeOf(sample.created_at)}</span>
                  </div>
                </button>
                <button
                  type="button"
                  aria-label="Delete frame"
                  title="Delete frame"
                  onClick={() => onDeleteFrame(sample).catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not delete the frame"))}
                  className="press absolute right-2 top-2 flex h-7 w-7 items-center justify-center rounded-[8px] bg-[rgba(15,15,16,0.8)] text-secondary hover:text-ink"
                >
                  <Trash2 size={16} strokeWidth={1.5} />
                </button>
              </div>
            ))}
          </div>
        </section>
      </div>

      <TrainPanel
        workerModels={workerModels}
        workerError={workerError}
        onFinished={() => {
          refreshModels();
          if (skuId != null) loadSkus(skuId).catch(() => undefined);
        }}
      />

      {editing != null ? (
        <AnnotationEditor
          samples={samples}
          sampleId={editing}
          skuLabel={sku ? sku.sku : ""}
          onSelect={setEditing}
          onChange={onChanged}
          onDeleteFrame={onDeleteFrame}
          onClose={() => setEditing(null)}
        />
      ) : null}
    </div>
  );
}
