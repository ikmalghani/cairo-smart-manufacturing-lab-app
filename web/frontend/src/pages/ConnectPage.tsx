import { Image } from "lucide-react";
import { useEffect, useState } from "react";
import { useOutletContext } from "react-router-dom";
import { getSettings, getTrials, pushConfig, saveSettings, testBroker, testPi } from "../api";
import type { OutletContext } from "../components/Shell";
import { Button, Field, Notice, TextInput } from "../components/ui";
import type { BrokerTest, PiTest, Settings, Trial } from "../types";

type Form = {
  pi_host: string;
  pi_port: string;
  pi_token: string;
  pi_token_set: boolean;
  mqtt_host: string;
  mqtt_port: string;
  mqtt_username: string;
  mqtt_password: string;
  mqtt_password_set: boolean;
  identify_delay: string;
  topic_identify: string;
  topic_ack: string;
  topic_master: string;
  topic_control: string;
  topic_status: string;
  trainserver_url: string;
};

function fromSettings(settings: Settings): Form {
  return {
    pi_host: settings.pi_host,
    pi_port: String(settings.pi_port),
    pi_token: "",
    pi_token_set: settings.pi_token_set,
    mqtt_host: settings.mqtt_host,
    mqtt_port: String(settings.mqtt_port),
    mqtt_username: settings.mqtt_username,
    mqtt_password: "",
    mqtt_password_set: settings.mqtt_password_set,
    identify_delay: String(settings.identify_delay),
    topic_identify: settings.topic_identify,
    topic_ack: settings.topic_ack,
    topic_master: settings.topic_master,
    topic_control: settings.topic_control,
    topic_status: settings.topic_status,
    trainserver_url: settings.trainserver_url,
  };
}

