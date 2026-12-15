import { useEffect, useRef, useState } from "react";
import { cancelTrain, trainStatus } from "../api";
import type { TrainStatus, WorkerModel } from "../types";
import { TrainDialog } from "./TrainDialog";
import { Button, Dialog, Notice } from "./ui";

const POLL_MS = 2000;

function clock(seconds: number) {
  const total = Math.max(0, Math.floor(seconds));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

type Props = {
  workerModels: WorkerModel[];
  workerError: string | null;
  onFinished: () => void;
};

export function TrainPanel({ workerModels, workerError, onFinished }: Props) {
  const [train, setTrain] = useState<TrainStatus | null>(null);
  const [fetchedAt, setFetchedAt] = useState(() => Date.now());
  const [now, setNow] = useState(() => Date.now());
  const [dialog, setDialog] = useState<"finetune" | "scratch" | null>(null);
  const [confirmCancel, setConfirmCancel] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const logRef = useRef<HTMLPreElement>(null);
  const stickToEnd = useRef(true);
  const lastStatus = useRef<string | null>(null);

  function accept(next: TrainStatus) {
    setTrain(next);
    setFetchedAt(Date.now());
    setNow(Date.now());
    if (lastStatus.current === "running" && next.status !== "running") onFinished();
    lastStatus.current = next.status;
  }

  useEffect(() => {
    trainStatus()
      .then(accept)
      .catch(() => undefined);
    // first read only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const running = train?.status === "running";

  useEffect(() => {
    if (!running) return;
    const poll = window.setInterval(() => {
      trainStatus()
        .then(accept)
        .catch(() => undefined);
    }, POLL_MS);
    const tick = window.setInterval(() => setNow(Date.now()), 1000);
    return () => {
      window.clearInterval(poll);
      window.clearInterval(tick);
    };
    // accept only closes over refs and setters
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [running]);

  useEffect(() => {
    const box = logRef.current;
    if (box && stickToEnd.current) box.scrollTop = box.scrollHeight;
  }, [train?.log]);

  async function onCancel() {
    setBusy(true);
    setError(null);
    try {
      accept(await cancelTrain());
      setConfirmCancel(false);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not cancel the training");
      setConfirmCancel(false);
    } finally {
      setBusy(false);
    }
  }

  const activeModel = workerModels.find((model) => model.active) ?? null;
  const skew = running ? Math.max(0, Math.round((now - fetchedAt) / 1000)) : 0;
  const elapsed = train?.elapsed_s != null ? train.elapsed_s + skew : null;
  const idle = train?.idle_s != null ? train.idle_s + skew : null;
  const label =
    train?.status === "running"
      ? "Training"
      : train?.status === "done"
        ? "Trained"
        : train?.status === "failed"
          ? "Failed"
          : train?.status === "cancelled"
            ? "Cancelled"
            : "";

  return (
    <section className="panel flex min-h-0 flex-col gap-4 p-4">
      <h2 className="font-medium">Training</h2>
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
        {running ? (
          <Button type="button" tone="quiet" onClick={() => setConfirmCancel(true)} disabled={busy}>
            Cancel training
          </Button>
        ) : null}
      </div>
      {!activeModel && !workerError ? <Notice tone="err">No active model. Set one on the Models page, or train from scratch.</Notice> : null}
      {workerError ? <Notice tone="err">{workerError}</Notice> : null}
      {error ? <Notice tone="err">{error}</Notice> : null}
      {train?.model_name ? (
        <p className="text-[13px] text-secondary">
          {label ? label + " " : ""}
          <span className="num text-ink">{train.model_name}</span>
          {train.base ? <span className="num text-muted">{" from " + train.base}</span> : null}
        </p>
      ) : null}
      {running ? (
        <p className="num text-[12px] text-secondary">
          {elapsed != null ? clock(elapsed) : ""}
          {train?.epoch && train.epochs ? ` · epoch ${train.epoch}/${train.epochs}` : train?.epochs ? ` · ${train.epochs} epochs, starting` : ""}
        </p>
      ) : null}
      {running && train?.worker_reachable === false ? <Notice tone="err">Worker not reachable, retrying</Notice> : null}
      {running && idle != null && idle >= 30 ? (
        <p className="text-[13px] text-secondary">
          No output for <span className="num">{clock(idle)}</span>.
          {train?.stall_after_s ? (
            <>
              {" "}
              The run is stopped after <span className="num">{clock(train.stall_after_s)}</span> without output.
            </>
          ) : null}
        </p>
      ) : null}
      {train?.status === "failed" && train.error ? <Notice tone="err">{train.error}</Notice> : null}
      {train?.backup ? (
        <p className="text-[13px] text-secondary">
          Backup kept as <span className="num text-ink">{train.backup}</span>
        </p>
      ) : null}
      <div className="h-1 overflow-hidden rounded-[4px] bg-raised">
        <div className="h-full bg-ink" style={{ width: `${Math.round((train?.progress ?? 0) * 100)}%`, transition: "width 150ms cubic-bezier(0.22, 1, 0.36, 1)" }} />
      </div>
      {train?.log ? (
        <pre
          ref={logRef}
          onScroll={(event) => {
            const box = event.currentTarget;
            stickToEnd.current = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
          }}
          aria-label="Training output"
          className="num h-64 overflow-auto whitespace-pre rounded-[8px] bg-sidebar p-3 text-[12px] leading-[1.5] text-secondary"
        >
          {train.log}
        </pre>
      ) : (
        <p className="text-[13px] text-muted">No training run yet</p>
      )}
      {dialog ? (
        <TrainDialog
          mode={dialog}
          onClose={() => setDialog(null)}
          onStarted={() => {
            setDialog(null);
            setError(null);
            lastStatus.current = "running";
            trainStatus()
              .then(accept)
              .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not read the training status"));
          }}
        />
      ) : null}
      {confirmCancel ? (
        <Dialog
          title="Cancel training"
          onClose={() => setConfirmCancel(false)}
          actions={
            <>
              <Button type="button" tone="quiet" onClick={() => setConfirmCancel(false)}>
                Keep training
              </Button>
              <Button type="button" onClick={onCancel} disabled={busy}>
                Cancel training
              </Button>
            </>
          }
        >
          <p className="text-secondary">This stops the run on the worker. Nothing is saved, and the current models stay as they are.</p>
        </Dialog>
      ) : null}
    </section>
  );
}
