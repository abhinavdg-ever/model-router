import React, { useEffect, useMemo, useState } from "react";
import { inclusion, openSopFile } from "./api.js";
import { EHRS } from "./ehrs.js";
import { Busy, count, ErrorBanner, ModelSelect, RawJson, Stats, usd, useView, ViewSwitch } from "./common.jsx";

const SAMPLE_FILES = import.meta.glob("../../inclusion_api/samples/*.json", { eager: true, import: "default" });
const SAMPLES = Object.entries(SAMPLE_FILES)
  .sort(([a], [b]) => a.localeCompare(b))
  .map(([path, body]) => {
    const [ehr, ...rest] = path.split("/").pop().replace(/^\d+_|\.json$/g, "").split("_");
    const name = { cerner: "Cerner", athena: "athenaOne", elation: "Elation", ecw: "eCW" }[ehr] || ehr;
    return { label: `${name} · ${rest.join(" ").replace(/\b(hcsc|hedis)\b/g, (w) => w.toUpperCase())}`, body };
  });

const ROI_TYPES = ["Continued Care", "Transition of Care", "Health Insurance", "Patient/Individual", "Others",
  "Workers Compensation", "Disability", "Attorney", "Life Insurance", "HITECH", "Subpoena", "Government"];
const MASTERS = { "document_types.json": "Document types", "request_types.json": "Date matrix", "bot_format.json": "Bot JSON" };
const LEVELS = ["Request", "General", "EHR", "Facility", "Client"];

const blankPatient = (n) => ({ patientRef: `P${n}`, patientId: "", firstName: "", lastName: "", dateOfBirth: "", datesOfService: [] });
const EMPTY = {
  requestId: "UI-1", ehr: "33333333", facility: { facilityId: "", facilityName: "" }, serviceNote: "",
  patients: [blankPatient(1)],
};

function sopRow(path, ehrId) {
  const parts = path.split("/");
  const file = parts[parts.length - 1];
  let level = "Request";
  if (parts[0] === "general") level = "General";
  else if (parts.includes("clients")) level = "Client";
  else if (parts.includes("facilities")) level = "Facility";
  else if (parts.length > 1 && (parts[0] === ehrId || /^\d+$/.test(parts[0]))) level = "EHR";
  const [name, entry] = file.split(": ");   // a JSON SOP with several entries: "rules.json: Labs"
  return { path, level, file: name, entry, kind: MASTERS[name] || "SOP" };
}

function dates(d) {
  if (d.dosSpecificDates?.length) return d.dosSpecificDates.join(", ");
  if (d.dosFrom || d.dosTo) return <><div>{d.dosFrom || "…"}</div><div className="muted">→ {d.dosTo || "…"}</div></>;
  return "—";
}

function Subtypes({ items }) {
  const [all, setAll] = useState(false);
  if (!items?.length) return <span className="muted">—</span>;
  const shown = all ? items : items.slice(0, 4);
  return (
    <div className="chips">
      {shown.map((s) => <span key={s} className="chip">{s}</span>)}
      {items.length > 4 && (
        <button className="link-btn small" onClick={() => setAll(!all)}>{all ? "less" : `+${items.length - 4} more`}</button>
      )}
    </div>
  );
}

export function SopPreview({ path, onClose }) {
  const [file, setFile] = useState(null);
  const [error, setError] = useState("");
  useEffect(() => {
    const close = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", close);
    inclusion(`/v1/sops/preview?path=${encodeURIComponent(path)}`).then(setFile).catch((e) => setError(
      e.message === "Not Found" ? "This inclusion_api has no SOP preview yet: restart it to load the new code" : e.message));
    return () => window.removeEventListener("keydown", close);
  }, [path]);
  const open = () => openSopFile(path).catch((e) => setError(e.message));
  return (
    <div className="overlay" onClick={onClose}>
      <aside className="drawer" role="dialog" aria-label={`SOP ${path}`} onClick={(e) => e.stopPropagation()}>
        <div className="drawer-head">
          <div className="drawer-title">
            <strong>{path.split("/").pop()}</strong>
            <code className="small muted">sops/{path}</code>
          </div>
          <div className="row tight">
            <button className="ghost small-btn" onClick={open}>{file?.original ? "Open original" : "Open in new tab"}</button>
            <button className="ghost small-btn" onClick={onClose} aria-label="Close">✕</button>
          </div>
        </div>
        {error && <div className="banner error">{error}</div>}
        {!file && !error && <div className="banner busy"><span className="spinner" aria-hidden="true" />Loading</div>}
        {file && (
          <>
            <p className="hint">{file.type.toUpperCase()} · {(file.bytes / 1024).toFixed(1)} KB{file.original ? " · the text the model reads" : ""}</p>
            <pre className="json drawer-body">{file.content}</pre>
          </>
        )}
      </aside>
    </div>
  );
}

