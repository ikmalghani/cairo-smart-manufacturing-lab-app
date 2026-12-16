import { useState } from "react";
import { deleteSku, deleteSkuInWms } from "../api";
import type { Sku } from "../types";
import type { WmsStatusRow } from "../api";
import { Button, Dialog, Notice } from "./ui";

export function DeleteDialog({
  sku,
  status,
  onClose,
  onDone,
}: {
  sku: Sku;
  status: WmsStatusRow | undefined;
  onClose: () => void;
  onDone: (text: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const entityId = status?.state === "in_wms" ? status.wms_entity_id : null;
  const shared = status?.shared_with || [];

  async function appOnly() {
    setBusy(true);
    setError(null);
    try {
      await deleteSku(sku.id);
      onDone(sku.sku + " deleted in the app");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not delete the product");
      setBusy(false);
    }
  }

  async function appAndWms() {
    if (!entityId) return;
    setBusy(true);
    setError(null);
    try {
      const done = await deleteSkuInWms(sku.id, entityId);
      onDone(
        done.was_already_deleted
          ? sku.sku + " deleted in the app. It was already gone in the WMS (#" + entityId + ")."
          : sku.sku + " deleted in the app and in the WMS (#" + entityId + ")",
      );
    } catch (err) {
      setError((err instanceof Error ? err.message : "The WMS did not delete the item") + " The app row was kept.");
      setBusy(false);
    }
  }

  return (
    <Dialog
      title={"Delete " + sku.sku}
      onClose={onClose}
      actions={
        <>
          <Button type="button" tone="quiet" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button type="button" tone="quiet" onClick={appOnly} disabled={busy}>
            Delete in app only
          </Button>
          {entityId ? (
            <Button type="button" onClick={appAndWms} disabled={busy}>
              Delete in app and WMS
            </Button>
          ) : null}
        </>
      }
    >
      <div className="flex flex-col gap-2 text-[13px] text-secondary">
        <p>
          {entityId
            ? "This product is in the WMS (#" + entityId + ")" + (status?.wms_name ? ": " + status.wms_name : "") + ". Delete it in the app only, or in the app and the WMS."
            : "This product is not linked to a WMS item, so it can only be deleted in the app."}
        </p>
        {entityId && shared.length ? (
          <p>
            Other app rows share barcode <span className="num">{sku.barcode}</span> and point to the same WMS item: {shared.join(", ")}.
          </p>
        ) : null}
        <p>The ASM keeps it until the next WMS sync or Push to ASM.</p>
        {error ? <Notice tone="err">{error}</Notice> : null}
      </div>
    </Dialog>
  );
}
