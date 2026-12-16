import { useEffect, useState } from "react";
import { previewSyncNow, sendSyncNow } from "../api";
import type { SyncPlan, SyncRecord, SyncResult } from "../api";
import { Button, Dialog, Notice } from "./ui";

function when(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kuala_Lumpur",
    day: "2-digit",
    month: "short",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  }).format(date);
}

function History({ rows }: { rows: SyncRecord[] }) {
  if (rows.length === 0) return null;
  return (
    <div>
      <h3 className="mb-2 text-[13px] text-secondary">Earlier forced syncs</h3>
      <ul className="flex flex-col gap-1 text-[13px]">
        {rows.slice(0, 5).map((row) => (
          <li key={row.id} className="flex flex-wrap gap-x-3">
            <span className="num text-secondary">{when(row.sent_at)}</span>
            <span className="num">{row.barcode_count} barcodes</span>
            <span className={row.result === "accepted" ? "text-ink" : "text-secondary"}>{row.message}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

export function SyncNowDialog({ onClose }: { onClose: () => void }) {
  const [plan, setPlan] = useState<SyncPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [confirmRemovals, setConfirmRemovals] = useState(false);
  const [confirmCodes, setConfirmCodes] = useState(false);
  const [result, setResult] = useState<SyncResult | null>(null);

  useEffect(() => {
    previewSyncNow()
      .then(setPlan)
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not read the WMS"));
  }, []);

  async function onSend() {
    setBusy(true);
    setError(null);
    try {
      setResult(await sendSyncNow(confirmRemovals, confirmCodes));
    } catch (err) {
      setError(err instanceof Error ? err.message : "The sync was not sent");
    } finally {
      setBusy(false);
    }
  }

  const needsTick = Boolean(plan?.needs_removal_confirm);
  const needsCodeTick = Boolean(plan?.needs_code_change_confirm);
  const ready = plan !== null && !plan.blocked && (!needsTick || confirmRemovals) && (!needsCodeTick || confirmCodes) && !result;
  const changes = plan ? plan.counts.added + plan.counts.removed + plan.counts.changed : 0;

  return (
    <Dialog
      title="Push to ASM"
      onClose={onClose}
      actions={
        result ? (
          <Button type="button" onClick={onClose}>
            Close
          </Button>
        ) : (
          <>
            <Button type="button" tone="quiet" onClick={onClose}>
              Cancel
            </Button>
            <Button type="button" onClick={onSend} disabled={busy || !ready}>
              Send
            </Button>
          </>
        )
      }
    >
      {result ? (
        <>
          <Notice tone={result.ok ? "ok" : "err"}>{result.message}</Notice>
          <p className="text-[13px] text-secondary">
            <span className="num">{result.counts.wms}</span> barcodes sent.
          </p>
          <History rows={result.history} />
        </>
      ) : plan ? (
        <>
          <p className="text-ink">{plan.warning}</p>
          <p className="text-[13px] text-secondary">
            Push to ASM sends the WMS's own item list to the ASM, read live from the WMS. It does not send the app's product list.
          </p>
          <dl className="grid grid-cols-2 gap-x-4 gap-y-1 text-[13px]">
            <dt className="text-secondary">Barcodes in the WMS now</dt>
            <dd className="num">{plan.counts.wms}</dd>
            <dt className="text-secondary">In the latest WMS sync</dt>
            <dd className="num">{plan.counts.latest ?? "none logged"}</dd>
            <dt className="text-secondary">Added</dt>
            <dd className="num">{plan.counts.added}</dd>
            <dt className="text-secondary">Removed</dt>
            <dd className="num">{plan.counts.removed}</dd>
            <dt className="text-secondary">Changed</dt>
            <dd className="num">{plan.counts.changed}</dd>
          </dl>
          {changes > 0 ? (
            <div className="max-h-56 overflow-auto rounded-[8px] border border-[rgba(237,237,237,0.08)]">
              <table className="w-full border-collapse text-left text-[13px]">
                <tbody>
                  {plan.added.map((row) => (
                    <tr key={"a" + row.barcode} className="border-b border-[rgba(237,237,237,0.08)]">
                      <td className="px-3 py-2 text-secondary">Added</td>
                      <td className="num px-3 py-2">{row.barcode}</td>
                      <td className="num px-3 py-2">{row.sku || "code unknown"}</td>
                      <td className="px-3 py-2 text-secondary">{row.code_note || row.uom}</td>
                    </tr>
                  ))}
                  {plan.changed.map((row) => (
                    <tr key={"c" + row.barcode} className="border-b border-[rgba(237,237,237,0.08)]">
                      <td className="px-3 py-2 text-secondary">Changed</td>
                      <td className="num px-3 py-2">{row.barcode}</td>
                      <td className="num px-3 py-2">
                        {row.before.sku} {row.before.uom} → {row.after.sku} {row.after.uom}
                      </td>
                      <td className="num px-3 py-2" />
                    </tr>
                  ))}
                  {plan.removed.map((row) => (
                    <tr key={"r" + row.barcode} className="border-b border-[rgba(237,237,237,0.08)]">
                      <td className="px-3 py-2 text-secondary">Removed</td>
                      <td className="num px-3 py-2">{row.barcode}</td>
                      <td className="num px-3 py-2">{row.sku}</td>
                      <td className="num px-3 py-2">{row.uom}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="text-[13px] text-secondary">The WMS list matches the latest WMS sync.</p>
          )}
          {needsTick ? (
            <label className="flex items-start gap-2 text-[13px]">
              <input type="checkbox" className="mt-0.5" checked={confirmRemovals} onChange={(event) => setConfirmRemovals(event.target.checked)} />
              <span>
                Remove {plan.counts.removed} barcode{plan.counts.removed === 1 ? "" : "s"} from the ASM list
              </span>
            </label>
          ) : null}
          <p className="text-[13px] text-muted">The WMS keeps running its own full sync about every 30 minutes.</p>
          {needsCodeTick ? (
            <div className="flex flex-col gap-2">
              <p className="text-[13px] text-ink">
                {plan.code_changes.length} existing ASM code{plan.code_changes.length === 1 ? "" : "s"} would change:
              </p>
              <ul className="flex flex-col gap-1 text-[13px]">
                {plan.code_changes.map((row) => (
                  <li key={row.barcode} className="num">
                    {row.barcode}: {row.before.sku} → {row.after.sku}
                  </li>
                ))}
              </ul>
              <label className="flex items-start gap-2 text-[13px]">
                <input type="checkbox" className="mt-0.5" checked={confirmCodes} onChange={(event) => setConfirmCodes(event.target.checked)} />
                <span>Change these existing ASM codes</span>
              </label>
            </div>
          ) : null}
          {plan.code_rule ? <p className="text-[13px] text-secondary">{plan.code_rule.text}</p> : null}
          {plan.blocked ? <Notice tone="err">{plan.blocked}</Notice> : null}
          <History rows={plan.history} />
        </>
      ) : error ? null : (
        <p className="text-[13px] text-muted">Reading the WMS</p>
      )}
      {!result && error ? <Notice tone="err">{error}</Notice> : null}
    </Dialog>
  );
}
