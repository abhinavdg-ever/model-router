import React, { useEffect, useState } from "react";

export const usd = (value) => (value == null ? "—" : `$${value < 0.01 ? value.toFixed(4) : value.toFixed(3)}`);
export const count = (n) => (n == null ? "—" : n.toLocaleString());

export const priceText = (m) => [
  m?.input_per_1m != null
    ? `$${m.input_per_1m} in / $${m.output_per_1m} out${m.cached_per_1m != null ? ` / $${m.cached_per_1m} cached` : ""} per 1M`
    : "no price in the config",
  m?.reasoning_effort ? `reasoning ${m.reasoning_effort}` : null,
].filter(Boolean).join(" · ");

export function ModelSelect({ models, value, onChange, allowDefault }) {
  const fallback = models.find((m) => m.default);
  const chosen = models.find((m) => m.model === value) || (!value ? fallback : null);
  return (
    <div className="model-pick">
      <select className="model-select" value={value} onChange={(e) => onChange(e.target.value)} aria-label="Model"
        title="The deployment that answers; USD per 1M input / output tokens">
        {allowDefault && <option value="">Default: {fallback ? fallback.model : "the service's"}</option>}
        {models.map((m) => (
          <option key={m.model} value={m.model}>
            {m.model}{m.default ? " (default)" : ""}{m.input_per_1m != null ? `  ·  $${m.input_per_1m} / $${m.output_per_1m}` : ""}
          </option>
        ))}
        {value && !models.some((m) => m.model === value) && <option value={value}>{value}</option>}
      </select>
      {chosen && <span className="model-price muted small">{priceText(chosen)}</span>}
    </div>
  );
}

export function Stats({ items }) {
  return (
    <div className="stats">
      {items.filter(Boolean).map(([label, value, bad], i) => (
        <React.Fragment key={label}>
          {i > 0 && <span className="stat-divider" />}
          <span>{label} <span className={`stat-value ${bad ? "bad" : ""}`}>{value}</span></span>
        </React.Fragment>
      ))}
    </div>
  );
}

export function Busy({ label }) {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setSeconds((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, []);
  return <div className="banner busy"><span className="spinner" aria-hidden="true" />{label} · {seconds}s</div>;
}

export function ViewSwitch({ view, onChange }) {
  return (
    <div className="seg" role="tablist" aria-label="Answer view">
      <button className={view === "table" ? "active" : ""} onClick={() => onChange("table")}>Table</button>
      <button className={view === "json" ? "active" : ""} onClick={() => onChange("json")}>Raw JSON</button>
    </div>
  );
}

export function RawJson({ value, filename = "response.json" }) {
  const [copied, setCopied] = useState(false);
  const text = JSON.stringify(value, null, 2);
  const copy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  };
  const download = () => {
    const url = URL.createObjectURL(new Blob([text], { type: "application/json" }));
    const a = Object.assign(document.createElement("a"), { href: url, download: filename });
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="raw-json">
      <div className="row tight raw-actions">
        <button className="ghost small-btn" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
        <button className="ghost small-btn" onClick={download}>Download</button>
      </div>
      <pre className="json raw">{text}</pre>
    </div>
  );
}

export function useView() {
  const [view, setView] = useState(() => localStorage.getItem("model-router-ui-view") || "table");
  const change = (v) => {
    localStorage.setItem("model-router-ui-view", v);
    setView(v);
  };
  return [view, change];
}

export function JsonBlock({ title, value, open = false }) {
  const [copied, setCopied] = useState(false);
  const text = typeof value === "string" ? value : JSON.stringify(value, null, 2);
  const copy = async () => {
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 1200);
  };
  return (
    <details className="json-block" open={open}>
      <summary>
        <span>{title}</span>
        <button type="button" className="ghost small-btn" onClick={(e) => { e.preventDefault(); copy(); }}>
          {copied ? "Copied" : "Copy"}
        </button>
      </summary>
      <pre className="json">{text}</pre>
    </details>
  );
}

export function ErrorBanner({ error }) {
  if (!error) return null;
  return <div className="banner error" role="alert">{error}</div>;
}