export function ConnectPage() {
  const { status } = useOutletContext<OutletContext>();
  const [form, setForm] = useState<Form | null>(null);
  const [piResult, setPiResult] = useState<PiTest | null>(null);
  const [brokerResult, setBrokerResult] = useState<BrokerTest | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [trials, setTrials] = useState<Trial[]>([]);
  const [trialError, setTrialError] = useState<string | null>(null);

  useEffect(() => {
    getSettings()
      .then((settings) => setForm(fromSettings(settings)))
      .catch((err: unknown) => setError(err instanceof Error ? err.message : "Could not load connection settings"));
  }, []);

  useEffect(() => {
    if (!status?.pi_online) {
      setTrials([]);
      return;
    }
    let stop = false;
    async function tick() {
      try {
        const data = await getTrials();
        if (!stop) {
          setTrials(data.trials);
          setTrialError(null);
        }
      } catch (err) {
        if (!stop) setTrialError(err instanceof Error ? err.message : "Trials were not found");
      }
    }
    tick();
    const id = window.setInterval(tick, 3000);
    return () => {
      stop = true;
      window.clearInterval(id);
    };
  }, [status?.pi_online]);

  if (!form) {
    return <p className="text-secondary">{error ?? "Loading connection settings"}</p>;
  }

  function patch(partial: Partial<Form>) {
    setForm((current) => (current ? { ...current, ...partial } : current));
  }

  function connectBody(extra?: { clear_pi_token?: boolean; clear_mqtt_password?: boolean }) {
    return {
      pi_host: form!.pi_host,
      pi_port: Number(form!.pi_port),
      pi_token: form!.pi_token,
      use_stored_token: form!.pi_token.length === 0,
      mqtt_host: form!.mqtt_host,
      mqtt_port: Number(form!.mqtt_port),
      mqtt_username: form!.mqtt_username,
      mqtt_password: form!.mqtt_password,
      use_stored_password: form!.mqtt_password.length === 0,
      identify_delay: Number(form!.identify_delay),
      topic_identify: form!.topic_identify,
      topic_ack: form!.topic_ack,
      topic_master: form!.topic_master,
      topic_control: form!.topic_control,
      topic_status: form!.topic_status,
      trainserver_url: form!.trainserver_url,
      ...extra,
    };
  }

  async function onSave() {
    setBusy(true);
    setError(null);
    try {
      const saved = await saveSettings(connectBody());
      setForm(fromSettings(saved));
      setNotice("Connection settings saved");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save settings");
    } finally {
      setBusy(false);
    }
  }

  async function onTestPi() {
    setBusy(true);
    setError(null);
    try {
      setPiResult(await testPi(connectBody()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Pi test failed");
    } finally {
      setBusy(false);
    }
  }

  async function onTestBroker() {
    setBusy(true);
    setError(null);
    try {
      setBrokerResult(await testBroker(connectBody()));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Broker test failed");
    } finally {
      setBusy(false);
    }
  }

  async function onPush() {
    setBusy(true);
    setError(null);
    try {
      const result = await pushConfig(connectBody());
      setNotice(result.detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Push failed");
    } finally {
      setBusy(false);
    }
  }

  const caps = piResult?.capabilities;

  const sync = status?.config_sync;
  const mqttLabel = !status?.pi_online
    ? "Pi MQTT broker is unknown while the agent is not connected"
    : status.mqtt_connected
      ? "Pi MQTT broker is connected"
      : "Pi MQTT broker is not connected";

  return (
    <div className="flex h-full min-h-[640px] flex-col gap-4">
      <section className="panel grid gap-4 p-5 md:grid-cols-2">
        <div className="flex flex-col gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <span
              className="h-2 w-2 rounded-full"
              style={{ background: status?.pi_online ? "#4cc38a" : "#e5484d" }}
            />
            <span className="font-medium">{status?.pi_online ? "Connected" : "Not connected"}</span>
          </div>
          <p className="num text-[13px] text-secondary">{status?.pi_url ?? "Pi URL unknown"}</p>
          <p className="num text-[12px] text-muted">Last seen {status?.pi_last_seen ?? "—"}</p>
          {!status?.pi_online && status?.pi_error ? <Notice tone="err">{status.pi_error}</Notice> : null}
          <p className="text-[13px] text-secondary">{mqttLabel}</p>
        </div>
        <div className="flex flex-col gap-2">
          <h2 className="font-medium">Push state</h2>
          <p className="text-[13px] text-secondary">{sync?.detail ?? "Push state unknown"}</p>
          {sync?.differs?.length ? (
            <ul className="list-disc pl-4 text-[13px] text-secondary">
              {sync.differs.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : null}
        </div>
      </section>
      <div className="grid grid-cols-1 gap-4 xl:grid-cols-[minmax(0,1.15fr)_minmax(0,0.95fr)]">
        <section className="panel flex flex-col gap-4 p-5">
          <div>
            <h1 className="font-medium">Raspberry Pi agent</h1>
            <p className="mt-2 text-secondary">UTM-RPi serves the shared camera, stacklight, DHT11, and NOREAD responder.</p>
          </div>
          <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_120px]">
            <Field label="Host">
              <TextInput className="num" value={form.pi_host} onChange={(event) => patch({ pi_host: event.target.value })} />
            </Field>
            <Field label="Port">
              <TextInput className="num" value={form.pi_port} onChange={(event) => patch({ pi_port: event.target.value })} inputMode="numeric" />
            </Field>
          </div>
          <Field label="API token" hint={form.pi_token_set ? "A token is saved. Leave blank to keep it" : "Optional"}>
            <TextInput
              type="password"
              autoComplete="off"
              value={form.pi_token}
              placeholder={form.pi_token_set ? "Saved on this station" : ""}
              onChange={(event) => patch({ pi_token: event.target.value })}
            />
          </Field>
          {form.pi_token_set ? (
            <button
              type="button"
              className="self-start text-[13px] text-secondary hover:text-ink"
              onClick={() => saveSettings({ clear_pi_token: true }).then((saved) => setForm(fromSettings(saved)))}
            >
              Clear saved token
            </button>
          ) : null}
          <div className="flex gap-2">
            <Button type="button" onClick={onTestPi} disabled={busy}>
              Test Pi connection
            </Button>
          </div>
          {piResult ? (
            <div className="rounded-[12px] bg-raised p-4">
              <Notice tone={piResult.ok ? "ok" : "err"}>{piResult.detail}</Notice>
              {caps ? (
                <dl className="mt-4 grid grid-cols-[140px_minmax(0,1fr)] gap-y-2 text-[13px]">
                  <dt className="text-secondary">Camera</dt>
                  <dd className="num">{caps.camera ? `Holding ${String(caps.device ?? "/dev/video0")}` : String(caps.camera_error ?? "Camera not found: /dev/video0")}</dd>
                  <dt className="text-secondary">Format</dt>
                  <dd className="num">{String(caps.resolution ?? "1280x720")} {String(caps.format ?? "MJPG")}</dd>
                  <dt className="text-secondary">Stacklight</dt>
                  <dd className="num">
                    {caps.gpio_stacklight
                      ? `${String(caps.stacklight_backend)}${caps.stacklight_chip ? ` ${String(caps.stacklight_chip)}` : ""}`
                      : String(caps.stacklight_error ?? "Stacklight not found")}
                  </dd>
                  <dt className="text-secondary">DHT11</dt>
                  <dd className="num">{caps.dht11 ? String(caps.dht_backend) : String(caps.dht_error ?? "DHT11 not found")}</dd>
                  <dt className="text-secondary">Mode</dt>
                  <dd className="num">{String(caps.mode)}</dd>
                </dl>
              ) : null}
            </div>
          ) : null}
        </section>

        <section className="panel flex flex-col gap-4 p-5">
          <div>
            <h2 className="font-medium">WMS / MQTT server</h2>
            <p className="mt-2 text-secondary">The broker password is stored on this station and never written into the source tree.</p>
          </div>
          <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_120px]">
            <Field label="Broker host">
              <TextInput className="num" value={form.mqtt_host} onChange={(event) => patch({ mqtt_host: event.target.value })} />
            </Field>
            <Field label="Port">
              <TextInput className="num" value={form.mqtt_port} onChange={(event) => patch({ mqtt_port: event.target.value })} inputMode="numeric" />
            </Field>
          </div>
          <Field label="Username">
            <TextInput className="num" value={form.mqtt_username} onChange={(event) => patch({ mqtt_username: event.target.value })} />
          </Field>
          <Field label="Password" hint={form.mqtt_password_set ? "A password is saved. Leave blank to keep it" : "Entered here, not stored in source"}>
            <TextInput
              type="password"
              autoComplete="off"
              value={form.mqtt_password}
              placeholder={form.mqtt_password_set ? "Saved on this station" : ""}
              onChange={(event) => patch({ mqtt_password: event.target.value })}
            />
          </Field>
          {form.mqtt_password_set ? (
            <button
              type="button"
              className="self-start text-[13px] text-secondary hover:text-ink"
              onClick={() => saveSettings({ clear_mqtt_password: true }).then((saved) => setForm(fromSettings(saved)))}
            >
              Clear saved password
            </button>
          ) : null}
          <Field label="Identify delay" hint="Seconds the responder waits before grabbing a frame">
            <TextInput className="num" value={form.identify_delay} onChange={(event) => patch({ identify_delay: event.target.value })} />
          </Field>
          {(
            [
              ["topic_identify", "Identify"],
              ["topic_ack", "Identify ack"],
              ["topic_master", "Master barcode"],
              ["topic_control", "Vision control"],
              ["topic_status", "Vision status"],
            ] as const
          ).map(([key, label]) => (
            <Field key={key} label={label}>
              <TextInput className="num" value={form[key]} onChange={(event) => patch({ [key]: event.target.value })} />
            </Field>
          ))}
          <Field label="Legacy trainserver" hint="Optional">
            <TextInput className="num" value={form.trainserver_url} onChange={(event) => patch({ trainserver_url: event.target.value })} />
          </Field>
          <div className="flex flex-wrap gap-2">
            <Button type="button" tone="quiet" onClick={onTestBroker} disabled={busy}>
              Test broker connection
            </Button>
            <Button type="button" onClick={onPush} disabled={busy}>
              Push config to Pi
            </Button>
          </div>
          {brokerResult ? <Notice tone={brokerResult.ok ? "ok" : "err"}>{brokerResult.detail}</Notice> : null}
        </section>
      </div>
      <section className="panel overflow-auto">
        <div className="flex items-baseline justify-between px-4 py-3">
          <h2 className="font-medium">Responder trials</h2>
          <span className="num text-[12px] text-muted">{trials.length}</span>
        </div>
        {status?.pi_error && !status.pi_online ? <div className="px-4 pb-3"><Notice tone="err">{status.pi_error}</Notice></div> : null}
        {trialError ? <div className="px-4 pb-3"><Notice tone="err">{trialError}</Notice></div> : null}
        <table className="w-full border-collapse text-left">
          <thead className="text-secondary">
            <tr className="border-b border-[rgba(237,237,237,0.08)]">
              {["Time", "Reason", "Label", "Conf", "Match", "Barcode", "Latency", "Frame"].map((heading) => (
                <th key={heading} className="px-4 py-3 font-medium">
                  {heading}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {trials.length === 0 ? (
              <tr>
                <td colSpan={8} className="px-4 py-8 text-secondary">
                  No responder trials yet
                </td>
              </tr>
            ) : null}
            {trials.map((trial) => {
              const conf = trial.detections[0]?.conf;
              const when = trial.ts.length >= 19 ? trial.ts.slice(11, 19) : trial.ts;
              return (
                <tr key={`${trial.index}-${trial.ts}`} className="border-b border-[rgba(237,237,237,0.08)]">
                  <td className="num px-4 py-3 text-secondary">{when}</td>
                  <td className="px-4 py-3">{trial.reason}</td>
                  <td className="num px-4 py-3">{trial.label ?? "—"}</td>
                  <td className="num px-4 py-3">{conf === undefined || conf === null ? "—" : conf.toFixed(3)}</td>
                  <td className="px-4 py-3">{trial.sku_match ? "Yes" : "No"}</td>
                  <td className="num px-4 py-3">{trial.barcode ?? "—"}</td>
                  <td className="num px-4 py-3">{trial.latency_ms.toFixed(0)} ms</td>
                  <td className="px-4 py-3">
                    {trial.frame_bytes > 0 ? (
                      <a
                        className="inline-flex items-center gap-1 text-secondary hover:text-ink"
                        href={`/api/responder/trials/${trial.index}/frame`}
                        target="_blank"
                        rel="noreferrer"
                      >
                        <Image size={16} strokeWidth={1.5} />
                        <span className="num">{trial.frame_bytes}</span>
                      </a>
                    ) : (
                      <span className="num text-muted">0</span>
                    )}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </section>
      <div className="flex flex-wrap items-center gap-4">
        <Button type="button" tone="quiet" onClick={onSave} disabled={busy}>
          Save connection
        </Button>
        {notice ? <Notice tone="ok">{notice}</Notice> : null}
        {error ? <Notice tone="err">{error}</Notice> : null}
      </div>
    </div>
  );
}
