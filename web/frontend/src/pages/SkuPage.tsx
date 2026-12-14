import { useEffect, useState } from "react";
import { Link, useOutletContext } from "react-router-dom";
import { ApiError, createSku, deleteSku, exportSkus, importSkus, listSkus, syncSkus, updateSku } from "../api";
import type { OutletContext } from "../components/Shell";
import { Button, Field, ModelStatus, Notice, SelectInput, TextInput } from "../components/ui";
import type { Sku } from "../types";

const EMPTY = { sku: "", name: "", barcode: "", uom: "EA", asm_sku: "", asm_description: "" };

export function SkuPage() {
  const [query, setQuery] = useState("");
  const [rows, setRows] = useState<Sku[]>([]);
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Sku | null>(null);
  const [form, setForm] = useState(EMPTY);
  const [confirming, setConfirming] = useState(false);
  const [syncText, setSyncText] = useState("");
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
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
    setConfirming(false);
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
    setConfirming(false);
    setOpen(true);
  }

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

  async function onDelete() {
    if (!editing) return;
    if (!confirming) {
      setConfirming(true);
      return;
    }
    await deleteSku(editing.id);
    setOpen(false);
    await reload();
    setNotice("Product deleted");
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

  async function onSync() {
    setError(null);
    try {
      const result = await syncSkus();
      setSyncText(JSON.stringify(result.payload, null, 2));
      setNotice(result.detail || "Master sync published");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Sync failed");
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
        <Button type="button" tone="quiet" onClick={onSync} disabled={!status?.pi_online}>
          Sync with Pi / WMS master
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
      <div className="panel min-h-0 flex-1 overflow-auto">
        <table className="w-full border-collapse text-left">
          <thead className="sticky top-0 bg-card text-secondary">
            <tr className="border-b border-[rgba(237,237,237,0.08)]">
              {["SKU", "Product name", "Barcode", "ASM SKU", "UOM", "Samples", "Model status", ""].map((heading) => (
                <th key={heading || "actions"} className="px-4 py-3 font-medium">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-8 text-secondary">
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
                <td className="num px-4 py-3">{row.samples}</td>
                <td className="px-4 py-3">
                  <ModelStatus status={row.model_status} />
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
      {syncText ? (
        <pre className="num max-h-48 overflow-auto rounded-[12px] border border-[rgba(237,237,237,0.08)] bg-card p-4 text-[12px] text-secondary">
          {syncText}
        </pre>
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
            <Field label="ASM SKU" hint="WMS code such as 140140. The vision label is not a wave SKU.">
              <TextInput className="num" value={form.asm_sku} onChange={(event) => setForm({ ...form, asm_sku: event.target.value })} />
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
                <Button type="button" tone="quiet" onClick={onDelete}>
                  {confirming ? "Confirm delete" : "Delete"}
                </Button>
              ) : null}
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
