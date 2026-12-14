import { Copy, Pause, Play, ScrollText } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Button, Field, Notice, Switch, TextInput } from "../components/ui";

type LogRow = {
  id: number;
  received_at: string;
  topic: string;
  qos: number;
  retain: boolean;
  payload_size: number;
  payload_text: string;
  payload_base64: boolean;
  truncated: boolean;
  correlation_id: string | null;
};

type Status = {
  listening: boolean;
  connected: boolean;
  client_id: string;
  broker: string;
  warning: string | null;
  messages_today: number;
  last_message_at: string | null;
  enabled: boolean;
  retain_days: number;
  max_rows: number;
};

type TopicRow = { topic: string; count: number; last_seen: string };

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

function topicMatches(pattern: string, topic: string) {
  if (!pattern) return true;
  if (!pattern.includes("#") && !pattern.includes("+")) return topic.includes(pattern);
  if (pattern === "#") return true;
  const parts = pattern.split("/");
  const levels = topic.split("/");
  for (let index = 0; index < parts.length; index += 1) {
    const part = parts[index];
    if (part === "#") return true;
    if (index >= levels.length) return false;
    if (part !== "+" && part !== levels[index]) return false;
  }
  return parts.length === levels.length;
}

function rowVisible(row: LogRow, filters: { topic: string; q: string; start: string; end: string; correlation_id: string }) {
  if (!topicMatches(filters.topic, row.topic)) return false;
  if (filters.correlation_id && row.correlation_id !== filters.correlation_id) return false;
  if (filters.q && !row.payload_text.includes(filters.q)) return false;
  if (filters.start && row.received_at < filters.start) return false;
  if (filters.end && row.received_at > filters.end) return false;
  return true;
}

function pretty(row: LogRow) {
  if (row.payload_base64) return row.payload_text;
  try {
    return JSON.stringify(JSON.parse(row.payload_text), null, 2);
  } catch {
    return row.payload_text;
  }
}

function filtersQuery(filters: { topic: string; q: string; start: string; end: string; correlation_id: string }) {
  const params = new URLSearchParams();
  if (filters.topic) params.set("topic", filters.topic);
  if (filters.q) params.set("q", filters.q);
  if (filters.start) params.set("start", filters.start);
  if (filters.end) params.set("end", filters.end);
  if (filters.correlation_id) params.set("correlation_id", filters.correlation_id);
  return params;
}

