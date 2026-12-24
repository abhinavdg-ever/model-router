import React, { useEffect, useState } from "react";
import { inclusion } from "./api.js";
import { EHRS } from "./ehrs.js";
import { ErrorBanner, RawJson, useView, ViewSwitch } from "./common.jsx";
import { SopPreview } from "./InclusionPage.jsx";

const level = (source) => (source.includes("/clients/") ? "Client" : source.includes("/facilities/") ? "Facility" : "EHR");

function List({ items, limit = 6 }) {
  const [all, setAll] = useState(false);
  if (!items?.length) return <span className="muted">—</span>;
  const more = items.length - limit;
  return (
    <span className="small">
      {(all || more <= 0 ? items : items.slice(0, limit)).join(", ")}
      {more > 0 && <button className="link-btn small" onClick={() => setAll(!all)}>{all ? " less" : ` +${more} more`}</button>}
    </span>
  );
}

export default function DocumentTypesPage({ onAuthError }) {
  const [ehr, setEhr] = useState(EHRS[0].id);
  const [facility, setFacility] = useState("");
  const [client, setClient] = useState("");
  const [list, setList] = useState(null);
  const [error, setError] = useState("");
  const [filter, setFilter] = useState("");
  const [preview, setPreview] = useState(null);
  const [view, setView] = useView();
  const known = EHRS.find((e) => e.id === ehr);

  useEffect(() => {
    const query = new URLSearchParams({ ehr, ...(facility && { facilityId: facility }), ...(client && { client }) });
    setError("");
    inclusion(`/v1/document-types?${query}`).then(setList).catch((e) => {
      onAuthError(e);
      setList(null);
      setError(e.message === "Not Found" ? "This inclusion_api has no /v1/document-types yet: restart it to load the new code" : e.message);
    });
  }, [ehr, facility, client]);

  const pickEhr = (id) => {
    setEhr(id);
    setFacility("");
    setClient("");
  };
  const words = filter.trim().toLowerCase();
  const shown = (list?.items || []).filter((i) => !words
    || [i.name, i.category, ...i.subtypes, ...i.loinc].some((v) => v.toLowerCase().includes(words)));
  const browser = list?.retrieval_type === "browser";

  return (
    <div className="stack">
      <section className="card">
        <div className="card-head">
          <h2>Document types{browser ? " (tabs)" : ""}</h2>
          <ViewSwitch view={view} onChange={setView} />
        </div>
        <p className="hint">
          The EHR's <code>document_types.json</code> is the full list. A facility or client file changes items of it by name;
          pick one to see the list a request there uses.
        </p>
        <div className="row tight samples">
          {EHRS.map((e) => (
            <button key={e.id} className={`ghost ${e.id === ehr ? "active" : ""}`} data-ehr={e.id} onClick={() => pickEhr(e.id)}>{e.name}</button>
          ))}
        </div>
        <div className="types-controls">
          {known?.facilities?.length > 0 && (
            <select value={facility} onChange={(e) => { setFacility(e.target.value); setClient(""); }} aria-label="Facility">
              <option value="">Every facility</option>
              {known.facilities.map((f) => <option key={f.id} value={f.id}>{f.name} ({f.id})</option>)}
            </select>
          )}
          {facility && known?.clients?.length > 0 && (
            <select value={client} onChange={(e) => setClient(e.target.value)} aria-label="Client">
              <option value="">Every client</option>
              {known.clients.map((c) => <option key={c} value={c}>{c}</option>)}
            </select>
          )}
          <input type="search" placeholder="Filter by name, category, subtype or LOINC" value={filter}
            onChange={(e) => setFilter(e.target.value)} aria-label="Filter" />
        </div>
        <ErrorBanner error={error} />
        {list && (
          <div className="row tight">
            <span className="chip mono">{browser ? "Browser" : "FHIR"}</span>
            <span className="chip">{list.items.filter((i) => i.include).length} included · {list.items.filter((i) => !i.include).length} not</span>
            {list.sources.map((s) => (
              <a key={s} href={`#sop=${encodeURIComponent(s)}`} className="sop-path small"
                onClick={(e) => { e.preventDefault(); setPreview(s); }}>sops/{s}</a>
            ))}
          </div>
        )}
      </section>

      {list && (
        <section className="card">
          {view === "json" ? <RawJson value={list} filename={`document_types_${list.ehr}.json`} /> : (
            <div className="table-wrap">
              <table className="doc-table types-table">
                <thead>
                  <tr>
                    <th>{browser ? "Tab" : "Document type"}</th><th>Category</th><th>Include</th>
                    {!browser && <th>LOINC</th>}<th>Subtypes</th><th>Exclude keywords</th><th>Notes</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((i) => (
                    <tr key={i.name}>
                      <td><strong>{i.name}</strong></td>
                      <td className="small">{i.category || <span className="muted">—</span>}</td>
                      <td><span className={`chip ${i.include ? "ok" : "warn"}`}>{i.include ? "Yes" : "No"}</span></td>
                      {!browser && <td className="loinc"><List items={i.loinc} /></td>}
                      <td><List items={i.subtypes} /></td>
                      <td><List items={i.exclude_keywords} /></td>
                      <td className="small">
                        {[i.description, i.instructions, i.reason].filter(Boolean).join(" · ") || <span className="muted">—</span>}
                        {list.sources.length > 1 && (
                          <div><span className={`level level-${level(i.source).toLowerCase()}`} title={i.source}>{level(i.source)}</span></div>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}
      {preview && <SopPreview path={preview} onClose={() => setPreview(null)} />}
    </div>
  );
}
