import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { activateModel, benchmark, getSettings, importModel, listModels, saveInference } from "../api";
import type { OutletContext } from "../components/Shell";
import { Button, Field, Notice, Switch, TextInput } from "../components/ui";
import type { Benchmark, WorkerModel } from "../types";

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatWhen(value: string) {
  return value.length >= 19 ? value.slice(0, 19).replace("T", " ") : value;
}

export function InferencePage() {
  const [mode, setMode] = useState<"local" | "remote">("local");
  const [url, setUrl] = useState("http://10.20.21.15:8095");
  const [modelPath, setModelPath] = useState("/opt/vision-identify/models/detector.pt");
  const [conf, setConf] = useState("0.40");
  const [timeoutMs, setTimeoutMs] = useState("2500");
  const [fallback, setFallback] = useState(true);
  const [models, setModels] = useState<WorkerModel[]>([]);
  const [workerError, setWorkerError] = useState<string | null>(null);
  const [importName, setImportName] = useState("");
  const [importFile, setImportFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [result, setResult] = useState<Benchmark | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { status } = useOutletContext<OutletContext>();

  async function refreshModels() {
    try {
      const data = await listModels();
      setModels(data.models);
      setWorkerError(null);
    } catch (err) {
      setModels([]);
      setWorkerError(err instanceof Error ? err.message : "Inference worker not found");
    }
  }

  useEffect(() => {
    getSettings()
      .then((settings) => {
        setMode(settings.inference_mode);
        setUrl(settings.inference_url);
        setModelPath(settings.inference_model);
        setConf(settings.inference_conf.toFixed(2));
        setTimeoutMs(String(settings.inference_timeout_ms));
        setFallback(settings.inference_fallback);
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load inference settings"));
    refreshModels().catch(() => undefined);
    const id = window.setInterval(() => {
      refreshModels().catch(() => undefined);
    }, 5000);
    return () => window.clearInterval(id);
  }, []);

  function payload() {
    return {
      inference_mode: mode,
      inference_url: url,
      inference_model: modelPath,
      inference_conf: Number(conf),
      inference_timeout_ms: Number(timeoutMs),
      inference_fallback: fallback,
    };
  }

  async function onSave() {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await saveInference(payload());
      setNotice("Inference settings saved");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save the inference path");
    } finally {
      setBusy(false);
    }
  }

  async function onTest() {
    setBusy(true);
    setError(null);
    try {
      setResult(await benchmark(payload()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Benchmark failed");
    } finally {
      setBusy(false);
    }
  }

  async function onUse(name: string) {
    setBusy(true);
    setError(null);
    try {
      await activateModel(name);
      await refreshModels();
      setNotice(`${name} is the active model`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not select that model");
    } finally {
      setBusy(false);
    }
  }

  async function onImport() {
    if (!importFile) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await importModel(importFile, importName.trim());
      setImportFile(null);
      setImportName("");
      setFileKey((value) => value + 1);
      await refreshModels();
      setNotice(`Imported ${saved.name}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="grid h-full min-h-[640px] grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(280px,0.7fr)]">
      <section className="panel flex flex-col gap-5 p-5">
        <div>
          <h1 className="font-medium">Object detection</h1>
          <p className="mt-2 max-w-xl text-secondary">
            Choose where NOREAD frames are scored. Remote calls time out inside the WMS window and can fall back to the Pi.
          </p>
        </div>
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-2 font-medium">Execution path</legend>
          <label className={`flex cursor-pointer gap-3 rounded-[8px] border px-3 py-3 ${mode === "local" ? "border-[rgba(237,237,237,0.08)] bg-raised" : "border-transparent"}`}>
            <input type="radio" name="path" className="mt-1" checked={mode === "local"} onChange={() => setMode("local")} />
            <span>
              <span className="block">Local on the Raspberry Pi</span>
              <span className="mt-1 block text-[13px] text-secondary">Scores with the weights file stored on the Pi</span>
            </span>
          </label>
          <label className={`flex cursor-pointer gap-3 rounded-[8px] border px-3 py-3 ${mode === "remote" ? "border-[rgba(237,237,237,0.08)] bg-raised" : "border-transparent"}`}>
            <input type="radio" name="path" className="mt-1" checked={mode === "remote"} onChange={() => setMode("remote")} />
            <span className="min-w-0 flex-1">
              <span className="block">Remote LAN worker</span>
              <span className="mt-1 block text-[13px] text-secondary">Scores with the active model in the worker catalog</span>
              {mode === "remote" ? (
                <span className="mt-3 block">
                  <TextInput className="num" value={url} onChange={(event) => setUrl(event.target.value)} aria-label="Remote endpoint URL" />
                </span>
              ) : (
                <span className="num mt-1 block text-[12px] text-secondary">{url}</span>
              )}
            </span>
          </label>
        </fieldset>
        {mode === "local" ? (
          <Field label="Weights file on the Raspberry Pi" hint="Used only when detection runs on the Pi. Separate from the worker catalog">
            <TextInput className="num" value={modelPath} onChange={(event) => setModelPath(event.target.value)} />
          </Field>
        ) : null}
        <div>
          <h2 className="font-medium">Worker models</h2>
          <p className="mt-2 text-[13px] text-secondary">
            Imported weights are never replaced by training. A file already in the worker volume, such as detector.pt, is imported.
          </p>
        </div>
        {workerError ? <Notice tone="err">{workerError}</Notice> : null}
        {models.length === 0 && !workerError ? <p className="text-[13px] text-secondary">No models on the worker yet</p> : null}
        <div className="flex flex-col gap-2">
          {models.map((model) => (
            <div key={model.name} className={`flex flex-wrap items-center gap-3 rounded-[8px] px-3 py-3 ${model.active ? "bg-raised" : ""}`}>
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-baseline gap-2">
                  <span className="num">{model.name}</span>
                  <span className="text-[13px] text-secondary">{model.origin === "imported" ? "Imported" : "Trained"}</span>
                  {model.active ? <span className="text-[13px] text-secondary">Active</span> : null}
                </div>
                <div className="num mt-1 text-[12px] text-muted">
                  {formatSize(model.size)} · {formatWhen(model.modified)}
                  {model.classes && model.classes.length > 0 ? ` · ${model.classes.join(", ")}` : ""}
                </div>
              </div>
              <Button type="button" tone="quiet" onClick={() => onUse(model.name)} disabled={busy || model.active || Boolean(workerError)}>
                Use this model
              </Button>
            </div>
          ))}
        </div>
        <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] md:items-end">
          <Field label="Import name" hint="Rejected if that name is already in the catalog">
            <TextInput className="num" value={importName} onChange={(event) => setImportName(event.target.value)} placeholder="line-b" />
          </Field>
          <Field label="Weights file">
            <label className="btn btn-quiet press inline-flex w-full cursor-pointer items-center">
              <span className="num truncate">{importFile ? importFile.name : "Choose .pt"}</span>
              <input
                key={fileKey}
                type="file"
                accept=".pt,application/octet-stream"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0] ?? null;
                  setImportFile(file);
                  if (file && !importName.trim()) {
                    setImportName(file.name.replace(/\.pt$/i, ""));
                  }
                }}
              />
            </label>
          </Field>
          <Button type="button" tone="quiet" onClick={onImport} disabled={busy || !importFile || !importName.trim() || Boolean(workerError)}>
            Import
          </Button>
        </div>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Confidence" hint="Default 0.40">
            <TextInput className="num" value={conf} onChange={(event) => setConf(event.target.value)} inputMode="decimal" />
          </Field>
          <Field label="Request timeout" hint="Default 2500 ms, inside the 5 s NOREAD window">
            <TextInput className="num" value={timeoutMs} onChange={(event) => setTimeoutMs(event.target.value)} inputMode="numeric" />
          </Field>
        </div>
        <div className="flex items-center justify-between gap-4 rounded-[8px] bg-raised px-3 py-3">
          <span>Fallback to Pi on timeout or error</span>
          <Switch on={fallback} label="Fallback to Pi" onChange={setFallback} />
        </div>
        {mode === "remote" && status?.inference_error ? <Notice tone="err">{status.inference_error}</Notice> : null}
        {mode === "local" && status?.pi_error ? <Notice tone="err">{status.pi_error}</Notice> : null}
        {notice ? <Notice tone="ok">{notice}</Notice> : null}
        {error ? <Notice tone="err">{error}</Notice> : null}
        <div className="flex gap-2">
          <Button type="button" tone="quiet" onClick={onSave} disabled={busy}>
            Save
          </Button>
          <Button type="button" onClick={onTest} disabled={busy}>
            Test connection and benchmark
          </Button>
        </div>
      </section>
      <section className="panel flex flex-col gap-4 p-5">
        <h2 className="font-medium">Benchmark</h2>
        {result ? (
          <>
            <div>
              <div className="num text-[40px] font-medium leading-none">
                {result.latency_ms.toFixed(0)}
                <span className="ml-2 text-[16px] font-normal text-secondary">ms</span>
              </div>
              <p className="mt-3 text-secondary">{result.error || "Measured round trip"}</p>
            </div>
            <dl className="grid grid-cols-[120px_minmax(0,1fr)] gap-y-3 text-[13px]">
              <dt className="text-secondary">Status</dt>
              <dd>{result.status}</dd>
              <dt className="text-secondary">Device</dt>
              <dd className="num">{result.device}</dd>
              <dt className="text-secondary">Model</dt>
              <dd className="num break-all">{result.model_loaded ? result.model_path : "Not loaded"}</dd>
              <dt className="text-secondary">Path</dt>
              <dd className="num">{result.fell_back ? "Fell back to Pi" : result.path}</dd>
            </dl>
          </>
        ) : (
          <p className="text-secondary">Send a test frame on the selected path to read device, model, and latency.</p>
        )}
      </section>
    </div>
  );
}
