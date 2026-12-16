import { ChevronLeft, ChevronRight, X } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type PointerEvent as ReactPointerEvent } from "react";
import { clearBBox, saveBBox } from "../api";
import type { Sample } from "../types";
import { Button, Notice } from "./ui";

type Point = { x: number; y: number };
type Box = [number, number, number, number];
type Drag =
  | { kind: "draw"; start: Point; moved: boolean }
  | { kind: "move"; start: Point; box0: Box }
  | { kind: "resize"; corner: number; box0: Box };

const MIN_SIZE = 0.01;
const CLICK_SLOP = 0.008;
const clamp = (value: number) => Math.min(1, Math.max(0, value));

function rectFrom(a: Point, b: Point): Box {
  return [Math.min(a.x, b.x), Math.min(a.y, b.y), Math.max(a.x, b.x), Math.max(a.y, b.y)];
}

function bigEnough(box: Box) {
  return box[2] - box[0] >= MIN_SIZE && box[3] - box[1] >= MIN_SIZE;
}

function sameBox(a: Box | null, b: number[] | null) {
  if (!a || !b) return a === null && b === null;
  return a.every((value, index) => Math.abs(value - b[index]) < 1e-6);
}

type Props = {
  samples: Sample[];
  sampleId: number;
  skuLabel: string;
  onSelect: (id: number) => void;
  onChange: (sample: Sample) => void;
  onDeleteFrame: (sample: Sample) => Promise<void>;
  onClose: () => void;
};

