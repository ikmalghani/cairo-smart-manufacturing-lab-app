import { ChevronDown, ChevronRight } from "lucide-react";
import { useEffect, useState } from "react";
import { activateModel, importModel, listModels } from "../api";
import { Button, Field, Notice, TextInput } from "../components/ui";
import type { WorkerModel } from "../types";

function formatSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatWhen(value: string) {
  return value.length >= 19 ? value.slice(0, 19).replace("T", " ") : value;
}

function kindOf(model: WorkerModel) {
  return model.origin === "imported" ? "Imported" : model.origin === "backup" ? "Backup" : "App-trained";
}

function ModelRow({ model, busy, onUse }: { model: WorkerModel; busy: boolean; onUse: (model: WorkerModel) => void }) {
  return (
    <div className={`flex flex-wrap items-center gap-3 rounded-[8px] px-3 py-3 ${model.active ? "bg-raised" : ""}`}>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-baseline gap-2">
          <span className="num break-all">{model.name}</span>
          <span className="text-[13px] text-secondary">{kindOf(model)}</span>
          {model.origin !== "backup" && model.trained_at ? (
            <span className="text-[13px] text-secondary">Trained <span className="num">{formatWhen(model.trained_at)}</span></span>
          ) : null}
          {model.active ? <span className="text-[13px] text-ink">Active</span> : null}
        </div>
        <div className="num mt-1 text-[12px] text-muted">
          {formatSize(model.size)} · {formatWhen(model.modified)}
          {model.backup_of ? ` · previous version of ${model.backup_of}` : ""}
          {model.classes && model.classes.length > 0 ? ` · ${model.classes.join(", ")}` : ""}
        </div>
      </div>
      <Button type="button" tone="quiet" onClick={() => onUse(model)} disabled={busy || model.active}>
        {model.origin === "backup" ? "Restore as active" : "Set active"}
      </Button>
    </div>
  );
}

export function ModelsPage() {
  const [models, setModels] = useState<WorkerModel[]>([]);
  const [workerError, setWorkerError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [showBackups, setShowBackups] = useState(false);
  const [importName, setImportName] = useState("");
  const [importFile, setImportFile] = useState<File | null>(null);
  const [fileKey, setFileKey] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function refresh() {
    try {
      const data = await listModels();
      setModels(data.models);
      setWorkerError(null);
    } catch (err) {
      setModels([]);
      setWorkerError(err instanceof Error ? err.message : "Inference worker not found");
    } finally {
      setLoaded(true);
    }
  }

  useEffect(() => {
    refresh().catch(() => undefined);
    // The list is loaded on open and after each action. This slow refresh only catches a model that finished training.
    const id = window.setInterval(() => {
      if (!document.hidden) refresh().catch(() => undefined);
    }, 15000);
    return () => window.clearInterval(id);
  }, []);

  async function onUse(model: WorkerModel) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      await activateModel(model.name);
      await refresh();
      setNotice(`${model.name} is the active model`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not select that model");
    } finally {
      setBusy(false);
    }
  }

  async function onImport() {
    if (!importFile) return;
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const saved = await importModel(importFile, importName.trim());
      setImportFile(null);
      setImportName("");
      setFileKey((value) => value + 1);
      await refresh();
      setNotice(`Imported ${saved.name}`);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Import failed");
    } finally {
      setBusy(false);
    }
  }

  const current = models.filter((model) => model.origin !== "backup");
  const backups = models.filter((model) => model.origin === "backup");
  const active = models.find((model) => model.active);

  return (
    <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,1.35fr)_minmax(280px,0.7fr)]">
      <section className="panel flex flex-col gap-4 p-5">
        <div>
          <h1 className="font-medium">Models</h1>
          <p className="mt-2 max-w-xl text-secondary">
            Every model on the inference worker. The active model scores NOREAD frames and is the one that Train continues.
          </p>
          <p className="mt-2 text-[13px] text-secondary">
            Active model: <span className="num text-ink">{active ? active.name : "none"}</span>
          </p>
        </div>
        {workerError ? <Notice tone="err">{workerError}</Notice> : null}
        {loaded && models.length === 0 && !workerError ? <p className="text-[13px] text-secondary">No models on the worker yet</p> : null}
        <div className="flex flex-col gap-2">
          {current.map((model) => (
            <ModelRow key={model.name} model={model} busy={busy || Boolean(workerError)} onUse={onUse} />
          ))}
        </div>
        {backups.length > 0 ? (
          <div className="flex flex-col gap-2">
            <button
              type="button"
              className="press flex items-center gap-2 text-left text-[13px] text-secondary hover:text-ink"
              aria-expanded={showBackups}
              onClick={() => setShowBackups((value) => !value)}
            >
              {showBackups ? <ChevronDown size={16} strokeWidth={1.5} /> : <ChevronRight size={16} strokeWidth={1.5} />}
              Backups <span className="num text-muted">{backups.length}</span>
            </button>
            {showBackups ? (
              <>
                <p className="text-[13px] text-muted">
                  Kept each time training replaces a model. They are never deleted automatically. Restoring one makes it the active model and leaves the current version in place.
                </p>
                {backups.map((model) => (
                  <ModelRow key={model.name} model={model} busy={busy || Boolean(workerError)} onUse={onUse} />
                ))}
              </>
            ) : null}
          </div>
        ) : null}
        {notice ? <Notice tone="ok">{notice}</Notice> : null}
        {error ? <Notice tone="err">{error}</Notice> : null}
      </section>
      <section className="panel flex flex-col gap-4 p-5">
        <div>
          <h2 className="font-medium">Import a model</h2>
          <p className="mt-2 text-[13px] text-secondary">
            Adds a .pt weights file to the worker. An import is refused if that name is already taken, so nothing is overwritten.
          </p>
        </div>
        <Field label="Model name">
          <TextInput className="num" value={importName} onChange={(event) => setImportName(event.target.value)} placeholder="line-b" />
        </Field>
        <Field label="Weights file">
          <label className="btn btn-quiet press inline-flex w-full cursor-pointer items-center">
            <span className="num truncate">{importFile ? importFile.name : "Choose .pt"}</span>
            <input
              key={fileKey}
              type="file"
              accept=".pt,application/octet-stream"
              className="sr-only"
              onChange={(event) => {
                const file = event.target.files?.[0] ?? null;
                setImportFile(file);
                if (file && !importName.trim()) {
                  setImportName(file.name.replace(/\.pt$/i, ""));
                }
              }}
            />
          </label>
        </Field>
        <div>
          <Button type="button" onClick={onImport} disabled={busy || !importFile || !importName.trim() || Boolean(workerError)}>
            Import
          </Button>
        </div>
      </section>
    </div>
  );
}
