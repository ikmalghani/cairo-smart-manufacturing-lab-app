import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { getDetections, getTelemetry, setMode } from "../api";
import { FrameViewport } from "../components/FrameViewport";
import type { OutletContext } from "../components/Shell";
import { StacklightPanel } from "../components/Stacklight";
import { TelemetryChart } from "../components/TelemetryChart";
import type { Detection, TelemetryPoint } from "../types";

export function StationPage() {
  const { status, refresh } = useOutletContext<OutletContext>();
  const [detections, setDetections] = useState<Detection[]>([]);
  const [detectError, setDetectError] = useState<string | null>(null);
  const [history, setHistory] = useState<TelemetryPoint[]>([]);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stop = false;
    async function tick() {
      try {
        const [boxes, tele] = await Promise.all([getDetections(), getTelemetry()]);
        if (!stop) {
          setDetections(boxes.detections);
          setDetectError(boxes.error ?? null);
          setHistory(tele.history);
        }
      } catch {
        /* status bar already reports API loss */
      }
    }
    tick();
    const id = window.setInterval(tick, 2000);
    return () => {
      stop = true;
      window.clearInterval(id);
    };
  }, [status?.pi_online]);

  async function choose(mode: "ui" | "responder") {
    setBusy(true);
    try {
      await setMode(mode);
      await refresh();
    } finally {
      setBusy(false);
    }
  }

  const mode = status?.station_mode ?? "ui";
  const lamps = status?.stacklight ?? { red: false, amber: false, green: false, buzzer: false, available: false };
  const temp = status?.telemetry?.temp_c;
  const hum = status?.telemetry?.humidity;
  const cameraError = status?.camera_error ?? status?.pi_error ?? null;
  const stackWarning = lamps.error ?? status?.pi_error ?? null;
  const dhtWarning = status?.dht_error ?? status?.pi_error ?? null;
  const piOnline = status?.pi_online ?? false;

  return (
    <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1.7fr)_minmax(300px,0.78fr)]">
      <section className="panel flex flex-col overflow-hidden">
        <div className="flex flex-wrap items-center gap-3 border-b border-[rgba(237,237,237,0.08)] px-4 py-3">
          <div className="min-w-0">
            <h1 className="font-medium">Live camera</h1>
            <p className="num text-[12px] text-muted">{cameraError ? cameraError : "1280×720 MJPG"}</p>
            {detectError && !cameraError ? <p className="text-[12px] text-secondary">{detectError}</p> : null}
          </div>
          <div className="ml-auto flex rounded-[8px] bg-raised p-1" role="group" aria-label="Camera mode">
            <button
              type="button"
              disabled={busy || !piOnline}
              aria-pressed={mode === "ui"}
              onClick={() => choose("ui")}
              className={`press h-8 rounded-[4px] px-4 text-[13px] font-medium ${mode === "ui" ? "bg-ink text-page" : "text-secondary"}`}
            >
              UI mode
            </button>
            <button
              type="button"
              disabled={busy || !piOnline}
              aria-pressed={mode === "responder"}
              onClick={() => choose("responder")}
              className={`press h-8 rounded-[4px] px-4 text-[13px] font-medium ${mode === "responder" ? "bg-ink text-page" : "text-secondary"}`}
            >
              Responder mode
            </button>
          </div>
        </div>
        <div className="relative aspect-video w-full">
          <div className="absolute inset-0">
            <FrameViewport src={status && !cameraError ? "/api/camera/stream" : null} detections={detections} empty={cameraError} />
          </div>
        </div>
      </section>
      <div className="flex min-h-0 flex-col gap-4">
        <StacklightPanel
          lamps={lamps}
          mode={mode}
          onChanged={refresh}
          disabled={!status || !lamps.available}
          warning={!status || lamps.available ? null : stackWarning || "Stacklight not found"}
        />
        <section className="panel flex min-h-[280px] flex-1 flex-col p-4">
          <div className="mb-4 flex items-baseline justify-between">
            <h2 className="font-medium">DHT11</h2>
            {dhtWarning ? <span className="text-[12px] text-muted">{dhtWarning}</span> : null}
          </div>
          <div className="mb-4 flex items-end justify-between gap-6">
            <div>
              <div className="num text-[32px] font-medium leading-none">{temp !== undefined ? temp.toFixed(1) : "--.-"}</div>
              <div className="mt-2 text-[13px] text-secondary">Temperature °C</div>
            </div>
            <div className="text-right">
              <div className="num text-[32px] font-medium leading-none">{hum !== undefined ? hum.toFixed(0) : "--"}</div>
              <div className="mt-2 text-[13px] text-secondary">Humidity %RH</div>
            </div>
          </div>
          <div className="min-h-0 flex-1">
            <TelemetryChart history={status && !dhtWarning ? history : []} empty={status ? dhtWarning || "DHT11 not found" : ""} />
          </div>
        </section>
      </div>
    </div>
  );
}
