import React, { useEffect, useState } from "react";
import { router } from "./api.js";
import { Busy, count, ErrorBanner, JsonBlock, ModelSelect, RawJson, Stats, usd, useView, ViewSwitch } from "./common.jsx";

const SUMMARY_SCHEMA = {
  type: "object",
  properties: {
    document_types: { type: "array", items: { type: "string" } },
    date_from: { type: ["string", "null"] },
    date_to: { type: ["string", "null"] },
    special_instructions: { type: ["string", "null"] },
  },
  required: ["document_types", "date_from", "date_to", "special_instructions"],
};

const TICKET_SCHEMA = {
  type: "object",
  properties: {
    category: { type: "string", enum: ["billing", "access", "bug", "feature request", "other"] },
    priority: { type: "string", enum: ["low", "medium", "high"] },
    summary: { type: "string" },
    next_step: { type: "string" },
  },
  required: ["category", "priority", "summary", "next_step"],
};

const SAMPLES = {
  "Summarise": {
    system: "Summarise the text in three short bullet points, then one line with any decision or deadline.",
    user: "Team update: the new intake form goes live on Monday. Training sessions are on Thursday and Friday at 10am. "
      + "Old forms will be accepted until the end of the month, after which they will be returned. Questions go to the operations channel.",
  },
  "Classify a ticket": {
    system: "Classify the support ticket and suggest the next step.",
    user: "Hi, since this morning I can't log in to the portal. It says my account is locked, and I have a client deadline at 3pm today.",
    schema: TICKET_SCHEMA,
  },
  "Rewrite": {
    system: "Rewrite the text in plain, friendly English in under 60 words. Keep every fact.",
    user: "Please be advised that, pursuant to our updated policy, all requests must henceforth be submitted no later than five (5) business days prior to the requested date of completion.",
  },
  "Read a service note": {
    system: "Read the record request. List the document types asked for, the date range (YYYY-MM-DD) and any special instruction such as 'most recent only'.",
    user: "Patient John Carter, DOB 03/14/1961, MRN 448812. Please send the most recent EKG and all discharge summaries from 1/1/2025 to date.",
    phi: { firstname: "John", lastname: "Carter", dob: "1961-03-14", mrn: "448812" },
    schema: SUMMARY_SCHEMA,
  },
  "Apply an SOP": {
    system: "Answer from the SOP only, in two sentences.",
    user: "Should we send the consent form for Maria Lopez?",
    phi: { firstname: "Maria", lastname: "Lopez" },
    documents: [{ title: "Release SOP", content: "1. Send clinical notes, labs and imaging.\n2. Never send consent forms, invoices or patient education." }],
  },
  "LOINC lookup": {
    system: "You are a clinical coding assistant. Answer with the LOINC code and its name.",
    user: "Which LOINC code is HbA1c?",
  },
};

const PHI_FIELDS = [["firstname", "First name"], ["lastname", "Last name"], ["dob", "Date of birth"], ["mrn", "MRN"]];

function compact(phi) {
  const out = Object.fromEntries(Object.entries(phi).filter(([, v]) => v));
  return Object.keys(out).length ? out : null;
}

