import { Cable, Cpu, Crosshair, Database, Video } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { getStatus, setRunMode } from "../api";
import type { Status } from "../types";

const NAV = [
  { to: "/", label: "Station", icon: Video, end: true },
  { to: "/capture", label: "Capture & train", icon: Crosshair, end: false },
  { to: "/skus", label: "SKU database", icon: Database, end: false },
  { to: "/inference", label: "Inference", icon: Cpu, end: false },
  { to: "/connect", label: "Connect", icon: Cable, end: false },
];

function clock(date: Date) {
  return date.toLocaleTimeString("en-GB", { hour12: false });
}

export function Shell() {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => new Date());

  useEffect(() => {
    let stop = false;
    async function tick() {
      try {
        const next = await getStatus();
        if (!stop) {
          setStatus(next);
          setError(null);
        }
      } catch (err) {
        if (!stop) setError(err instanceof Error ? err.message : "Station API is not responding");
      }
    }
    tick();
    const poll = window.setInterval(tick, 2000);
    const clockId = window.setInterval(() => setNow(new Date()), 1000);
    return () => {
      stop = true;
      window.clearInterval(poll);
      window.clearInterval(clockId);
    };
  }, []);

  async function changeRun(mode: "demo" | "live") {
    await setRunMode(mode);
    const next = await getStatus();
    setStatus(next);
  }

  const armed = status?.station_mode === "responder";
  const dot = status?.pi_error && !status.simulated ? "#e5484d" : armed ? "#4cc38a" : "#e5a93c";
  const modeLabel = status?.pi_error && !status.simulated ? "Pi unreachable" : armed ? "Responder armed" : "UI mode";
  const temp = status?.telemetry ? status.telemetry.temp_c.toFixed(1) : "--.-";
  const hum = status?.telemetry ? status.telemetry.humidity.toFixed(0) : "--";

  return (
    <div className="flex min-h-screen flex-col bg-page text-ink md:h-screen md:min-h-0 md:flex-row">
      <aside className="flex w-full shrink-0 flex-col border-b border-[rgba(237,237,237,0.08)] bg-sidebar md:h-screen md:w-[240px] md:border-b-0 md:border-r">
        <div className="px-4 pb-3 pt-5">
          <div className="text-[15px] font-medium">UTM station</div>
          <div className="num mt-1 text-[12px] text-muted">
            {status ? `${status.pi_host}:${status.pi_port}` : "10.20.21.18:8090"}
          </div>
        </div>
        <nav className="flex flex-wrap gap-1 px-3 pb-3 md:flex-1 md:flex-col md:flex-nowrap md:pb-0">
          {NAV.map((item) => {
            const Icon = item.icon;
            return (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.end}
                className={({ isActive }) =>
                  `press flex h-9 shrink-0 items-center gap-2 rounded-[8px] px-3 text-[14px] ${
                    isActive ? "bg-raised text-ink" : "text-secondary hover:text-ink"
                  }`
                }
              >
                <Icon size={16} strokeWidth={1.5} />
                {item.label}
              </NavLink>
            );
          })}
        </nav>
        <div className="px-3 pb-4 md:mt-auto">
          <div className="mb-2 px-1 text-[12px] text-muted">Operation</div>
          <div className="grid grid-cols-2 gap-1 rounded-[8px] bg-page p-1">
            <button
              type="button"
              className={`press h-8 rounded-[4px] text-[13px] ${status?.run_mode !== "live" ? "bg-raised text-ink" : "text-secondary"}`}
              onClick={() => changeRun("demo")}
            >
              Demo
            </button>
            <button
              type="button"
              className={`press h-8 rounded-[4px] text-[13px] ${status?.run_mode === "live" ? "bg-raised text-ink" : "text-secondary"}`}
              onClick={() => changeRun("live")}
            >
              Live
            </button>
          </div>
        </div>
      </aside>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-4 border-b border-[rgba(237,237,237,0.08)] px-4 md:px-6">
          <span className="live-dot h-2 w-2 shrink-0 rounded-full" style={{ background: dot }} />
          <span className="shrink-0">{modeLabel}</span>
          <span className="num hidden text-secondary sm:inline">
            {temp} °C
          </span>
          <span className="num hidden text-secondary sm:inline">{hum} %RH</span>
          <span className="ml-auto flex items-center gap-3">
            <span className="num text-muted">{clock(now)}</span>
            {status?.simulated ? (
              <span className="rounded-[8px] border border-[rgba(237,237,237,0.08)] bg-raised px-2.5 py-1 text-[13px] text-secondary">
                Demo simulation
              </span>
            ) : (
              <span className="num text-secondary">Live</span>
            )}
          </span>
        </header>
        {error ? (
          <div role="alert" className="border-b border-[rgba(237,237,237,0.08)] px-6 py-2 text-[13px] text-secondary">
            {error}
          </div>
        ) : null}
        <main className="p-4 md:min-h-0 md:flex-1 md:overflow-auto md:p-6">
          <Outlet context={{ status, refresh: async () => setStatus(await getStatus()) }} />
        </main>
      </div>
    </div>
  );
}

export type OutletContext = { status: Status | null; refresh: () => Promise<void> };
