import { useState } from "react";
import { blinkLamps, lampsOff, setLamps } from "../api";
import type { Stacklight as Lamps } from "../types";
import { Button, Switch } from "./ui";

const LAMPS: { key: keyof Lamps; label: string; color: string }[] = [
  { key: "red", label: "Red", color: "#e5484d" },
  { key: "amber", label: "Amber", color: "#e5a93c" },
  { key: "green", label: "Green", color: "#4cc38a" },
];

export function StacklightPanel({
  lamps,
  mode,
  onChanged,
  disabled = false,
  warning = null,
}: {
  lamps: Lamps;
  mode: "ui" | "responder";
  onChanged: () => Promise<void>;
  disabled?: boolean;
  warning?: string | null;
}) {
  const [flash, setFlash] = useState(false);
  const [pending, setPending] = useState(false);

  async function toggle(key: "red" | "amber" | "green" | "buzzer", next: boolean) {
    setPending(true);
    try {
      await setLamps({ [key]: next });
      await onChanged();
    } finally {
      setPending(false);
    }
  }

  async function blink() {
    setFlash(true);
    window.setTimeout(() => setFlash(false), 2200);
    await blinkLamps();
    await onChanged();
  }

  async function allOff() {
    setPending(true);
    try {
      await lampsOff();
      await onChanged();
    } finally {
      setPending(false);
    }
  }

  return (
    <section className="panel p-4">
      <div className="mb-4 flex items-baseline justify-between gap-3">
        <h2 className="font-medium">Stacklight</h2>
        <span className="text-[13px] text-secondary">{warning ? "Unavailable" : mode === "responder" ? "Armed" : "Idle"}</span>
      </div>
      {warning ? <p className="mb-4 text-[13px] text-secondary">{warning}</p> : null}
      <div className="flex gap-5">
        <div className="flex w-16 shrink-0 flex-col items-center">
          <div className="flex w-full flex-col items-center gap-2 rounded-[16px] border border-[rgba(237,237,237,0.08)] bg-sidebar px-2 py-3">
            <div className="h-2 w-8 rounded-[4px] bg-raised" />
            {LAMPS.map((lamp) => {
              const on = Boolean(lamps[lamp.key]);
              return (
                <div
                  key={lamp.key}
                  className={`h-9 w-9 rounded-full border border-[rgba(237,237,237,0.08)] ${flash ? "lamp-flash" : ""}`}
                  style={{ background: on ? lamp.color : "#232325" }}
                />
              );
            })}
            <div
              className={`flex h-8 w-9 flex-col items-center justify-center gap-[3px] rounded-[8px] border border-[rgba(237,237,237,0.08)] ${flash ? "lamp-flash" : ""}`}
              style={{ background: lamps.buzzer ? "#232325" : "#19191b" }}
            >
              {[0, 1, 2].map((line) => (
                <span
                  key={line}
                  className="block h-px w-5"
                  style={{ background: lamps.buzzer ? "#ededed" : "rgba(237,237,237,0.2)" }}
                />
              ))}
            </div>
          </div>
          <div className="mt-2 h-3 w-2 rounded-b-[4px] bg-raised" />
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          {LAMPS.map((lamp) => (
            <div key={lamp.key} className="flex items-center justify-between gap-3">
              <span className="text-secondary">{lamp.label}</span>
              <Switch
                on={Boolean(lamps[lamp.key])}
                label={`${lamp.label} lamp`}
                disabled={disabled}
                onChange={(next) => toggle(lamp.key as "red" | "amber" | "green", next)}
              />
            </div>
          ))}
          <div className="flex items-center justify-between gap-3">
            <span className="text-secondary">Buzzer</span>
            <Switch on={lamps.buzzer} label="Buzzer" disabled={disabled} onChange={(next) => toggle("buzzer", next)} />
          </div>
          <div className="mt-2 flex gap-2">
            <Button type="button" tone="quiet" onClick={blink} disabled={pending || disabled}>
              Blink
            </Button>
            <Button type="button" tone="quiet" onClick={allOff} disabled={pending || disabled}>
              All off
            </Button>
          </div>
        </div>
      </div>
    </section>
  );
}