function SopPanel({ files, ehrId }) {
  const [open, setOpen] = useState(null);
  const rows = files.map((f) => sopRow(f, ehrId)).sort((a, b) => LEVELS.indexOf(a.level) - LEVELS.indexOf(b.level));
  return (
    <div className="sop-panel">
      <h3>SOPs applied <span className="tab-count">{rows.length}</span></h3>
      {rows.length === 0 ? <p className="hint">No SOP files for this EHR, facility or client.</p> : (
        <div className="table-wrap">
          <table className="sop-table">
            <tbody>
              {rows.map((r) => (
                <tr key={r.path} className={r.kind === "SOP" ? "" : "master"}>
                  <td className="col-level"><span className={`level level-${r.level.toLowerCase()}`}>{r.level}</span></td>
                  <td>
                    {r.level === "Request" ? <span className="sop-path">{r.path}</span> : (
                      <a href={`#sop=${encodeURIComponent(r.path)}`} className="sop-path"
                        onClick={(e) => { e.preventDefault(); setOpen(r.path.split(": ")[0]); }}>
                        sops/{r.path.split(": ")[0]}
                      </a>
                    )}
                    {r.entry && <span className="muted small"> · entry “{r.entry}”</span>}
                  </td>
                  <td className="col-kind muted small">{r.kind === "SOP" ? "SOP" : `${r.kind} (master)`}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {open && <SopPreview path={open} onClose={() => setOpen(null)} />}
    </div>
  );
}

function PatientResult({ p, retrievalType, ehrId, botFormat }) {
  const fhir = retrievalType === "fhir";
  const why = useMemo(() => {
    const out = {};
    for (const row of p.inclusion || []) out[row.documentType] ??= row;
    return out;
  }, [p]);
  const excluded = useMemo(() => {
    const seen = new Set();
    return (p.exclusion || []).filter((r) => !seen.has(r.documentType) && seen.add(r.documentType));
  }, [p]);

  return (
    <div className="tab-panel">
      {p.error && <div className="banner error">{p.error.kind}: {p.error.message}</div>}
      {p.needsReview?.length > 0 && (
        <div className="banner warn gaps"><div><strong>Needs review</strong><ul>{p.needsReview.map((n) => <li key={n}>{n}</li>)}</ul></div></div>
      )}

      <div className="dos-box">
        <div>
          <span className="label">Dates of service</span>
          <div className="dos-value mono">
            {p.dosSpecificDates?.length ? p.dosSpecificDates.join(", ") : p.dosFrom || p.dosTo ? `${p.dosFrom || "…"} → ${p.dosTo || "…"}` : "No dates"}
          </div>
        </div>
        <span className="chip">from {p.dosSource.replace("_", " ")}</span>
        {p.dosRule && <p className="hint dos-rule">{p.dosRule}</p>}
      </div>

      <SopPanel files={p.sopDocuments || []} ehrId={ehrId} />

      <h3>Documents to retrieve <span className="tab-count">{p.documents.length}</span></h3>
      {p.documents.length === 0 ? <p className="hint">Nothing to retrieve.</p> : (
        <div className="table-wrap">
          <table className="doc-table result-table">
            <thead>
              <tr>
                <th className="col-type">Document type</th>
                <th className="col-codes">{fhir ? "LOINC" : "Tabs"}</th>
                <th>Subtypes</th>
                <th className="col-special">Special instructions</th>
                <th className="col-dates">Dates</th>
              </tr>
            </thead>
            <tbody>
              {p.documents.map((d) => {
                const row = why[d.documentType];
                return (
                  <tr key={d.documentType}>
                    <td>
                      <strong>{d.documentType}</strong>
                      {row?.reason && <div className="muted small why">{row.reason}{row.sopReference && <> · <em>{row.sopReference}</em></>}</div>}
                    </td>
                    <td className="mono">
                      {(fhir ? d.loincCodes : d.tabs).length ? (fhir ? d.loincCodes : d.tabs).map((c) => <div key={c}>{c}</div>) : <span className="muted">—</span>}
                    </td>
                    <td><Subtypes items={d.subtypes} /></td>
                    <td>
                      {d.specialInstructions && <span className="special">{d.specialInstructions}</span>}
                      {d.instructions && <div className="small muted standing">{d.instructions}</div>}
                      {d.excludeKeywords?.length > 0 && (
                        <div className="small muted standing">Leave out titles with: {d.excludeKeywords.join(", ")}</div>
                      )}
                      {!d.specialInstructions && !d.instructions && !d.excludeKeywords?.length && <span className="muted">—</span>}
                    </td>
                    <td className="mono small">{dates(d)}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {excluded.length > 0 && (
        <details className="excluded">
          <summary><h3>Not retrieved <span className="tab-count">{excluded.length}</span></h3></summary>
          <div className="table-wrap">
            <table className="doc-table">
              <thead><tr><th className="col-type">Document type</th><th>Why</th><th className="col-ref">SOP</th></tr></thead>
              <tbody>
                {excluded.map((r) => (
                  <tr key={r.documentType} className="off-row">
                    <td>{r.documentType}</td><td className="small">{r.reason}</td><td className="small muted">{r.sopReference || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}

      {p.botPayload && (
        <div className="bot-json">
          <h3>Bot JSON <span className="muted small bot-source">from <code>sops/{botFormat}</code> · ID and password are left for the bot</span></h3>
          <RawJson value={p.botPayload} filename={`bot-${p.requestId.replace(/[^\w.-]+/g, "_")}.json`} />
        </div>
      )}

      <div className="row">
        <Stats items={[["Model", p.model], ["Tokens", count(p.usage?.total_tokens)], ["Cost", usd(p.cost?.usd)],
          Object.keys(p.redactionCounts || {}).length ? ["Redacted", Object.entries(p.redactionCounts).map(([k, v]) => `${k} ${v}`).join(", ")] : null,
          ["Request ID", p.requestId]]} />
      </div>
    </div>
  );
}

function PatientsEditor({ patients, onChange }) {
  const set = (i, key, value) => onChange(patients.map((p, j) => (j === i ? { ...p, [key]: value } : p)));
  return (
    <div className="table-wrap">
      <table className="patients-table">
        <thead>
          <tr><th>Ref</th><th>First name</th><th>Last name</th><th>Date of birth</th><th>MRN</th><th>Dates of service (comma-separated)</th><th className="narrow" /></tr>
        </thead>
        <tbody>
          {patients.map((p, i) => (
            <tr key={i}>
              <td><input value={p.patientRef || ""} onChange={(e) => set(i, "patientRef", e.target.value)} className="w-ref" /></td>
              <td><input value={p.firstName || ""} onChange={(e) => set(i, "firstName", e.target.value)} /></td>
              <td><input value={p.lastName || ""} onChange={(e) => set(i, "lastName", e.target.value)} /></td>
              <td><input type="date" value={p.dateOfBirth || ""} onChange={(e) => set(i, "dateOfBirth", e.target.value)} /></td>
              <td><input value={p.patientId || ""} onChange={(e) => set(i, "patientId", e.target.value)} /></td>
              <td>
                <input value={(p.datesOfService || []).join(", ")} placeholder="YYYY-MM-DD, YYYY-MM-DD"
                  onChange={(e) => set(i, "datesOfService", e.target.value.split(",").map((s) => s.trim()).filter(Boolean))} />
              </td>
              <td>
                <button className="ghost small-btn" disabled={patients.length === 1} title="Remove patient"
                  onClick={() => onChange(patients.filter((_, j) => j !== i))}>✕</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RequestForm({ body, setBody }) {
  const set = (key, value) => setBody((b) => {
    const next = { ...b };
    if (value === "" || value == null) delete next[key];
    else next[key] = value;
    return next;
  });
  const ehr = EHRS.find((e) => e.id === body.ehr);
  const facility = body.facility || {};
  const client = body.project?.clientName || "";
  const range = body.dateRange || {};
  const setRange = (key, value) => {
    const next = { ...range, [key]: value || undefined };
    set("dateRange", next.from || next.to ? next : null);
  };

  return (
    <>
      <div className="form-grid">
        <label className="field">
          <span className="label">EHR</span>
          <input list="ehrs" value={body.ehr || ""} onChange={(e) => set("ehr", e.target.value)} placeholder="33333333 or cerner" />
          <datalist id="ehrs">{EHRS.map((e) => <option key={e.id} value={e.id}>{e.name}</option>)}</datalist>
          <span className="small muted">{ehr ? ehr.name : "Any EHR ID or name"}</span>
        </label>
        <label className="field">
          <span className="label">Facility ID</span>
          <input list="facilities" value={facility.facilityId || ""} onChange={(e) => {
            const known = ehr?.facilities.find((f) => f.id === e.target.value);
            set("facility", { ...facility, facilityId: e.target.value, ...(known ? { facilityName: known.name } : {}) });
          }} />
          <datalist id="facilities">{(ehr?.facilities || []).map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}</datalist>
          <span className="small muted">{facility.facilityName || "Optional"}</span>
        </label>
        <label className="field">
          <span className="label">Client</span>
          <input list="clients" value={client} onChange={(e) => set("project", e.target.value ? { ...(body.project || {}), clientName: e.target.value } : null)} />
          <datalist id="clients">{(ehr?.clients || []).map((c) => <option key={c} value={c} />)}</datalist>
          <span className="small muted">Optional; its SOPs win</span>
        </label>
        <label className="field">
          <span className="label">Retrieval</span>
          <select value={body.retrievalType || ""} onChange={(e) => set("retrievalType", e.target.value)}>
            <option value="">From the SOP folder</option>
            <option value="fhir">FHIR</option>
            <option value="browser">Browser</option>
          </select>
        </label>
        <label className="field">
          <span className="label">Request type</span>
          <select value={body.requestType || ""} onChange={(e) => set("requestType", e.target.value)}>
            <option value="">Not given (5 years)</option>
            {ROI_TYPES.map((t) => <option key={t}>{t}</option>)}
          </select>
        </label>
        <label className="field">
          <span className="label">Order date</span>
          <input type="date" value={body.orderDate || ""} onChange={(e) => set("orderDate", e.target.value)} />
          <span className="small muted">Default today</span>
        </label>
        <label className="field">
          <span className="label">Date range from</span>
          <input type="date" value={range.from || ""} onChange={(e) => setRange("from", e.target.value)} />
        </label>
        <label className="field">
          <span className="label">Date range to</span>
          <input type="date" value={range.to || ""} onChange={(e) => setRange("to", e.target.value)} />
        </label>
        <label className="field">
          <span className="label">Request ID</span>
          <input value={body.requestId || ""} onChange={(e) => set("requestId", e.target.value)} />
        </label>
      </div>

      <div className="field">
        <div className="field-head"><label htmlFor="roi-note">Service note</label></div>
        <textarea id="roi-note" rows={3} value={body.serviceNote || ""} onChange={(e) => set("serviceNote", e.target.value)}
          placeholder="e.g. Please send the most recent EKG and the last discharge summary." />
      </div>

      <div className="field">
        <div className="field-head">
          <label>Patients</label>
          <button className="ghost small-btn" onClick={() => set("patients", [...body.patients, blankPatient(body.patients.length + 1)])}>+ Add patient</button>
        </div>
        <PatientsEditor patients={body.patients || []} onChange={(p) => set("patients", p)} />
      </div>
    </>
  );
}

// The request string as intake sends it: a JSON object, or that object JSON-encoded once more ("{\"requestId\": ...}")
function parseRequest(text) {
  let value = JSON.parse(text);
  if (typeof value === "string") value = JSON.parse(value);
  if (typeof value !== "object" || value === null || Array.isArray(value)) throw new Error("the request must be a JSON object");
  return { patients: [], ...value };
}

const FIRST = SAMPLES[1]?.body || EMPTY;

export default function InclusionPage({ models, onAuthError }) {
  const [body, setBody] = useState(FIRST);
  const [mode, setMode] = useState("json");
  const [jsonText, setJsonText] = useState(() => JSON.stringify(FIRST, null, 2));
  const [jsonError, setJsonError] = useState("");
  const [answer, setAnswer] = useState(null);
  const [patientIndex, setPatientIndex] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [view, setView] = useView();

  const switchMode = (next) => {
    if (next === "json") setJsonText(JSON.stringify(body, null, 2));
    if (next === "form" && jsonError) return;
    setMode(next);
  };
  const editJson = (text) => {
    setJsonText(text);
    try {
      setBody(parseRequest(text));
      setJsonError("");
    } catch (e) {
      setJsonError(e.message);
    }
  };
  const load = (sample) => {
    setBody(sample);
    setJsonText(JSON.stringify(sample, null, 2));
    setJsonError("");
  };

  const send = async () => {
    setBusy(true);
    setError("");
    setAnswer(null);
    try {
      const res = await inclusion("/v1/inclusion-exclusion", { method: "POST", body });
      setAnswer({ res, ehr: body.ehr });
      setPatientIndex(0);
    } catch (e) {
      onAuthError(e);
      setError(e.message);
    } finally {
      setBusy(false);
    }
  };

  const res = answer?.res;
  const patient = res?.patients[patientIndex];

  return (
    <div className="stack">
      <section className="card request-card">
        <div className="card-head">
          <h2><span className="num">1</span>Record Retrieval Request</h2>
          <div className="model-row">
            <ModelSelect models={models} value={body.model || ""} allowDefault
              onChange={(m) => setBody((b) => { const next = { ...b, model: m }; if (!m) delete next.model; return next; })} />
            <div className="seg">
              <button className={mode === "json" ? "active" : ""} onClick={() => switchMode("json")}>JSON</button>
              <button className={mode === "form" ? "active" : ""} onClick={() => switchMode("form")} disabled={Boolean(jsonError)}
                title={jsonError ? "Fix the request string first" : "Edit the same request as a form"}>Form</button>
            </div>
          </div>
        </div>

        <div className="row tight samples">
          <span className="label">Samples</span>
          {SAMPLES.map((s) => (
            <button key={s.label} className={`ghost ${body.requestId === s.body.requestId ? "active" : ""}`} onClick={() => load(s.body)}>{s.label}</button>
          ))}
          <button className="ghost" onClick={() => load(EMPTY)}>Blank</button>
        </div>

        {mode === "form" ? <RequestForm body={body} setBody={setBody} /> : (
          <div className="field">
            <div className="field-head">
              <label htmlFor="request-string">Request string (JSON)</label>
              <div className="row tight">
                <span className="hint">Paste the record retrieval request as intake sends it</span>
                <button className="ghost small-btn" onClick={() => { setJsonText(""); setJsonError("Paste a request"); }}>Clear</button>
                <button className="ghost small-btn" disabled={Boolean(jsonError)} onClick={() => setJsonText(JSON.stringify(body, null, 2))}>Format</button>
              </div>
            </div>
            <textarea id="request-string" className="json-editor" rows={22} spellCheck={false} value={jsonText}
              placeholder='{"requestId": "...", "ehr": "33333333", "patients": [...], "serviceNote": "..."}'
              onChange={(e) => editJson(e.target.value)} />
            {jsonError && <p className="small warn-text">{jsonText.trim() ? `Not a valid request: ${jsonError}` : "Paste a request"}</p>}
          </div>
        )}

        <div className="row actions">
          <button className="primary" onClick={send} disabled={busy || Boolean(jsonError) || !body.serviceNote || !body.patients?.length}>
            Decide inclusion / exclusion
          </button>
          <span className="hint">POST /v1/inclusion-exclusion · the service note and patient details are redacted before the model call</span>
        </div>
      </section>

      {busy && <Busy label={`Reading the SOPs and the service note for ${body.patients.length} patient${body.patients.length === 1 ? "" : "s"}`} />}
      <ErrorBanner error={error} />

      {res && (
        <section className="card">
          <div className="card-head">
            <h2><span className="num">2</span>Answer</h2>
            <ViewSwitch view={view} onChange={setView} />
          </div>
          {view === "json" ? <RawJson value={res} /> : (<>
          <div className="summary">
            <div className="summary-text">
              <div className="row tight">
                <span className={`chip ${res.ok ? "ok" : "warn"}`}>{res.ok ? "Every patient answered" : "Some patients failed"}</span>
                {res.retrievalType && <span className="chip mono">{res.retrievalType === "fhir" ? "FHIR" : "Browser"}</span>}
                {res.ehr && <span className="chip mono">EHR {res.ehr}</span>}
                {res.stored && (
                  <span className={`chip ${res.stored.error ? "warn" : "ok"}`} title={res.stored.error || res.stored.ids.join(", ")}>
                    {res.stored.error ? `Not saved to ${res.stored.container}` : `Saved to ${res.stored.container} · ${res.stored.ids.length}`}
                  </span>
                )}
              </div>
              <Stats items={[["Patients", res.patients.length], ["Tokens", count(res.totalUsage?.total_tokens)], ["Cost", usd(res.totalCost?.usd)]]} />
            </div>
          </div>

          {res.patients.length > 1 && (
            <div className="tabs" role="tablist">
              {res.patients.map((p, i) => (
                <button key={p.requestId} role="tab" className={`tab ${i === patientIndex ? "active" : ""} ${p.ok ? "" : "error"}`} onClick={() => setPatientIndex(i)}>
                  {p.patientRef || `Patient ${i + 1}`} <span className="tab-count">{p.documents.length}</span>
                </button>
              ))}
            </div>
          )}
          {patient && <PatientResult key={patient.requestId} p={patient} retrievalType={res.retrievalType} ehrId={answer.ehr} botFormat={res.botFormat} />}
          </>)}
        </section>
      )}
    </div>
  );
}
