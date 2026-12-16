import { useEffect, useState } from "react";
import { previewUpdateInWms, updateInWms } from "../api";
import type { UpdateInWmsPlan } from "../api";
import type { Sku } from "../types";
import { Button, Dialog, Notice } from "./ui";

export function UpdateInWmsDialog({
  sku,
  onClose,
  onUpdated,
}: {
  sku: Sku;
  onClose: () => void;
  onUpdated: (text: string) => void;
}) {
  const [plan, setPlan] = useState<UpdateInWmsPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stale = false;
    previewUpdateInWms(sku.id)
      .then((next) => {
        if (!stale) setPlan(next);
      })
      .catch((err: unknown) => {
        if (!stale) setError(err instanceof Error ? err.message : "Could not read the WMS");
      });
    return () => {
      stale = true;
    };
  }, [sku.id]);

  async function onConfirm() {
    setBusy(true);
    setError(null);
    try {
      const done = await updateInWms(sku.id);
      onUpdated(sku.sku + " updated in the WMS (#" + done.entity_id + "). " + done.note);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The WMS did not accept the update");
      setBusy(false);
    }
  }

  const ready = plan !== null && !plan.blocked && plan.changes.length > 0;
  return (
    <Dialog
      title={"Update " + sku.sku + " in WMS"}
      onClose={onClose}
      actions={
        <>
          <Button type="button" tone="quiet" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="button" onClick={onConfirm} disabled={busy || !ready}>
            Update in WMS
          </Button>
        </>
      }
    >
      <div className="flex flex-col gap-2 text-[13px] text-secondary">
        {!plan && !error ? <p>Reading the WMS…</p> : null}
        {plan?.material ? (
          <p className="text-ink">
            WMS material <span className="num">#{plan.material.entity_id}</span>, material number{" "}
            <span className="num">{plan.material.material_number}</span>
          </p>
        ) : null}
        {plan?.changes.length ? (
          <ul>
            {plan.changes.map((change) => (
              <li key={change.field}>
                {change.field}: <span className="num text-secondary">{change.current || "empty"}</span>
                <span className="px-1 text-muted">→</span>
                <span className="num text-ink">{change.new}</span>
              </li>
            ))}
          </ul>
        ) : null}
        {plan?.shared_with?.length ? <p>Other app rows share barcode {sku.barcode}: {plan.shared_with.join(", ")}.</p> : null}
        {plan?.blocked ? <Notice tone="err">{plan.blocked}</Notice> : null}
        {error ? <Notice tone="err">{error}</Notice> : null}
        <p>Only the barcode is changed. The ASM receives it at the next WMS sync or when you press Push to ASM.</p>
      </div>
    </Dialog>
  );
}
