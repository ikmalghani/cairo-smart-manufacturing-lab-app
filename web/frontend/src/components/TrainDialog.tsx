import { useEffect, useState } from "react";
import { startTrain, trainPlan } from "../api";
import type { TrainPlan } from "../types";
import { Button, Dialog, Field, Notice, TextInput } from "./ui";

type Props = {
  mode: "finetune" | "scratch";
  onClose: () => void;
  onStarted: () => void;
};

export function TrainDialog({ mode, onClose, onStarted }: Props) {
  const [name, setName] = useState(mode === "scratch" ? "app-trained" : "");
  const [plan, setPlan] = useState<TrainPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stale = false;
    const id = window.setTimeout(() => {
      trainPlan(mode, name.trim())
        .then((next) => {
          if (stale) return;
          setPlan(next);
          setError(null);
        })
        .catch((err: unknown) => {
          if (stale) return;
          setPlan(null);
          setError(err instanceof Error ? err.message : "Inference worker not found");
        });
    }, 250);
    return () => {
      stale = true;
      window.clearTimeout(id);
    };
  }, [mode, name]);

  async function onConfirm() {
    if (!plan) return;
    setBusy(true);
    setError(null);
    try {
      await startTrain(mode, plan.target);
      onStarted();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Training did not start");
      setBusy(false);
    }
  }

  const title = mode === "finetune" ? "Train the active model" : "Train from scratch";
  const ready = plan !== null && !plan.blocked;
  return (
    <Dialog
      title={title}
      onClose={onClose}
      actions={
        <>
          <Button type="button" tone="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" onClick={onConfirm} disabled={busy || !ready}>
            {mode === "finetune" ? "Train" : "Train from scratch"}
          </Button>
        </>
      }
    >
      {mode === "scratch" ? (
        <Field label="Model name" hint="Starts from yolov8n.pt. The finished model becomes the active model.">
          <TextInput className="num" value={name} onChange={(event) => setName(event.target.value)} aria-label="Model name" />
        </Field>
      ) : null}
      {mode === "finetune" && plan && plan.target_editable ? (
        <Field label="Save as" hint="The active model stays as it is">
          <TextInput className="num" value={name || plan.target} onChange={(event) => setName(event.target.value)} />
        </Field>
      ) : null}
      {plan ? <p className="text-secondary">{plan.confirm}</p> : error ? null : <p className="text-[13px] text-muted">Checking the worker</p>}
      {plan?.blocked ? <Notice tone="err">{plan.blocked}</Notice> : null}
      {error ? <Notice tone="err">{error}</Notice> : null}
    </Dialog>
  );
}
