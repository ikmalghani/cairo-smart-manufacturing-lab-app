import { Send } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { ApiError, copyWave, getWave, listSkus, listWaves, previewWave, sendWave, waveDefaults, waveStatus } from "../api";
import { Button, Field, Notice, SelectInput, TextInput } from "../components/ui";
import type { Sku, WaveDraft, WaveRecord, WaveStatus } from "../types";

const UOMS = ["EA", "CTN", "PK", "RL"];

function monthParts() {
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kuala_Lumpur",
    year: "numeric",
    month: "2-digit",
  }).formatToParts(new Date());
  const get = (type: string) => parts.find((part) => part.type === type)?.value ?? "";
  return { year: get("year"), month: get("month") };
}

// WMS format: WAVE-YYMM#### and ORD-YYYYMM-####. App numbers count from 9001 each month.
function fallbackWaveNo() {
  const { year, month } = monthParts();
  return `WAVE-${year.slice(2)}${month}9001`;
}

function fallbackOrderNo() {
  const { year, month } = monthParts();
  return `ORD-${year}${month}-9001`;
}

function nextOrderNo(orders: WaveDraft["orders"]) {
  let best: { prefix: string; number: number; width: number } | null = null;
  for (const order of orders) {
    const found = /^(ORD-\d{6}-)(\d{4,})$/.exec(order.orderNo.trim());
    if (found && (!best || Number(found[2]) > best.number)) {
      best = { prefix: found[1], number: Number(found[2]), width: found[2].length };
    }
  }
  if (!best) return fallbackOrderNo();
  return `${best.prefix}${String(best.number + 1).padStart(best.width, "0")}`;
}

function blankDraft(warehouseId = "WH01", waveNo = fallbackWaveNo(), orderNo = fallbackOrderNo()): WaveDraft {
  return {
    waveNo,
    warehouseId,
    orders: [
      {
        orderNo,
        consigneeId: "CUST-101",
        route: "ALPHAA-1",
        stop: "Stop A1",
        lines: [{ sku_id: 0, qty: 1, uom: "EA" }],
      },
    ],
  };
}

