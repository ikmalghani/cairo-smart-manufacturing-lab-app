import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { benchmark, getSettings, saveInference } from "../api";
import type { OutletContext } from "../components/Shell";
import { Button, Field, Notice, TextInput } from "../components/ui";
import type { Benchmark } from "../types";

export function InferencePage() {
  const [url, setUrl] = useState("http://10.20.21.15:8095");
  const [conf, setConf] = useState("0.40");
  const [timeoutMs, setTimeoutMs] = useState("2500");
  const [result, setResult] = useState<Benchmark | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { status } = useOutletContext<OutletContext>();

  useEffect(() => {
    getSettings()
      .then((settings) => {
        setUrl(settings.inference_url);
        setConf(settings.inference_conf.toFixed(2));
        setTimeoutMs(String(settings.inference_timeout_ms));
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load inference settings"));
  }, []);

  function payload() {
    return {
      inference_url: url,
      inference_conf: Number(conf),
      inference_timeout_ms: Number(timeoutMs),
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

  return (
    <div className="grid h-full min-h-[640px] grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(280px,0.7fr)]">
      <section className="panel flex flex-col gap-5 p-5">
        <div>
          <h1 className="font-medium">Object detection</h1>
          <p className="mt-2 max-w-xl text-secondary">
            NOREAD frames are scored on the LAN worker. The call times out inside the WMS window. If the worker does not answer, the responder publishes a no read.
          </p>
        </div>
        <Field label="Worker URL">
          <TextInput className="num" value={url} onChange={(event) => setUrl(event.target.value)} aria-label="Worker URL" />
        </Field>
        <div className="grid gap-4 md:grid-cols-2">
          <Field label="Confidence" hint="Default 0.40">
            <TextInput className="num" value={conf} onChange={(event) => setConf(event.target.value)} inputMode="decimal" />
          </Field>
          <Field label="Request timeout" hint="Default 2500 ms, inside the 5 s NOREAD window">
            <TextInput className="num" value={timeoutMs} onChange={(event) => setTimeoutMs(event.target.value)} inputMode="numeric" />
          </Field>
        </div>
        {status?.inference_error ? <Notice tone="err">{status.inference_error}</Notice> : null}
        {status?.pi_error ? <Notice tone="err">{status.pi_error}</Notice> : null}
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
              <dd className="num">{result.path}</dd>
            </dl>
          </>
        ) : (
          <p className="text-secondary">Send a test frame on the selected path to read device, model, and latency.</p>
        )}
      </section>
    </div>
  );
}