export function MqttLogPage() {
  const [status, setStatus] = useState<Status | null>(null);
  const [topics, setTopics] = useState<TopicRow[]>([]);
  const [rows, setRows] = useState<LogRow[]>([]);
  const [selected, setSelected] = useState<LogRow | null>(null);
  const [paused, setPaused] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [topic, setTopic] = useState("");
  const [q, setQ] = useState("");
  const [start, setStart] = useState("");
  const [end, setEnd] = useState("");
  const [correlation, setCorrelation] = useState("");
  const [retainDays, setRetainDays] = useState("30");
  const [maxRows, setMaxRows] = useState("500000");
  const [enabled, setEnabled] = useState(true);
  const scroller = useRef<HTMLDivElement>(null);
  const pausedRef = useRef(false);
  const hydrated = useRef(false);
  const filtersRef = useRef({ topic, q, start, end, correlation_id: correlation });

  const filters = useMemo(
    () => ({ topic, q, start, end, correlation_id: correlation }),
    [topic, q, start, end, correlation],
  );

  useEffect(() => {
    filtersRef.current = filters;
  }, [filters]);

  useEffect(() => {
    pausedRef.current = paused;
  }, [paused]);

  async function loadList(next = filtersRef.current) {
    const params = filtersQuery(next);
    params.set("limit", "150");
    const response = await fetch(`/api/mqtt-log?${params.toString()}`);
    if (!response.ok) throw new Error("Could not load the MQTT log");
    const data = (await response.json()) as { messages: LogRow[] };
    setRows(data.messages);
  }

  useEffect(() => {
    let stop = false;
    async function tick() {
      try {
        const [state, topicRows] = await Promise.all([
          fetch("/api/mqtt-log/status").then((response) => response.json()) as Promise<Status>,
          fetch("/api/mqtt-log/topics").then((response) => response.json()) as Promise<{ topics: TopicRow[] }>,
        ]);
        if (stop) return;
        setStatus(state);
        setTopics(topicRows.topics);
        if (!hydrated.current) {
          hydrated.current = true;
          setEnabled(state.enabled);
          setRetainDays(String(state.retain_days));
          setMaxRows(String(state.max_rows));
        }
        setError(null);
      } catch (err) {
        if (!stop) setError(err instanceof Error ? err.message : "MQTT log is not available");
      }
    }
    tick();
    const id = window.setInterval(tick, 5000);
    return () => {
      stop = true;
      window.clearInterval(id);
    };
    // initial load only; filters are applied explicitly and by the live stream
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  useEffect(() => {
    const source = new EventSource("/api/mqtt-log/stream");
    source.onmessage = (event) => {
      if (pausedRef.current) return;
      const row = JSON.parse(event.data) as LogRow;
      if (!rowVisible(row, filtersRef.current)) return;
      setRows((existing) => {
        if (existing.some((item) => item.id === row.id)) return existing;
        return [...existing, row].slice(-150);
      });
    };
    return () => source.close();
  }, []);

  useEffect(() => {
    if (paused) return;
    loadList().catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load the MQTT log"));
    // reload the tail when the page opens and when the user resumes
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paused]);

  useEffect(() => {
    if (paused) return;
    const node = scroller.current;
    if (node) node.scrollTop = node.scrollHeight;
  }, [rows, paused]);

  async function applyFilters(next = filters) {
    try {
      await loadList(next);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not load the MQTT log");
    }
  }

  async function saveRetention() {
    const response = await fetch("/api/mqtt-log/settings", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ enabled, retain_days: Number(retainDays), max_rows: Number(maxRows) }),
    });
    const data = await response.json();
    if (!response.ok) {
      setError(typeof data.detail === "string" ? data.detail : "Could not save retention");
      return;
    }
    setStatus((current) => (current ? { ...current, ...data, warning: data.enabled ? current.warning : "MQTT log not listening: listener is off" } : current));
  }

  const exportQuery = filtersQuery(filters).toString();

  return (
    <div className="flex h-full min-h-[640px] flex-col gap-4">
      <section className="panel flex flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3">
        <ScrollText size={16} strokeWidth={1.5} />
        <span>{status?.listening ? "Listening" : status?.connected ? "Connected" : "Not listening"}</span>
        <span className="num text-[12px] text-secondary">{status?.client_id ?? "—"}</span>
        <span className="num text-[12px] text-secondary">{status?.broker ?? "—"}</span>
        <span className="num text-[12px] text-muted">{status ? `${status.messages_today} today` : "—"}</span>
        <span className="num text-[12px] text-muted">Last {status?.last_message_at ? klTime(status.last_message_at) : "—"}</span>
        <Button type="button" tone="quiet" className="ml-auto" onClick={() => setPaused((value) => !value)}>
          {paused ? <Play size={16} strokeWidth={1.5} /> : <Pause size={16} strokeWidth={1.5} />}
          {paused ? "Resume" : "Pause"}
        </Button>
      </section>
      {status?.warning ? <Notice tone="err">{status.warning}</Notice> : null}
      {error ? <Notice tone="err">{error}</Notice> : null}
      <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 xl:grid-cols-[220px_minmax(0,1fr)_minmax(280px,0.7fr)]">
        <aside className="panel flex max-h-[640px] flex-col overflow-auto p-3">
          <button
            type="button"
            className={`press rounded-[8px] px-3 py-2 text-left ${topic === "" ? "bg-raised text-ink" : "text-secondary"}`}
            onClick={() => {
              setTopic("");
              applyFilters({ ...filters, topic: "" });
            }}
          >
            All topics
          </button>
          {topics.length === 0 ? <p className="px-3 py-4 text-[13px] text-secondary">No topics yet</p> : null}
          {topics.map((item) => (
            <button
              key={item.topic}
              type="button"
              className={`press rounded-[8px] px-3 py-2 text-left ${topic === item.topic ? "bg-raised text-ink" : "text-secondary"}`}
              onClick={() => {
                setTopic(item.topic);
                applyFilters({ ...filters, topic: item.topic });
              }}
            >
              <span className="num block truncate text-[12px]">{item.topic}</span>
              <span className="num text-[12px] text-muted">{item.count}</span>
            </button>
          ))}
        </aside>
        <section className="panel flex min-h-[420px] flex-col">
          <div className="grid gap-3 border-b border-[rgba(237,237,237,0.08)] p-4 md:grid-cols-2">
            <Field label="Topic">
              <TextInput className="num" value={topic} onChange={(event) => setTopic(event.target.value)} placeholder="ASM/wms/barcode/#" />
            </Field>
            <Field label="Payload text">
              <TextInput value={q} onChange={(event) => setQ(event.target.value)} />
            </Field>
            <Field label="From">
              <TextInput className="num" value={start} onChange={(event) => setStart(event.target.value)} placeholder="2026-12-14T00:00:00.000+00:00" />
            </Field>
            <Field label="To">
              <TextInput className="num" value={end} onChange={(event) => setEnd(event.target.value)} />
            </Field>
            <Field label="Correlation id">
              <TextInput className="num" value={correlation} onChange={(event) => setCorrelation(event.target.value)} />
            </Field>
            <div className="flex items-end gap-2">
              <Button type="button" tone="quiet" onClick={() => applyFilters()}>
                Apply
              </Button>
              <a className="btn btn-quiet press inline-flex items-center" href={`/api/mqtt-log/export?format=csv&${exportQuery}`}>
                Export CSV
              </a>
              <a className="btn btn-quiet press inline-flex items-center" href={`/api/mqtt-log/export?format=jsonl&${exportQuery}`}>
                Export JSONL
              </a>
            </div>
          </div>
          <div ref={scroller} className="min-h-0 flex-1 overflow-auto">
            <table className="w-full border-collapse text-left">
              <thead className="sticky top-0 bg-card text-secondary">
                <tr className="border-b border-[rgba(237,237,237,0.08)]">
                  {["Time", "Topic", "Size", "Retain", "Payload"].map((heading) => (
                    <th key={heading} className="px-4 py-3 font-medium">
                      {heading}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {rows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="px-4 py-8 text-secondary">
                      No messages logged
                    </td>
                  </tr>
                ) : null}
                {rows.map((row) => (
                  <tr
                    key={row.id}
                    className={`cursor-pointer border-b border-[rgba(237,237,237,0.08)] ${selected?.id === row.id ? "bg-raised" : "hover:bg-raised"}`}
                    onClick={() => setSelected(row)}
                  >
                    <td className="num whitespace-nowrap px-4 py-3 text-secondary">{klTime(row.received_at)}</td>
                    <td className="num max-w-[240px] truncate px-4 py-3">{row.topic}</td>
                    <td className="num px-4 py-3">{row.payload_size}</td>
                    <td className="px-4 py-3">{row.retain ? "Yes" : "No"}</td>
                    <td className="max-w-[280px] truncate px-4 py-3 text-secondary">
                      {row.truncated ? "Truncated. " : ""}
                      {row.payload_base64 ? "Binary. " : ""}
                      {row.payload_text}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
        <aside className="panel flex flex-col gap-3 p-4">
          <div className="flex items-center justify-between">
            <h2 className="font-medium">Message</h2>
            {selected ? (
              <button
                type="button"
                className="press inline-flex items-center gap-1 text-[13px] text-secondary hover:text-ink"
                onClick={() => {
                  navigator.clipboard.writeText(pretty(selected)).then(() => {
                    setCopied(true);
                    window.setTimeout(() => setCopied(false), 1200);
                  }).catch(() => setError("Could not copy the payload"));
                }}
              >
                <Copy size={16} strokeWidth={1.5} />
                {copied ? "Copied" : "Copy"}
              </button>
            ) : null}
          </div>
          {selected ? (
            <>
              <p className="num text-[12px] text-secondary">{selected.topic}</p>
              <p className="num text-[12px] text-muted">
                {klTime(selected.received_at)} · {selected.payload_size} bytes
                {selected.correlation_id ? ` · ${selected.correlation_id}` : ""}
              </p>
              {selected.correlation_id ? (
                <Button
                  type="button"
                  tone="quiet"
                  onClick={() => {
                    setCorrelation(selected.correlation_id || "");
                    applyFilters({ ...filters, correlation_id: selected.correlation_id || "" });
                  }}
                >
                  Show related
                </Button>
              ) : null}
              <pre className="num max-h-[480px] overflow-auto whitespace-pre-wrap text-[12px] text-secondary">{pretty(selected)}</pre>
            </>
          ) : (
            <p className="text-[13px] text-secondary">Select a row to read the payload.</p>
          )}
          <div className="mt-auto flex flex-col gap-3 border-t border-[rgba(237,237,237,0.08)] pt-4">
            <div className="flex items-center justify-between">
              <span>Listener</span>
              <Switch on={enabled} label="MQTT listener" onChange={setEnabled} />
            </div>
            <Field label="Keep days" hint="Default 30, at most 365">
              <TextInput className="num" value={retainDays} onChange={(event) => setRetainDays(event.target.value)} inputMode="numeric" />
            </Field>
            <Field label="Maximum rows" hint="Default 500000">
              <TextInput className="num" value={maxRows} onChange={(event) => setMaxRows(event.target.value)} inputMode="numeric" />
            </Field>
            <Button type="button" tone="quiet" onClick={() => saveRetention().catch(() => setError("Could not save retention"))}>
              Save retention
            </Button>
          </div>
        </aside>
      </div>
    </div>
  );
}
