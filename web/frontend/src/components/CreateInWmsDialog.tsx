import { useEffect, useState } from "react";
import { createInWms, previewCreateInWms } from "../api";
import type { Sku, WmsPlan } from "../types";
import { Button, Dialog, Field, Notice, TextInput } from "./ui";

type Props = {
  sku: Sku;
  onClose: () => void;
  onCreated: (sku: Sku, entityId: number) => void;
};

export function WmsBadges({ sku }: { sku: Sku }) {
  if (!sku.wms_entity_id) return null;
  return (
    <span className="inline-flex flex-wrap items-center gap-2 text-[13px]">
      <span className="text-ink">{"In WMS (#" + sku.wms_entity_id + ")"}</span>
      {sku.in_asm_list ? <span className="text-secondary">In ASM list</span> : null}
    </span>
  );
}

export function CreateInWmsDialog({ sku, onClose, onCreated }: Props) {
  const [code, setCode] = useState(sku.asm_sku || "");
  const [description, setDescription] = useState(sku.asm_description || sku.name);
  const [category, setCategory] = useState("1");
  const [plan, setPlan] = useState<WmsPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let stale = false;
    const id = window.setTimeout(() => {
      previewCreateInWms(sku.id, { wms_sku: code, description, category_id: category })
        .then((next) => {
          if (stale) return;
          setPlan(next);
          setError(null);
        })
        .catch((err: unknown) => {
          if (stale) return;
          setPlan(null);
          setError(err instanceof Error ? err.message : "Could not check the product");
        });
    }, 250);
    return () => {
      stale = true;
      window.clearTimeout(id);
    };
  }, [sku.id, code, description, category]);

  async function onConfirm() {
    setBusy(true);
    setError(null);
    try {
      const done = await createInWms(sku.id, { wms_sku: code, description, category_id: category });
      onCreated(done.sku, done.entity_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "The WMS did not accept the product");
      setBusy(false);
    }
  }

  const ready = plan !== null && !plan.blocked;
  return (
    <Dialog
      title="Create in WMS"
      onClose={onClose}
      actions={
        <>
          <Button type="button" tone="quiet" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" onClick={onConfirm} disabled={busy || !ready}>
            Create in WMS
          </Button>
        </>
      }
    >
      <p className="text-secondary">
        {"Adds " + sku.sku + " to the WMS with barcode "}
        <span className="num text-ink">{sku.barcode}</span>
        {"."}
      </p>
      <Field label="WMS SKU code" hint="Also used as the material number">
        <TextInput className="num" value={code} onChange={(event) => setCode(event.target.value)} />
      </Field>
      <Field label="Description">
        <TextInput value={description} onChange={(event) => setDescription(event.target.value)} />
      </Field>
      <Field label="Category id" hint="1 is Processed Food">
        <TextInput className="num" value={category} onChange={(event) => setCategory(event.target.value)} inputMode="numeric" />
      </Field>
      {plan ? (
        <p className="text-[13px] text-secondary">
          {"Unit " + plan.fields.uom + (plan.master.checked ? ". Checked against the WMS barcode list (" + plan.master.count + " entries)." : ".")}
        </p>
      ) : null}
      {plan?.warnings.map((warning) => (
        <p key={warning} className="text-[13px] text-secondary">
          {warning}
        </p>
      ))}
      {plan ? <p className="text-[13px] text-muted">{plan.note}</p> : error ? null : <p className="text-[13px] text-muted">Checking</p>}
      {plan?.blocked ? <Notice tone="err">{plan.blocked}</Notice> : null}
      {error ? <Notice tone="err">{error}</Notice> : null}
    </Dialog>
  );
}