export default function RouterPage({ models, onAuthError }) {
  const [model, setModel] = useState("");
  // the service's default model, once the list arrives
  useEffect(() => {
    if (!model && models.length) setModel((models.find((m) => m.default) || models[0]).model);
  }, [models]);
  const [system, setSystem] = useState(SAMPLES.Summarise.system);
  const [user, setUser] = useState(SAMPLES.Summarise.user);
  const [phi, setPhi] = useState({});
  const [documents, setDocuments] = useState([]);
  const [schemaText, setSchemaText] = useState("");
  const [temperature, setTemperature] = useState("0");
  const [maxTokens, setMaxTokens] = useState("1024");
  const [restore, setRestore] = useState(false);
  const [busy, setBusy] = useState("");
  const [error, setError] = useState("");
  const [answer, setAnswer] = useState(null);
  const [preview, setPreview] = useState(null);
  const [view, setView] = useView();

  const load = (name) => {
    const s = SAMPLES[name];
    setSystem(s.system);
    setUser(s.user);
    setPhi(s.phi || {});
    setDocuments(s.documents || []);
    setSchemaText(s.schema ? JSON.stringify(s.schema, null, 2) : "");
  };

  let schema = null;
  let schemaError = "";
  if (schemaText.trim()) {
    try {
      schema = JSON.parse(schemaText);
    } catch (e) {
      schemaError = e.message;
    }
  }

  const go = async (label, fn) => {
    setBusy(label);
    setError("");
    try {
      await fn();
    } catch (e) {
      onAuthError(e);
      setError(e.message);
    } finally {
      setBusy("");
    }
  };

  const run = () => go(`Calling ${model}`, async () => {
    setAnswer(null);
    setPreview(null);
    const body = {
      model, system, user, documents: documents.filter((d) => d.content.trim()), phi: compact(phi),
      response_schema: schema, restore_phi: restore,
      ...(temperature === "" ? {} : { temperature: Number(temperature) }),
      ...(maxTokens === "" ? {} : { max_tokens: Number(maxTokens) }),
    };
    setAnswer(await router("/v1/run", { method: "POST", body }));
    setPreview(null);
  });

  const redact = () => go("Redacting locally", async () => {
    setAnswer(null);
    setPreview(null);
    setPreview(await router("/v1/redact", { method: "POST", body: { text: user, phi: compact(phi) } }));
  });

  const setDoc = (i, key, value) => setDocuments(documents.map((d, j) => (j === i ? { ...d, [key]: value } : d)));

  return (
    <div className="stack">
      <section className="card request-card">
        <div className="card-head">
          <h2><span className="num">1</span>Model call</h2>
          <div className="model-row">
            <ModelSelect models={models} value={model} onChange={setModel} />
          </div>
        </div>

        <div className="row tight samples">
          <span className="label">Samples</span>
          {Object.keys(SAMPLES).map((k) => (
            <button key={k} className={`ghost ${user === SAMPLES[k].user ? "active" : ""}`} onClick={() => load(k)}>{k}</button>
          ))}
        </div>

        <div className="field">
          <div className="field-head"><label htmlFor="system">System</label><span className="hint">Instructions. Not redacted: keep PHI out</span></div>
          <textarea id="system" rows={2} value={system} onChange={(e) => setSystem(e.target.value)} />
        </div>
        <div className="field">
          <div className="field-head"><label htmlFor="user">User</label><span className="hint">The note or question. Redacted</span></div>
          <textarea id="user" rows={4} value={user} onChange={(e) => setUser(e.target.value)} />
        </div>

        <div className="field">
          <div className="field-head"><label>Patient details</label><span className="hint">Known values, so they are always found and redacted</span></div>
          <div className="form-grid four">
            {PHI_FIELDS.map(([key, label]) => (
              <label key={key} className="field">
                <span className="label">{label}</span>
                <input value={phi[key] || ""} onChange={(e) => setPhi({ ...phi, [key]: e.target.value })} />
              </label>
            ))}
          </div>
        </div>

        <div className="field">
          <div className="field-head">
            <label>Documents</label>
            <div className="row tight">
              <span className="hint">SOPs and policies. Not redacted</span>
              <button className="ghost small-btn" onClick={() => setDocuments([...documents, { title: `SOP ${documents.length + 1}`, content: "" }])}>+ Add document</button>
            </div>
          </div>
          {documents.map((d, i) => (
            <div key={i} className="doc-editor">
              <div className="row tight">
                <input value={d.title} onChange={(e) => setDoc(i, "title", e.target.value)} className="grow" aria-label="Title" />
                <button className="ghost small-btn" onClick={() => setDocuments(documents.filter((_, j) => j !== i))}>Remove</button>
              </div>
              <textarea rows={3} value={d.content} onChange={(e) => setDoc(i, "content", e.target.value)} aria-label="Content" />
            </div>
          ))}
        </div>

        <details className="field options" open={Boolean(schemaText)}>
          <summary className="label">Answer format and options</summary>
          <div className="form-grid">
            <label className="field">
              <span className="label">Temperature</span>
              <input value={temperature} onChange={(e) => setTemperature(e.target.value)} inputMode="decimal" />
            </label>
            <label className="field">
              <span className="label">Max tokens</span>
              <input value={maxTokens} onChange={(e) => setMaxTokens(e.target.value)} inputMode="numeric" />
            </label>
            <label className="check field-check">
              <input type="checkbox" checked={restore} onChange={(e) => setRestore(e.target.checked)} />
              Put real values back into the answer
            </label>
          </div>
          <div className="field-head"><span className="label">Response schema (JSON Schema; empty for plain text)</span>
            <div className="row tight">
              <button className="ghost small-btn" onClick={() => setSchemaText(JSON.stringify(SUMMARY_SCHEMA, null, 2))}>Example</button>
              <button className="ghost small-btn" onClick={() => setSchemaText("")}>Plain text</button>
            </div>
          </div>
          <textarea className="json-editor" rows={8} spellCheck={false} value={schemaText} onChange={(e) => setSchemaText(e.target.value)} />
          {schemaError && <p className="small warn-text">Not valid JSON: {schemaError}</p>}
        </details>

        <div className="row actions">
          <button className="primary" onClick={run} disabled={Boolean(busy) || !model || !user.trim() || Boolean(schemaError)}>Run</button>
          <button className="ghost" onClick={redact} disabled={Boolean(busy) || !user.trim()}>Preview redaction</button>
          <span className="hint">Preview runs locally; nothing is sent to a model</span>
        </div>
      </section>

      {busy && <Busy label={busy} />}
      <ErrorBanner error={error} />

      {preview && (
        <section className="card">
          <div className="card-head"><h2><span className="num">2</span>Redaction preview</h2><ViewSwitch view={view} onChange={setView} /></div>
          {view === "json" ? <RawJson value={preview} /> : (<>
          <div className="row tight">
            {Object.entries(preview.counts).map(([k, v]) => <span key={k} className="chip">{k} · {v}</span>)}
            {!preview.spans.length && <span className="chip">Nothing found</span>}
          </div>
          <pre className="json sent">{preview.text}</pre>
          </>)}
        </section>
      )}

      {answer && (
        <section className="card">
          <div className="card-head"><h2><span className="num">2</span>Answer</h2><ViewSwitch view={view} onChange={setView} /></div>
          {view === "json" ? <RawJson value={answer} /> : (<>
          <div className="summary">
            <div className="summary-text">
              <div className="row tight">
                <span className={`chip ${answer.ok ? "ok" : "warn"}`}>{answer.ok ? "OK" : `Failed: ${answer.error?.kind}`}</span>
                <span className="chip mono">{answer.model}</span>
                <span className="chip">{answer.provider}</span>
                {answer.truncated && <span className="chip warn">Truncated</span>}
              </div>
              <Stats items={[
                ["Input", count(answer.usage.input_tokens)], ["Output", count(answer.usage.output_tokens)],
                answer.usage.cached_tokens ? ["Cached", count(answer.usage.cached_tokens)] : null,
                ["Cost", usd(answer.cost.usd)], ["Latency", `${(answer.latency_ms / 1000).toFixed(1)}s`],
                ["Attempts", answer.attempts], ["Request ID", answer.request_id]]} />
            </div>
          </div>
          {answer.error && <div className="banner error">{answer.error.kind}: {answer.error.message}</div>}

          {answer.parsed && (
            <>
              <h3>Structured answer</h3>
              <ParsedTable value={answer.parsed} />
            </>
          )}
          {answer.text && !answer.parsed && (
            <>
              <h3>Answer</h3>
              <pre className="json answer">{answer.text}</pre>
            </>
          )}

          <h3>Redaction</h3>
          <div className="row tight">
            {Object.entries(answer.redaction.counts).map(([k, v]) => <span key={k} className="chip">{k} · {v}</span>)}
            {!answer.redaction.total && <span className="chip">Nothing redacted</span>}
          </div>
          {answer.redaction.sent?.length > 0 && <JsonBlock title="Exactly what was sent to the model" value={answer.redaction.sent.map((m) => `[${m.role}]\n${m.content}`).join("\n\n")} />}
          </>)}
        </section>
      )}
    </div>
  );
}

function ParsedTable({ value }) {
  if (typeof value !== "object" || value === null || Array.isArray(value)) return <pre className="json">{JSON.stringify(value, null, 2)}</pre>;
  return (
    <div className="table-wrap">
      <table>
        <tbody>
          {Object.entries(value).map(([k, v]) => (
            <tr key={k}>
              <th className="key-col">{k.replaceAll("_", " ")}</th>
              <td>
                {Array.isArray(v) && v.every((x) => typeof x !== "object")
                  ? <div className="chips">{v.length ? v.map((x) => <span key={String(x)} className="chip">{String(x)}</span>) : <span className="muted">none</span>}</div>
                  : v === null ? <span className="muted">—</span>
                  : typeof v === "object" ? <pre className="json">{JSON.stringify(v, null, 2)}</pre>
                  : k.includes("instruction") ? <span className="special">{String(v)}</span> : String(v)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
