import { useEffect, useRef, useState } from "react";
import { Link2 } from "lucide-react";
import { Link, useOutletContext } from "react-router-dom";
import {
  ApiError,
  applyWmsMatch,
  createSku,
  exportSkus,
  importSkus,
  getAsmCode,
  getWmsStatus,
  listSkus,
  previewWmsMatch,
  updateSku,
} from "../api";
import { CreateInWmsDialog, WmsBadges } from "../components/CreateInWmsDialog";
import { DeleteDialog } from "../components/DeleteDialog";
import { UpdateInWmsDialog } from "../components/UpdateInWmsDialog";
import { SyncNowDialog } from "../components/SyncNowDialog";
import type { OutletContext } from "../components/Shell";
import { Button, Field, Notice, SelectInput, TextInput } from "../components/ui";
import type { Sku, WmsMatchPreview } from "../types";
import type { WmsStatus, WmsStatusRow } from "../api";

function klStamp(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kuala_Lumpur",
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

function FromTo({ from, to, changed, mono = false }: { from: string; to: string; changed: boolean; mono?: boolean }) {
  const cls = mono ? "num" : "";
  if (!changed) return <span className={`${cls} text-secondary`}>{from || "—"}</span>;
  return (
    <span className={cls}>
      <span className="text-secondary">{from || "—"}</span>
      <span className="px-1 text-muted">→</span>
      <span>{to || "—"}</span>
    </span>
  );
}

function WmsCell({
  row,
  status,
  loaded,
  onCreate,
  onPull,
  onPush,
  onUpdate,
}: {
  row: Sku;
  status: WmsStatusRow | undefined;
  loaded: boolean;
  onCreate: () => void;
  onPull?: () => void;
  onPush?: () => void;
  onUpdate: () => void;
}) {
  const quiet = "text-[13px] text-muted";
  if (!row.barcode) return <span className={quiet}>No barcode</span>;
  if (!loaded) return <span className={quiet}>Checking WMS</span>;
  if (status && status.group && status.group !== "no_barcode" && (status.state === "in_wms" || status.state === "missing" || status.state === "not_checked")) {
    const parts: string[] = [];
    if (status.state === "in_wms") parts.push(status.wms_entity_id ? "In WMS (#" + status.wms_entity_id + ")" : "In WMS");
    else if (status.state === "missing") parts.push("Not in WMS");
    else parts.push("WMS not checked");
    parts.push(status.in_asm_list ? "In ASM list" : "Not in ASM list");
    const fixes = status.fixes || [];
    return (
      <span className="flex flex-col gap-0.5 text-[13px]">
        <span className={status.state === "in_wms" ? "text-ink" : "text-secondary"}>{parts.join(" · ")}</span>
        {(status.notes || []).map((note) => (
          <span key={note} className="text-secondary">
            {note}
          </span>
        ))}
        <span className="inline-flex flex-wrap gap-3">
          {status.update_in_wms ? (
            <button type="button" className="press text-secondary hover:text-ink" onClick={onUpdate}>
              Update in WMS
            </button>
          ) : null}
          {fixes.includes("create") && status.state === "missing" && !status.material_match ? (
            <button type="button" className="press text-secondary hover:text-ink" onClick={onCreate}>
              Create in WMS
            </button>
          ) : null}
          {fixes.includes("pull") && onPull ? (
            <button type="button" className="press text-secondary hover:text-ink" onClick={onPull}>
              Pull from WMS
            </button>
          ) : null}
          {fixes.includes("push") && onPush ? (
            <button type="button" className="press text-secondary hover:text-ink" onClick={onPush}>
              Push to ASM
            </button>
          ) : null}
        </span>
      </span>
    );
  }
  if (status?.state === "in_wms") {
    return (
      <span className="inline-flex flex-wrap items-center gap-2 text-[13px]">
        <span className="text-ink">{status.wms_entity_id ? "In WMS (#" + status.wms_entity_id + ")" : "In WMS"}</span>
        {status.in_asm_list ? <span className="text-secondary">In ASM list</span> : null}
      </span>
    );
  }
  if (status?.state === "missing" && status.update_in_wms) {
    return (
      <button type="button" className="press text-[13px] text-secondary hover:text-ink" onClick={onUpdate}>
        Update in WMS
      </button>
    );
  }
  if (status?.state === "missing" && status.material_match) {
    return <span className={quiet}>Not in WMS by barcode · material number matches #{status.material_match.material_id}</span>;
  }
  if (status?.state === "missing") {
    return (
      <button type="button" className="press text-[13px] text-secondary hover:text-ink" onClick={onCreate}>
        Create in WMS
      </button>
    );
  }
  if (row.wms_entity_id) return <WmsBadges sku={row} />;
  return <span className={quiet}>Not checked</span>;
}

const EMPTY = { sku: "", name: "", barcode: "", uom: "EA", asm_sku: "", asm_description: "" };

export function SkuPage() {
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<Sku[]>([]);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Sku | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [deleting, setDeleting] = useState(false);
  const [asmHint, setAsmHint] = useState("");
  const asmTyped = useRef(false);
  const asmAuto = useRef("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [wmsFor, setWmsFor] = useState<Sku | null>(null);
  const [updateFor, setUpdateFor] = useState<Sku | null>(null);
  const [syncNowOpen, setSyncNowOpen] = useState(false);
  const [wmsStatus, setWmsStatus] = useState<WmsStatus | null>(null);
  const [wmsStatusError, setWmsStatusError] = useState(false);

  const loadWmsStatus = (refresh = false) => {
    getWmsStatus(refresh)
      .then((data) => {
        setWmsStatus(data);
        setWmsStatusError(false);
      })
      .catch(() => setWmsStatusError(true));
  };

  useEffect(() => {
    loadWmsStatus();
    // status loads on its own so the table shows straight away
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);
  const [matchOpen, setMatchOpen] = useState(false);
  const [match, setMatch] = useState<WmsMatchPreview | null>(null);
  const [matchBusy, setMatchBusy] = useState(false);
  const [matchError, setMatchError] = useState<string | null>(null);
  const { status } = useOutletContext<OutletContext>();

  async function reload(q = query) {
    const data = await listSkus(q);
    setRows(data.skus);
  }

  useEffect(() => {
    const id = window.setTimeout(() => {
      reload(query).catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the catalog"));
    }, 180);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [query]);

  function openNew() {
    setEditing(null);
    setForm(EMPTY);
    asmTyped.current = false;
    asmAuto.current = "";
    setAsmHint("");
    setOpen(true);
  }

  function openEdit(row: Sku) {
    setEditing(row);
    setForm({
      sku: row.sku,
      name: row.name,
      barcode: row.barcode,
      uom: row.uom,
      asm_sku: row.asm_sku || "",
      asm_description: row.asm_description || "",
    });
    asmTyped.current = Boolean(row.asm_sku);
    asmAuto.current = "";
    setAsmHint("");
    setOpen(true);
  }

  // Suggest the ASM SKU from the barcode unless the user typed one.
  useEffect(() => {
    if (!open) return;
    const barcode = form.barcode.trim();
    if (!barcode) {
      setAsmHint("");
      return;
    }
    let stale = false;
    const id = window.setTimeout(() => {
      getAsmCode(barcode)
        .then((suggestion) => {
          if (stale) return;
          setAsmHint(suggestion.hint);
          if (asmTyped.current) return;
          setForm((current) => {
            if (current.barcode.trim() !== barcode) return current;
            if (current.asm_sku && current.asm_sku !== asmAuto.current) return current;
            asmAuto.current = suggestion.asm_sku;
            return { ...current, asm_sku: suggestion.asm_sku };
          });
        })
        .catch(() => {
          if (!stale) setAsmHint("");
        });
    }, 300);
    return () => {
      stale = true;
      window.clearTimeout(id);
    };
  }, [open, form.barcode]);

  async function onSave() {
    setError(null);
    try {
      if (editing) await updateSku(editing.id, form);
      else await createSku(form);
      setOpen(false);
      await reload();
      setNotice(editing ? "Product updated" : "Product added");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the product");
    }
  }

  async function onExport() {
    const data = await exportSkus();
    const blob = new Blob([JSON.stringify(data.skus, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "utm-skus.json";
    link.click();
    URL.revokeObjectURL(url);
  }

  async function onImport(file: File | undefined) {
    if (!file) return;
    setError(null);
    try {
      const result = await importSkus(file);
      await reload();
      setNotice(`Imported ${result.upserted} products`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed");
    }
  }

  async function onMatchPreview() {
    setMatchOpen(true);
    setMatchBusy(true);
    setMatchError(null);
    setMatch(null);
    try {
      setMatch(await previewWmsMatch());
    } catch (err) {
      setMatchError(err instanceof Error ? err.message : "Could not read the MQTT log");
    } finally {
      setMatchBusy(false);
    }
  }

  async function onMatchApply() {
    setMatchBusy(true);
    setMatchError(null);
    try {
      const result = await applyWmsMatch();
      const applied = result.applied ?? 0;
      setMatch(result);
      await reload();
      loadWmsStatus(true);
      setNotice(applied === 1 ? "Pulled 1 product from WMS" : `Pulled ${applied} products from WMS`);
    } catch (err) {
      setMatchError(err instanceof Error ? err.message : "Could not apply the match");
    } finally {
      setMatchBusy(false);
    }
  }

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="flex h-full min-h-[640px] flex-col gap-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="mr-auto font-medium">SKU database</h1>
        <input
          className="field max-w-xs"
          placeholder="Search SKU, name, barcode, or ASM code"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          aria-label="Search products"
        />
        <Button type="button" tone="quiet" onClick={onExport}>
          Export JSON
        </Button>
        <a className="btn btn-quiet press inline-flex items-center" href="/api/skus/export?format=csv">
          Export CSV
        </a>
        <label className="btn btn-quiet press inline-flex cursor-pointer items-center">
          Import
          <input
            type="file"
            accept="application/json,.json,text/csv,.csv"
            className="sr-only"
            onChange={(event) => onImport(event.target.files?.[0])}
          />
        </label>
        <Button type="button" tone="quiet" className="inline-flex items-center gap-2" onClick={onMatchPreview}>
          Pull from WMS
        </Button>
        <Button type="button" tone="quiet" onClick={() => setSyncNowOpen(true)}>
          Push to ASM
        </Button>
        <Button type="button" tone="quiet" onClick={() => loadWmsStatus(true)}>
          Refresh
        </Button>
        <Button type="button" onClick={openNew}>
          Add product
        </Button>
      </div>
      {status?.config_sync?.state === "not_pushed" &&
      (status.config_sync.differs.includes("SKU list changed") ||
        status.config_sync.differs.includes("Pi has no saved config")) ? (
        <div className="flex flex-wrap items-center gap-3 rounded-[8px] border border-[rgba(237,237,237,0.08)] bg-card px-4 py-3">
          <p className="text-[13px] text-secondary">
            {status.config_sync.detail}
            {status.config_sync.differs.length ? `. ${status.config_sync.differs.join(". ")}` : ""}
          </p>
          <Link to="/connect" className="text-[13px] text-ink">
            Push config
          </Link>
        </div>
      ) : null}
      {notice ? <Notice tone="ok">{notice}</Notice> : null}
      {error ? <Notice tone="err">{error}</Notice> : null}
      {matchOpen ? (
        <section className="panel flex flex-col gap-4 p-4" aria-label="Pull from WMS">
          <div className="flex flex-wrap items-center gap-3">
            <Link2 size={16} strokeWidth={1.5} />
            <h2 className="mr-auto font-medium">Pull from WMS</h2>
            {match?.available ? (
              <Button type="button" onClick={onMatchApply} disabled={matchBusy || match.change_count === 0}>
                {match.change_count === 1 ? "Apply 1 change" : `Apply ${match.change_count} changes`}
              </Button>
            ) : null}
            <Button type="button" tone="quiet" onClick={() => setMatchOpen(false)}>
              Close
            </Button>
          </div>
          <p className="text-[13px] text-secondary">
            Copies the ASM SKU, UOM and description from the live WMS item list, matched by barcode. The ASM SKU keeps the
            code from the latest WMS master when the barcode is listed there. Labels, names, barcodes, samples and models are not changed, and
            nothing is published.
          </p>
          {matchBusy && !match ? <p className="text-[13px] text-secondary">Reading the MQTT log…</p> : null}
          {matchError ? <Notice tone="err">{matchError}</Notice> : null}
          {match?.note ? <Notice tone="err">{match.note}</Notice> : null}
          {match?.available && match.live_wms ? <p className="text-[13px] text-secondary">Descriptions come from the live WMS (WMS SKU description, or the WMS material description).</p> : null}
          {match && !match.available ? <Notice tone="err">{match.detail || "No WMS barcode list in the MQTT log yet"}</Notice> : null}
          {match?.available && match.source ? (
            <>
              <p className="text-[13px] text-secondary">
                WMS barcode list received <span className="num">{klStamp(match.source.received_at)}</span> (MYT),{" "}
                <span className="num">{match.source.count}</span> barcodes
                {match.source.message_id ? (
                  <>
                    , message id <span className="num">{match.source.message_id}</span>
                  </>
                ) : null}
              </p>
              {typeof match.applied === "number" ? (
                <Notice tone="ok">{match.applied === 1 ? "Applied 1 change" : `Applied ${match.applied} changes`}</Notice>
              ) : null}
              <div className="overflow-auto">
                <table className="w-full border-collapse text-left">
                  <thead className="text-secondary">
                    <tr className="border-b border-[rgba(237,237,237,0.08)]">
                      {["Label", "Barcode", "ASM SKU", "UOM", "ASM description", ""].map((heading, index) => (
                        <th key={heading || `state-${index}`} className="px-3 py-2 font-medium">
                          {heading}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {match.matched.length === 0 ? (
                      <tr>
                        <td colSpan={6} className="px-3 py-4 text-secondary">
                          No app product has a barcode from this WMS list
                        </td>
                      </tr>
                    ) : null}
                    {match.matched.map((row) => (
                      <tr key={row.id} className="border-b border-[rgba(237,237,237,0.08)]">
                        <td className="num px-3 py-2">{row.sku}</td>
                        <td className="num px-3 py-2">{row.barcode}</td>
                        <td className="px-3 py-2">
                          <FromTo from={row.current.asm_sku} to={row.proposed.asm_sku} changed={row.changes.asm_sku} mono />
                        </td>
                        <td className="px-3 py-2">
                          <FromTo from={row.current.uom} to={row.proposed.uom} changed={row.changes.uom} mono />
                        </td>
                        <td className="px-3 py-2">
                          <FromTo
                            from={row.current.asm_description}
                            to={row.proposed.asm_description}
                            changed={row.changes.asm_description}
                          />
                        </td>
                        <td className="px-3 py-2 text-secondary">{row.changed ? "Change" : "No change"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="grid gap-4 md:grid-cols-2">
                <div>
                  <h3 className="mb-2 text-[13px] text-secondary">
                    Not in app (<span className="num">{match.not_in_app.length}</span>)
                  </h3>
                  {match.not_in_app.length === 0 ? (
                    <p className="text-[13px] text-muted">Every WMS barcode has an app product</p>
                  ) : (
                    <ul className="flex flex-col gap-1 text-[13px]">
                      {match.not_in_app.map((item) => (
                        <li key={item.barcode} className="num">
                          {item.asm_sku || "—"} · {item.barcode} · {item.uom || "—"}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
                <div>
                  <h3 className="mb-2 text-[13px] text-secondary">
                    App products with no WMS match (<span className="num">{match.unmatched_app.length}</span>)
                  </h3>
                  {match.unmatched_app.length === 0 ? (
                    <p className="text-[13px] text-muted">Every app product matched a WMS barcode</p>
                  ) : (
                    <ul className="flex flex-col gap-1 text-[13px]">
                      {match.unmatched_app.map((item) => (
                        <li key={item.id}>
                          <span className="num">{item.sku}</span> · <span className="num">{item.barcode || "no barcode"}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              </div>
            </>
          ) : null}
        </section>
      ) : null}
      {wmsStatus && !wmsStatus.checked ? (
        <p className="text-[13px] text-secondary">
          {"WMS not checked: " + (wmsStatus.reason || "the WMS could not be read")}{" "}
          <button type="button" className="press underline hover:text-ink" onClick={() => loadWmsStatus(true)}>
            Check again
          </button>
        </p>
      ) : wmsStatusError ? (
        <p className="text-[13px] text-secondary">
          WMS not checked: the console did not answer.{" "}
          <button type="button" className="press underline hover:text-ink" onClick={() => loadWmsStatus(true)}>
            Check again
          </button>
        </p>
      ) : null}
      {wmsStatus?.checked_at ? (
        <p className="text-[13px] text-muted">
          Checked at <span className="num">{new Date(wmsStatus.checked_at).toLocaleTimeString("en-GB", { hour12: false })}</span>
        </p>
      ) : null}
      {wmsStatus?.summary ? (
        <p className="text-[13px] text-secondary" aria-label="Comparison summary">
          <span className="num">{wmsStatus.summary.in_sync}</span> in sync · <span className="num">{wmsStatus.summary.differences}</span> with differences ·{" "}
          <span className="num">{wmsStatus.summary.only_in_app}</span> only in app · <span className="num">{wmsStatus.summary.only_in_wms_or_asm}</span> only in WMS/ASM
          {!wmsStatus.checked ? " · WMS not checked, compared with the ASM list only" : ""}
        </p>
      ) : null}
      <div className="panel min-h-0 flex-1 overflow-auto">
        <table className="w-full border-collapse text-left">
          <thead className="sticky top-0 bg-card text-secondary">
            <tr className="border-b border-[rgba(237,237,237,0.08)]">
              {["SKU", "Product name", "Barcode", "ASM SKU", "UOM", "WMS", ""].map((heading) => (
                <th key={heading || "actions"} className="px-4 py-3 font-medium">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={7} className="px-4 py-8 text-secondary">
                  {query ? "No products match this search" : "No products yet"}
                </td>
              </tr>
            ) : null}
            {rows.map((row) => (
              <tr key={row.id} className="border-b border-[rgba(237,237,237,0.08)] hover:bg-raised">
                <td className="num px-4 py-3">{row.sku}</td>
                <td className="px-4 py-3">{row.name}</td>
                <td className="num px-4 py-3">{row.barcode}</td>
                <td className="num px-4 py-3">{row.asm_sku}</td>
                <td className="num px-4 py-3">{row.uom}</td>
                <td className="px-4 py-3">
                  <WmsCell row={row} status={wmsStatus?.rows.find((item) => item.id === row.id)} loaded={wmsStatus !== null || wmsStatusError} onCreate={() => setWmsFor(row)} onPull={onMatchPreview} onPush={() => setSyncNowOpen(true)} onUpdate={() => setUpdateFor(row)} />
                </td>
                <td className="px-4 py-3 text-right">
                  <button type="button" className="press text-secondary hover:text-ink" onClick={() => openEdit(row)}>
                    Edit
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {wmsStatus && ((wmsStatus.only_in_wms?.length || 0) + (wmsStatus.only_in_asm?.length || 0) > 0) ? (
        <details className="text-[13px] text-secondary">
          <summary className="cursor-pointer">
            Items with no app row: <span className="num">{wmsStatus.only_in_wms?.length || 0}</span> only in WMS,{" "}
            <span className="num">{wmsStatus.only_in_asm?.length || 0}</span> only in ASM
          </summary>
          <div className="mt-2 grid gap-3 sm:grid-cols-2">
            {(wmsStatus.only_in_wms?.length || 0) > 0 ? (
              <div>
                <p className="text-ink">Only in WMS</p>
                <ul>
                  {wmsStatus.only_in_wms?.map((item) => (
                    <li key={item.barcode}>
                      <span className="num">{item.barcode}</span>
                      {item.wms_entity_id ? " (#" + item.wms_entity_id + ")" : ""}
                      {item.name ? " · " + item.name : ""}
                      {item.code ? " · " + item.code : ""}
                      {item.in_asm_list ? " · in ASM list" : " · not in ASM list"}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {(wmsStatus.only_in_asm?.length || 0) > 0 ? (
              <div>
                <p className="text-ink">Only in ASM</p>
                <ul>
                  {wmsStatus.only_in_asm?.map((item) => (
                    <li key={item.barcode}>
                      <span className="num">{item.barcode}</span>
                      {item.code ? " · " + item.code : ""}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </div>
        </details>
      ) : null}
      {deleting && editing ? (
        <DeleteDialog
          sku={editing}
          status={wmsStatus?.rows.find((item) => item.id === editing.id)}
          onClose={() => setDeleting(false)}
          onDone={(text) => {
            setDeleting(false);
            setOpen(false);
            loadWmsStatus(true);
            reload().catch(() => undefined);
            setNotice(text);
          }}
        />
      ) : null}
      {updateFor ? (
        <UpdateInWmsDialog
          sku={updateFor}
          onClose={() => setUpdateFor(null)}
          onUpdated={(text) => {
            setUpdateFor(null);
            loadWmsStatus(true);
            reload().catch(() => undefined);
            setNotice(text);
          }}
        />
      ) : null}
      {syncNowOpen ? <SyncNowDialog onClose={() => setSyncNowOpen(false)} /> : null}
      {wmsFor ? (
        <CreateInWmsDialog
          sku={wmsFor}
          onClose={() => setWmsFor(null)}
          onCreated={(saved, entityId) => {
            setWmsFor(null);
            loadWmsStatus(true);
            reload().catch(() => undefined);
            setNotice(saved.sku + " is in the WMS (#" + entityId + "). The ASM receives it at the next WMS sync, about every 30 minutes.");
          }}
        />
      ) : null}

      {open ? (
        <div className="fixed inset-0 z-20 flex justify-end bg-[rgba(0,0,0,0.45)]">
          <div className="flex h-full w-full max-w-[400px] flex-col gap-4 overflow-auto border-l border-[rgba(237,237,237,0.08)] bg-card p-6" role="dialog" aria-modal="true" aria-label={editing ? "Edit product" : "Add product"}>
            <div className="flex items-center justify-between">
              <h2 className="font-medium">{editing ? "Edit product" : "Add product"}</h2>
              <button type="button" className="text-secondary hover:text-ink" onClick={() => setOpen(false)}>
                Close
              </button>
            </div>
            <Field label="SKU">
              <TextInput value={form.sku} onChange={(event) => setForm({ ...form, sku: event.target.value })} />
            </Field>
            <Field label="Product name">
              <TextInput value={form.name} onChange={(event) => setForm({ ...form, name: event.target.value })} />
            </Field>
            <Field label="Barcode">
              <TextInput className="num" value={form.barcode} onChange={(event) => setForm({ ...form, barcode: event.target.value })} />
            </Field>
            <Field label="UOM">
              <SelectInput value={form.uom} onChange={(event) => setForm({ ...form, uom: event.target.value })}>
                {["EA", "CTN", "PK", "RL"].map((uom) => (
                  <option key={uom}>{uom}</option>
                ))}
              </SelectInput>
            </Field>
            <Field label="ASM SKU" hint={asmHint || "WMS code such as 140140. The vision label is not a wave SKU."}>
              <TextInput
                className="num"
                value={form.asm_sku}
                onChange={(event) => {
                  asmTyped.current = event.target.value !== "";
                  setForm({ ...form, asm_sku: event.target.value });
                }}
              />
            </Field>
            <Field label="ASM description">
              <TextInput value={form.asm_description} onChange={(event) => setForm({ ...form, asm_description: event.target.value })} />
            </Field>
            {error ? <Notice tone="err">{error}</Notice> : null}
            <div className="mt-auto flex gap-2">
              <Button type="button" onClick={onSave}>
                Save
              </Button>
              {editing ? (
                <Button type="button" tone="quiet" onClick={() => setDeleting(true)}>
                  Delete
                </Button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