export function AnnotationEditor({ samples, sampleId, skuLabel, onSelect, onChange, onDeleteFrame, onClose }: Props) {
  const index = samples.findIndex((item) => item.id === sampleId);
  const sample = index >= 0 ? samples[index] : null;
  const [box, setBox] = useState<Box | null>(null);
  const [corner, setCorner] = useState<Point | null>(null);
  const [hover, setHover] = useState<Point | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saveState, setSaveState] = useState<"idle" | "saving" | "saved" | "failed">("idle");
  // The box as last stored on the server for the open frame, and edits waiting to be saved, per frame.
  const stored = useRef<Map<number, Box | null>>(new Map());
  const pending = useRef<Map<number, { box: Box | null; tries: number }>>(new Map());
  const timers = useRef<Map<number, number>>(new Map());
  const running = useRef<Map<number, Promise<void>>>(new Map());
  const currentId = useRef(sampleId);
  currentId.current = sampleId;
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  const stageRef = useRef<HTMLDivElement>(null);
  const drag = useRef<Drag | null>(null);


  const send = useCallback(async (id: number) => {
    const timer = timers.current.get(id);
    if (timer !== undefined) {
      window.clearTimeout(timer);
      timers.current.delete(id);
    }
    const earlier = running.current.get(id);
    if (earlier) await earlier;
    const job = pending.current.get(id);
    if (!job) return;
    pending.current.delete(id);
    const task = (async () => {
      if (currentId.current === id) setSaveState("saving");
      try {
        const result = job.box ? await saveBBox(id, job.box) : await clearBBox(id);
        stored.current.set(id, job.box);
        onChangeRef.current(result);
        if (currentId.current === id && !pending.current.has(id)) setSaveState("saved");
      } catch {
        // Keep the newest edit: if another edit arrived meanwhile, it wins.
        if (!pending.current.has(id)) pending.current.set(id, { box: job.box, tries: job.tries + 1 });
        if (currentId.current === id) setSaveState("failed");
        const retry = window.setTimeout(() => void send(id), Math.min(10000, 1500 * (job.tries + 1)));
        timers.current.set(id, retry);
      }
    })();
    running.current.set(id, task);
    await task;
    running.current.delete(id);
  }, []);

  const schedule = useCallback(
    (id: number, next: Box | null, delay = 400) => {
      pending.current.set(id, { box: next, tries: 0 });
      const timer = timers.current.get(id);
      if (timer !== undefined) window.clearTimeout(timer);
      setSaveState("saving");
      timers.current.set(id, window.setTimeout(() => void send(id), delay));
    },
    [send],
  );

  const flushAll = useCallback(async () => {
    for (const id of Array.from(pending.current.keys())) await send(id);
    for (const task of Array.from(running.current.values())) await task;
  }, [send]);

  // Load the stored box when another frame opens. Later server updates for the same frame do not reset local edits.
  useEffect(() => {
    const initial = sample?.bbox ? (sample.bbox.slice(0, 4) as Box) : null;
    if (!stored.current.has(sampleId)) stored.current.set(sampleId, initial);
    const waiting = pending.current.get(sampleId);
    setBox(waiting ? waiting.box : stored.current.get(sampleId) ?? initial);
    setCorner(null);
    setHover(null);
    setError(null);
    setSaveState(waiting ? "saving" : "idle");
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sampleId]);

  // Save pending edits if the page is closed or reloaded.
  useEffect(() => {
    const onHide = () => {
      void flushAll();
    };
    window.addEventListener("pagehide", onHide);
    return () => {
      window.removeEventListener("pagehide", onHide);
      void flushAll();
    };
  }, [flushAll]);

  const leave = useCallback(
    (action: () => void) => {
      void flushAll().finally(action);
    },
    [flushAll],
  );

  const go = useCallback(
    (step: number) => {
      const next = samples[index + step];
      if (next) leave(() => onSelect(next.id));
    },
    [samples, index, leave, onSelect],
  );

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") leave(onClose);
      else if (event.key === "ArrowLeft") go(-1);
      else if (event.key === "ArrowRight") go(1);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [go, leave, onClose]);

  function pointOf(event: ReactPointerEvent): Point {
    const rect = stageRef.current!.getBoundingClientRect();
    return { x: clamp((event.clientX - rect.left) / rect.width), y: clamp((event.clientY - rect.top) / rect.height) };
  }

  function begin(event: ReactPointerEvent, next: Drag) {
    drag.current = next;
    stageRef.current?.setPointerCapture(event.pointerId);
  }

  function onStageDown(event: ReactPointerEvent) {
    if (drag.current || !sample) return;
    begin(event, { kind: "draw", start: pointOf(event), moved: false });
  }

  function onMove(event: ReactPointerEvent) {
    const point = pointOf(event);
    const current = drag.current;
    if (!current) {
      if (corner) setHover(point);
      return;
    }
    if (current.kind === "draw") {
      if (!current.moved && Math.hypot(point.x - current.start.x, point.y - current.start.y) < CLICK_SLOP) return;
      current.moved = true;
      setCorner(null);
      setBox(rectFrom(current.start, point));
    } else if (current.kind === "move") {
      const [x1, y1, x2, y2] = current.box0;
      const dx = Math.min(1 - x2, Math.max(-x1, point.x - current.start.x));
      const dy = Math.min(1 - y2, Math.max(-y1, point.y - current.start.y));
      setBox([x1 + dx, y1 + dy, x2 + dx, y2 + dy]);
    } else {
      const [x1, y1, x2, y2] = current.box0;
      const fixed: Point = { x: current.corner === 0 || current.corner === 3 ? x2 : x1, y: current.corner === 0 || current.corner === 1 ? y2 : y1 };
      setBox(rectFrom(fixed, point));
    }
  }

  function onUp(event: ReactPointerEvent) {
    const current = drag.current;
    drag.current = null;
    if (stageRef.current?.hasPointerCapture(event.pointerId)) stageRef.current.releasePointerCapture(event.pointerId);
    if (!current) return;
    if (current.kind === "draw" && !current.moved) {
      // two-corner click: the first click sets a corner, the second finishes the box
      if (!corner) {
        setCorner(current.start);
      } else {
        const next = rectFrom(corner, pointOf(event));
        setCorner(null);
        setHover(null);
        if (bigEnough(next)) setBox(next);
      }
    }
    if (current.kind !== "draw" || current.moved || corner) {
      window.setTimeout(() => commitEdit(), 0);
    }
  }

  function commitEdit() {
    setBox((value) => {
      const id = currentId.current;
      let next = value;
      if (next && !bigEnough(next)) next = stored.current.get(id) ?? null;
      const before = pending.current.has(id) ? pending.current.get(id)!.box : stored.current.get(id) ?? null;
      if (!sameBox(next, before) && (next || before)) schedule(id, next);
      return next;
    });
  }

  function onDeleteBox() {
    if (!sample) return;
    setError(null);
    setCorner(null);
    setHover(null);
    setBox(null);
    const id = sample.id;
    const timer = timers.current.get(id);
    if (timer !== undefined) window.clearTimeout(timer);
    pending.current.delete(id);
    if ((stored.current.get(id) ?? null) === null && !running.current.has(id)) {
      setSaveState("idle");
      return;
    }
    schedule(id, null, 0);
  }

  async function onDeleteThisFrame() {
    if (!sample) return;
    const id = sample.id;
    const timer = timers.current.get(id);
    if (timer !== undefined) window.clearTimeout(timer);
    pending.current.delete(id);
    setBusy(true);
    try {
      await onDeleteFrame(sample);
      const next = samples[index + 1] ?? samples[index - 1];
      if (next) onSelect(next.id);
      else onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the frame");
    } finally {
      setBusy(false);
    }
  }

  if (!sample) return null;
  const shown: Box | null = corner && hover ? rectFrom(corner, hover) : box;
  const handles: Point[] = box
    ? [
        { x: box[0], y: box[1] },
        { x: box[2], y: box[1] },
        { x: box[2], y: box[3] },
        { x: box[0], y: box[3] },
      ]
    : [];

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(10,10,11,0.8)] p-4" onMouseDown={() => leave(onClose)}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Annotate frame"
        className="panel flex max-h-[94vh] w-full max-w-5xl flex-col gap-3 p-4"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <div className="flex items-center justify-between gap-3">
          <div className="min-w-0">
            <h2 className="font-medium">Mark the product</h2>
            <p className="num text-[12px] text-muted">
              {skuLabel} · frame {index + 1} of {samples.length}
            </p>
          </div>
          <div className="flex items-center gap-1">
            <button type="button" className="press flex h-9 w-9 items-center justify-center rounded-[8px] text-secondary hover:text-ink disabled:opacity-40" aria-label="Previous frame" onClick={() => go(-1)} disabled={index <= 0}>
              <ChevronLeft size={18} strokeWidth={1.5} />
            </button>
            <button type="button" className="press flex h-9 w-9 items-center justify-center rounded-[8px] text-secondary hover:text-ink disabled:opacity-40" aria-label="Next frame" onClick={() => go(1)} disabled={index >= samples.length - 1}>
              <ChevronRight size={18} strokeWidth={1.5} />
            </button>
            <button type="button" className="press flex h-9 w-9 items-center justify-center rounded-[8px] text-secondary hover:text-ink" aria-label="Close" onClick={() => leave(onClose)}>
              <X size={18} strokeWidth={1.5} />
            </button>
          </div>
        </div>
        <div className="flex min-h-0 flex-1 items-center justify-center overflow-hidden rounded-[8px] bg-sidebar">
          <div
            ref={stageRef}
            className="relative inline-block max-w-full cursor-crosshair select-none"
            style={{ touchAction: "none" }}
            onPointerDown={onStageDown}
            onPointerMove={onMove}
            onPointerUp={onUp}
            onPointerCancel={onUp}
          >
            <img src={sample.image_url} alt="Captured frame" draggable={false} className="block max-h-[68vh] max-w-full" />
            {shown ? (
              <div
                className="absolute border border-signal bg-[rgba(56,189,248,0.1)]"
                style={{
                  left: `${shown[0] * 100}%`,
                  top: `${shown[1] * 100}%`,
                  width: `${(shown[2] - shown[0]) * 100}%`,
                  height: `${(shown[3] - shown[1]) * 100}%`,
                  cursor: box && !corner ? "move" : "crosshair",
                }}
                onPointerDown={(event) => {
                  if (!box || corner) return;
                  begin(event, { kind: "move", start: pointOf(event), box0: box });
                }}
              />
            ) : null}
            {corner && !hover ? (
              <div className="pointer-events-none absolute h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-[2px] bg-signal" style={{ left: `${corner.x * 100}%`, top: `${corner.y * 100}%` }} />
            ) : null}
            {!corner
              ? handles.map((handle, handleIndex) => (
                  <div
                    key={handleIndex}
                    className="absolute flex h-6 w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center"
                    style={{ left: `${handle.x * 100}%`, top: `${handle.y * 100}%`, cursor: handleIndex % 2 === 0 ? "nwse-resize" : "nesw-resize" }}
                    onPointerDown={(event) => {
                      if (!box) return;
                      event.stopPropagation();
                      begin(event, { kind: "resize", corner: handleIndex, box0: box });
                    }}
                  >
                    <span className="pointer-events-none block h-3 w-3 rounded-[2px] border border-signal bg-page" />
                  </div>
                ))
              : null}
          </div>
        </div>
        <p className="text-[13px] text-secondary">
          Boxes save automatically. Drag to draw the box, or click two opposite corners. Click a box to select it, drag it to move it, and drag a corner handle to resize it.
        </p>
        {error ? <Notice tone="err">{error}</Notice> : null}
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" tone="quiet" onClick={onDeleteBox} disabled={busy || (!box && !sample.bbox)}>
            Delete box
          </Button>
          <Button type="button" tone="quiet" onClick={onDeleteThisFrame} disabled={busy}>
            Delete frame
          </Button>
          <span className="ml-auto inline-flex items-center gap-2 text-[12px] text-muted" aria-live="polite">
            {saveState === "saving"
              ? "Saving…"
              : saveState === "failed"
                ? "Couldn't save, retrying"
                : saveState === "saved"
                  ? "Saved"
                  : sample.bbox
                    ? "Saved"
                    : "No box yet"}
            {saveState === "failed" ? (
              <button type="button" className="press underline hover:text-ink" onClick={() => void send(sample.id)}>
                Retry
              </button>
            ) : null}
          </span>
        </div>
      </div>
    </div>
  );
}
