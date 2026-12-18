import { BookOpen, Boxes, Cable, Cpu, Crosshair, Database, ScrollText, Send, Video } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet, useLocation } from "react-router-dom";
import { GUIDE_SECTIONS, GuideLink } from "../pages/GuidePage";
import { getStatus } from "../api";
import type { Status } from "../types";
import logoMark from "../assets/smart-mfr-asm-logo.svg";

const NAV = [
  { to: "/connect", label: "Connect", icon: Cable, end: false },
  { to: "/station", label: "Station", icon: Video, end: false },
  { to: "/capture", label: "Capture & train", icon: Crosshair, end: false },
  { to: "/skus", label: "SKU database", icon: Database, end: false },
  { to: "/waves", label: "Waves", icon: Send, end: false },
  { to: "/models", label: "Models", icon: Boxes, end: false },
  { to: "/inference", label: "Inference", icon: Cpu, end: false },
  { to: "/mqtt", label: "MQTT log", icon: ScrollText, end: false },
  { to: "/guide", label: "Guide", icon: BookOpen, end: false },
];

function clock(date: Date) {
  return date.toLocaleTimeString("en-GB", { hour12: false });
}

export function Shell() {
  const [status, setStatus] = useState<Status | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [now, setNow] = useState(() => new Date());
  const location = useLocation();
  const guideSection = GUIDE_SECTIONS[location.pathname];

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

  const armed = status?.station_mode === "responder";
  const dot = status?.pi_error ? "#e5484d" : armed ? "#4cc38a" : "#e5a93c";
  const modeLabel = status?.pi_error ? status.pi_error : armed ? "Responder armed" : "UI mode";
  const temp = status?.telemetry ? status.telemetry.temp_c.toFixed(1) : "--.-";
  const hum = status?.telemetry ? status.telemetry.humidity.toFixed(0) : "--";

  return (
    <div className="flex min-h-screen flex-col bg-page text-ink md:h-screen md:min-h-0 md:flex-row">
      <aside className="flex w-full shrink-0 flex-col border-b border-[rgba(237,237,237,0.08)] bg-sidebar md:h-screen md:w-[240px] md:border-b-0 md:border-r">
        <div className="px-4 pb-3 pt-5">
          <div className="flex items-center gap-2">
            <img src={logoMark} alt="" aria-hidden="true" className="h-6 w-6 shrink-0" />
            <div className="text-[15px] font-medium">Smart Mfr Lab ASM App</div>
          </div>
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
      </aside>
      <div className="flex min-h-0 min-w-0 flex-1 flex-col">
        <header className="flex h-12 shrink-0 items-center gap-4 border-b border-[rgba(237,237,237,0.08)] px-4 md:px-6">
          <span className="live-dot h-2 w-2 shrink-0 rounded-full" style={{ background: dot }} />
          <span className="min-w-0 truncate" title={modeLabel}>
            {modeLabel}
          </span>
          <span className="num hidden text-secondary sm:inline">
            {temp} °C
          </span>
          <span className="num hidden text-secondary sm:inline">{hum} %RH</span>
          <Link to="/connect" className="ml-auto hidden min-w-0 items-center gap-3 text-[13px] text-secondary md:flex">
            <span
              className="h-2 w-2 shrink-0 rounded-full"
              style={{ background: status?.pi_online ? "#4cc38a" : "#e5484d" }}
            />
            <span>{status?.pi_online ? "Pi connected" : "Pi not connected"}</span>
            <span className="text-muted">
              {status?.config_sync?.state === "up_to_date"
                ? "Config up to date"
                : status?.config_sync?.state === "not_pushed"
                  ? "Not pushed"
                  : "Push state unknown"}
            </span>
          </Link>
          {guideSection ? <GuideLink section={guideSection} className="ml-auto md:ml-0" /> : null}
          <span className={"num text-muted " + (guideSection ? "" : "md:ml-0 ml-auto")}>{clock(now)}</span>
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
