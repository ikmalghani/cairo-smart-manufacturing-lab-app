import { useEffect } from "react";
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";

export function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: ReactNode;
}) {
  return (
    <label className="block">
      <span className="mb-2 block text-[13px] text-secondary">{label}</span>
      {children}
      {hint ? <span className="mt-2 block text-[12px] text-muted">{hint}</span> : null}
    </label>
  );
}

export function TextInput(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={`field ${props.className ?? ""}`} />;
}

export function SelectInput(props: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} className={`field ${props.className ?? ""}`} />;
}

export function Button({
  tone = "primary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & { tone?: "primary" | "quiet" }) {
  return <button {...props} className={`btn press ${tone === "primary" ? "btn-primary" : "btn-quiet"} ${className}`} />;
}

export function Switch({
  on,
  label,
  onChange,
  disabled = false,
}: {
  on: boolean;
  label: string;
  onChange: (next: boolean) => void;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={on}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!on)}
      className={`press relative h-5 w-9 shrink-0 rounded-[8px] border border-[rgba(237,237,237,0.08)] disabled:cursor-not-allowed disabled:opacity-40 ${on ? "bg-ink" : "bg-raised"}`}
    >
      <span
        className={`absolute top-[3px] h-3 w-3 rounded-[4px] ${on ? "left-4 bg-page" : "left-[3px] bg-secondary"}`}
        style={{ transition: "left 150ms cubic-bezier(0.22, 1, 0.36, 1), background-color 150ms cubic-bezier(0.22, 1, 0.36, 1)" }}
      />
    </button>
  );
}

export function Notice({ tone, children }: { tone: "ok" | "err"; children: ReactNode }) {
  return (
    <p role={tone === "err" ? "alert" : "status"} className={`text-[13px] ${tone === "err" ? "text-ink" : "text-secondary"}`}>
      <span
        className="mr-2 inline-block h-1.5 w-1.5 rounded-full align-middle"
        style={{ background: tone === "err" ? "#e5484d" : "#4cc38a" }}
      />
      {children}
    </p>
  );
}

const STATUS_COLOR: Record<string, string> = {
  ready: "#4cc38a",
  training: "#e5a93c",
  failed: "#e5484d",
  untrained: "#85858b",
};

export function ModelStatus({ status }: { status: string }) {
  const label = status === "ready" ? "Ready" : status === "training" ? "Training" : status === "failed" ? "Failed" : "Untrained";
  return (
    <span className="inline-flex items-center gap-2">
      <span className="h-1.5 w-1.5 rounded-full" style={{ background: STATUS_COLOR[status] ?? STATUS_COLOR.untrained }} />
      {label}
    </span>
  );
}

export function Dialog({
  title,
  children,
  actions,
  onClose,
}: {
  title: string;
  children: ReactNode;
  actions: ReactNode;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-[rgba(10,10,11,0.72)] p-4" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={title}
        className="panel flex w-full max-w-md flex-col gap-4 p-5"
        onMouseDown={(event) => event.stopPropagation()}
      >
        <h2 className="font-medium">{title}</h2>
        {children}
        <div className="flex justify-end gap-2">{actions}</div>
      </div>
    </div>
  );
}
