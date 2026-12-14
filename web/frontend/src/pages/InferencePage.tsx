import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { benchmark, getSettings, saveInference } from "../api";
import type { OutletContext } from "../components/Shell";
import { Button, Field, Notice, Switch, TextInput } from "../components/ui";
import type { Benchmark } from "../types";

export function InferencePage() {
  const [mode, setMode] = useState<"local" | "remote">("local");
  const [url, setUrl] = useState("http://10.20.21.15:8095");
  const [modelPath, setModelPath] = useState("/opt/vision-identify/models/detector.pt");
  const [modelName, setModelName] = useState("yolov8n");
  const [conf, setConf] = useState("0.40");
  const [timeoutMs, setTimeoutMs] = useState("2500");
  const [fallback, setFallback] = useState(true);
  const [result, setResult] = useState<Benchmark | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { status } = useOutletContext<OutletContext>();

  useEffect(() => {
    getSettings()
      .then((settings) => {
        setMode(settings.inference_mode);
        setUrl(settings.inference_url);
        setModelPath(settings.inference_model);
        setModelName(settings.inference_model_name);
        setConf(settings.inference_conf.toFixed(2));
        setTimeoutMs(String(settings.inference_timeout_ms));
        setFallback(settings.inference_fallback);
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load inference settings"));
  }, []);

  function payload() {
    return {
      inference_mode: mode,
      inference_url: url,
      inference_model: modelPath,
      inference_model_name: modelName,
      inference_conf: Number(conf),
      inference_timeout_ms: Number(timeoutMs),
      inference_fallback: fallback,
    };
  }

  async function onSave() {
    setBusy(true);
    setError(null);
    try {
      await saveInference(payload());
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
              <span className="num mt-1 block text-[12px] text-secondary">{modelPath}</span>
            </span>
          </label>
          <label className={`flex cursor-pointer gap-3 rounded-[8px] border px-3 py-3 ${mode === "remote" ? "border-[rgba(237,237,237,0.08)] bg-raised" : "border-transparent"}`}>
            <input type="radio" name="path" className="mt-1" checked={mode === "remote"} onChange={() => setMode("remote")} />
            <span className="min-w-0 flex-1">
              <span className="block">Remote LAN worker</span>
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
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Model path" hint="Used when the path is local">
            <TextInput className="num" value={modelPath} onChange={(event) => setModelPath(event.target.value)} />
          </Field>
          <Field label="Model name">
            <TextInput className="num" value={modelName} onChange={(event) => setModelName(event.target.value)} />
          </Field>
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