function klTime(iso: string) {
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const base = new Intl.DateTimeFormat("en-GB", {
    timeZone: "Asia/Kuala_Lumpur",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
  return `${base}.${String(date.getMilliseconds()).padStart(3, "0")}`;
}

const STATUS_LABEL: Record<string, string> = {
  accepted: "Accepted",
  rejected: "Rejected",
  no_reply: "No reply",
  failed: "Failed",
  sending: "Sending",
};

export function WavesPage() {
  const [skus, setSkus] = useState<Sku[]>([]);
  const [status, setStatus] = useState<WaveStatus | null>(null);
  const [draft, setDraft] = useState<WaveDraft>(() => blankDraft());
  const [preview, setPreview] = useState<string>("");
  const [previewError, setPreviewError] = useState<string | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [sending, setSending] = useState(false);
  const [result, setResult] = useState<WaveRecord | null>(null);
  const [history, setHistory] = useState<WaveRecord[]>([]);
  const [error, setError] = useState<string | null>(null);

  const products = useMemo(() => skus.filter((row) => row.asm_sku.trim() !== ""), [skus]);

  useEffect(() => {
    listSkus()
      .then((data) => setSkus(data.skus))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load products"));
    waveDefaults()
      .then((data) => {
        setStatus(data);
        setDraft(blankDraft(data.warehouse_id || "WH01", data.wave_no || undefined, data.order_no || undefined));
      })
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load wave defaults"));
    listWaves()
      .then((data) => setHistory(data.waves))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load wave history"));
  }, []);

  useEffect(() => {
    const id = window.setInterval(() => {
      waveStatus()
        .then((data) => setStatus((current) => ({ ...data, wave_no: current?.wave_no })))
        .catch(() => undefined);
      listWaves()
        .then((data) => setHistory(data.waves))
        .catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(id);
  }, []);

  useEffect(() => {
    if (!result) return;
    const id = window.setInterval(() => {
      getWave(result.id)
        .then((row) => setResult(row))
        .catch(() => undefined);
    }, 3000);
    return () => window.clearInterval(id);
  }, [result?.id]);

  useEffect(() => {
    const ready = draft.orders.every((order) => order.lines.every((line) => line.sku_id > 0 && line.qty >= 1));
    if (!ready) {
      setPreview("");
      setPreviewError(null);
      return;
    }
    const id = window.setTimeout(() => {
      previewWave(draft)
        .then((data) => {
          setPreview(JSON.stringify(data.payload, null, 2));
          setPreviewError(null);
        })
        .catch((err: unknown) => {
          setPreview("");
          setPreviewError(err instanceof ApiError ? err.message : "The wave is not ready to send");
        });
    }, 200);
    return () => window.clearTimeout(id);
  }, [draft]);

  function updateOrder(index: number, patch: Partial<WaveDraft["orders"][number]>) {
    setDraft((current) => ({
      ...current,
      orders: current.orders.map((order, orderIndex) => (orderIndex === index ? { ...order, ...patch } : order)),
    }));
  }

  function updateLine(orderIndex: number, lineIndex: number, skuId: number, qty: number, uom: string) {
    setDraft((current) => ({
      ...current,
      orders: current.orders.map((order, index) => {
        if (index !== orderIndex) return order;
        return {
          ...order,
          lines: order.lines.map((line, at) => (at === lineIndex ? { sku_id: skuId, qty, uom } : line)),
        };
      }),
    }));
  }

  async function onSend() {
    setConfirming(false);
    setSending(true);
    setError(null);
    try {
      const saved = await sendWave(draft);
      setResult(saved);
      // Move the draft on to fresh numbers so a second send never reuses this wave's numbers.
      try {
        const fresh = await waveDefaults();
        setDraft((current) => {
          let orderNo = fresh.order_no || nextOrderNo(current.orders);
          return {
            ...current,
            waveNo: fresh.wave_no || current.waveNo,
            orders: current.orders.map((order, index) => {
              if (index === 0) return { ...order, orderNo };
              orderNo = nextOrderNo([{ ...order, orderNo }]);
              return { ...order, orderNo };
            }),
          };
        });
      } catch {
        // Keep the draft as it is if the defaults can't be read.
      }
      const data = await listWaves();
      setHistory(data.waves);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not send the wave");
    } finally {
      setSending(false);
    }
  }

  async function onCopy(id: number) {
    setError(null);
    try {
      const next = await copyWave(id);
      setDraft(next);
      setResult(null);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not copy the wave");
    }
  }

  async function onView(id: number) {
    setError(null);
    try {
      setResult(await getWave(id));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not open the wave");
    }
  }

  return (
    <div className="flex h-full min-h-[640px] flex-col gap-4">
      <section className="panel flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
        <Send size={16} strokeWidth={1.5} />
        <span>{status?.listening ? "Ack subscription ready" : "Not subscribed"}</span>
        <span className="num text-[12px] text-secondary">{status?.client_id ?? "—"}</span>
        <span className="num text-[12px] text-secondary">{status?.broker ?? "—"}</span>
      </section>
      {status?.warning ? <Notice tone="err">{status.warning}</Notice> : null}
      {error ? <Notice tone="err">{error}</Notice> : null}
      <div className="grid gap-4 xl:grid-cols-[minmax(0,1.1fr)_minmax(280px,0.9fr)]">
        <section className="panel flex flex-col gap-4 p-4">
          <div className="grid gap-3 md:grid-cols-2">
            <Field label="Wave number">
              <TextInput className="num" value={draft.waveNo} onChange={(event) => setDraft({ ...draft, waveNo: event.target.value })} />
            </Field>
            <Field label="Warehouse">
              <TextInput className="num" value={draft.warehouseId} onChange={(event) => setDraft({ ...draft, warehouseId: event.target.value })} />
            </Field>
          </div>
          {products.length === 0 ? (
            <p className="text-[13px] text-secondary">No products have an ASM SKU code yet. Add one on the SKU database page.</p>
          ) : null}
          {draft.orders.map((order, orderIndex) => (
            <div key={orderIndex} className="flex flex-col gap-3 rounded-[12px] border border-[rgba(237,237,237,0.08)] p-3">
              <div className="grid gap-3 md:grid-cols-2">
                <Field label="Order number">
                  <TextInput className="num" value={order.orderNo} onChange={(event) => updateOrder(orderIndex, { orderNo: event.target.value })} />
                </Field>
                <Field label="Consignee">
                  <TextInput className="num" value={order.consigneeId} onChange={(event) => updateOrder(orderIndex, { consigneeId: event.target.value })} />
                </Field>
                <Field label="Route">
                  <TextInput value={order.route} onChange={(event) => updateOrder(orderIndex, { route: event.target.value })} />
                </Field>
                <Field label="Stop">
                  <TextInput value={order.stop} onChange={(event) => updateOrder(orderIndex, { stop: event.target.value })} />
                </Field>
              </div>
              {order.lines.map((line, lineIndex) => (
                <div key={lineIndex} className="grid items-end gap-3 md:grid-cols-[minmax(0,1fr)_88px_96px_auto]">
                  <Field label="Product">
                    <SelectInput
                      value={line.sku_id ? String(line.sku_id) : ""}
                      onChange={(event) => {
                        const skuId = Number(event.target.value);
                        const product = products.find((row) => row.id === skuId);
                        updateLine(orderIndex, lineIndex, skuId, line.qty, product?.uom || line.uom || "EA");
                      }}
                    >
                      <option value="">Choose a product</option>
                      {products.map((row) => (
                        <option key={row.id} value={row.id}>
                          {row.sku} · {row.asm_sku}
                        </option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Field label="Qty">
                    <TextInput
                      className="num"
                      inputMode="numeric"
                      value={String(line.qty)}
                      onChange={(event) => updateLine(orderIndex, lineIndex, line.sku_id, Number(event.target.value), line.uom)}
                    />
                  </Field>
                  <Field label="UOM">
                    <SelectInput value={line.uom} onChange={(event) => updateLine(orderIndex, lineIndex, line.sku_id, line.qty, event.target.value)}>
                      {UOMS.map((uom) => (
                        <option key={uom}>{uom}</option>
                      ))}
                    </SelectInput>
                  </Field>
                  <Button
                    type="button"
                    tone="quiet"
                    onClick={() =>
                      updateOrder(orderIndex, { lines: order.lines.filter((_, at) => at !== lineIndex) })
                    }
                  >
                    Remove line
                  </Button>
                </div>
              ))}
              <div className="flex gap-2">
                <Button
                  type="button"
                  tone="quiet"
                  onClick={() => updateOrder(orderIndex, { lines: [...order.lines, { sku_id: 0, qty: 1, uom: "EA" }] })}
                >
                  Add line
                </Button>
                {draft.orders.length > 1 ? (
                  <Button
                    type="button"
                    tone="quiet"
                    onClick={() => setDraft((current) => ({ ...current, orders: current.orders.filter((_, at) => at !== orderIndex) }))}
                  >
                    Remove order
                  </Button>
                ) : null}
              </div>
            </div>
          ))}
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              tone="quiet"
              onClick={() =>
                setDraft((current) => ({
                  ...current,
                  orders: [
                    ...current.orders,
                    {
                      orderNo: nextOrderNo(current.orders),
                      consigneeId: "CUST-101",
                      route: "ALPHAA-1",
                      stop: "Stop A1",
                      lines: [{ sku_id: 0, qty: 1, uom: "EA" }],
                    },
                  ],
                }))
              }
            >
              Add order
            </Button>
            <Button type="button" disabled={sending || !preview || Boolean(previewError)} onClick={() => setConfirming(true)}>
              {sending ? "Sending" : "Send"}
            </Button>
          </div>
          <p className="text-[13px] text-secondary">
            The WMS has no record of a wave sent here. The ASM can still report completion to the WMS, and it rejects a second wave while one is active.
          </p>
        </section>
        <aside className="flex flex-col gap-4">
          <section className="panel flex flex-col gap-3 p-4">
            <h2 className="font-medium">Payload</h2>
            {previewError ? <Notice tone="err">{previewError}</Notice> : null}
            {preview ? <pre className="num max-h-80 overflow-auto whitespace-pre-wrap text-[12px] text-secondary">{preview}</pre> : <p className="text-[13px] text-secondary">Choose a product to preview the payload.</p>}
          </section>
          <section className="panel flex flex-col gap-3 p-4">
            <h2 className="font-medium">Result</h2>
            {result ? (
              <>
                <p className="num text-[12px] text-secondary">
                  {result.wave_no} · {STATUS_LABEL[result.status] || result.status}
                </p>
                {result.message ? <Notice tone={result.status === "accepted" ? "ok" : "err"}>{result.message}</Notice> : null}
                {result.status === "accepted" && !result.message ? <Notice tone="ok">ASM accepted the wave.</Notice> : null}
                <table className="w-full border-collapse text-left">
                  <thead className="text-secondary">
                    <tr className="border-b border-[rgba(237,237,237,0.08)]">
                      {["Order", "Grid", "Complete"].map((heading) => (
                        <th key={heading} className="px-2 py-2 font-medium">
                          {heading}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {result.orders.map((order) => (
                      <tr key={order.orderNo} className="border-b border-[rgba(237,237,237,0.08)]">
                        <td className="num px-2 py-2">{order.orderNo}</td>
                        <td className="num px-2 py-2">{order.gridNo ?? ""}</td>
                        <td className="px-2 py-2">{order.complete ? "Complete" : "Open"}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </>
            ) : (
              <p className="text-[13px] text-secondary">Send a wave to see the ASM reply.</p>
            )}
          </section>
        </aside>
      </div>
      <section className="panel overflow-auto">
        <table className="w-full border-collapse text-left">
          <thead className="sticky top-0 bg-card text-secondary">
            <tr className="border-b border-[rgba(237,237,237,0.08)]">
              {["Sent", "Wave", "Status", "Orders", "Complete", ""].map((heading) => (
                <th key={heading || "actions"} className="px-4 py-3 font-medium">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {history.length === 0 ? (
              <tr>
                <td colSpan={6} className="px-4 py-8 text-secondary">
                  No waves sent
                </td>
              </tr>
            ) : null}
            {history.map((row) => (
              <tr key={row.id} className="border-b border-[rgba(237,237,237,0.08)]">
                <td className="num whitespace-nowrap px-4 py-3 text-secondary">{klTime(row.sent_at)}</td>
                <td className="num px-4 py-3">{row.wave_no}</td>
                <td className="px-4 py-3">{STATUS_LABEL[row.status] || row.status}</td>
                <td className="num px-4 py-3">{row.order_count}</td>
                <td className="num px-4 py-3">
                  {row.complete_count}/{row.order_count}
                </td>
                <td className="px-4 py-3 text-right">
                  <button type="button" className="press mr-4 text-secondary hover:text-ink" onClick={() => onView(row.id)}>
                    View
                  </button>
                  <button type="button" className="press text-secondary hover:text-ink" onClick={() => onCopy(row.id)}>
                    Resend as copy
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>
      {confirming ? (
        <div className="fixed inset-0 z-20 flex items-center justify-center bg-[rgba(0,0,0,0.45)] p-4">
          <div className="panel w-full max-w-md p-6" role="dialog" aria-modal="true" aria-label="Send wave">
            <h2 className="font-medium">Send this wave</h2>
            <p className="mt-3 text-[14px]">This publishes to the live ASM.</p>
            <div className="mt-6 flex gap-2">
              <Button type="button" onClick={onSend}>
                Send
              </Button>
              <Button type="button" tone="quiet" onClick={() => setConfirming(false)}>
                Cancel
              </Button>
            </div>
          </div>
        </div>
      ) : null}
    </div>
  );
}
