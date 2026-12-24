import React, { useEffect, useState } from "react";
import { ApiError, forgetPassword, health, router, savePassword, savedPassword } from "./api.js";
import InclusionPage from "./InclusionPage.jsx";
import RouterPage from "./RouterPage.jsx";
import DocumentTypesPage from "./DocumentTypesPage.jsx";

const PAGES = [
  { id: "inclusion", name: "Inclusion / Exclusion", hint: "Record retrieval request → documents to retrieve" },
  { id: "router", name: "Model Router", hint: "Prompt → redacted model call" },
  { id: "types", name: "Document types", hint: "The master list by EHR, facility and client" },
];

function Login({ onDone }) {
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true);
    setError("");
    try {
      await router("/v1/models", { password });
      savePassword(password);
      onDone();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Cannot reach the model router");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="shell">
      <main className="login">
        <form className="card login-card" onSubmit={submit}>
          <img className="brand-wordmark" src="/advantmed-wordmark.svg" alt="Advantmed" />
          <h1>Model Router</h1>
          <p className="hint">Inclusion / exclusion and model calls. PHI is redacted before any model sees it.</p>
          <label htmlFor="password" className="label">Password</label>
          <input id="password" type="password" autoFocus autoComplete="current-password" value={password}
            onChange={(e) => setPassword(e.target.value)} />
          {error && <div className="banner error" role="alert">{error}</div>}
          <button className="primary" disabled={!password || busy}>{busy ? "Checking…" : "Sign in"}</button>
        </form>
      </main>
    </div>
  );
}

export default function App() {
  const [signedIn, setSignedIn] = useState(Boolean(savedPassword()));
  const [page, setPage] = useState(() => localStorage.getItem("model-router-ui-page") || "inclusion");
  const [up, setUp] = useState(null);
  const [models, setModels] = useState([]);

  const signOut = () => {
    forgetPassword();
    setSignedIn(false);
  };

  useEffect(() => {
    if (!signedIn) return;
    health().then(setUp);
    router("/v1/models").then(setModels).catch((e) => e.status === 401 && signOut());
  }, [signedIn]);

  useEffect(() => localStorage.setItem("model-router-ui-page", page), [page]);

  if (!signedIn) return <Login onDone={() => setSignedIn(true)} />;

  const onAuthError = (e) => e?.status === 401 && signOut();

  return (
    <div className="shell">
      <header className="topbar">
        <div className="brand">
          <img className="brand-wordmark" src="/advantmed-wordmark.svg" alt="Advantmed" />
          <div>
            <strong>Model Router</strong>
            <p>Service note → SOPs → documents to retrieve</p>
          </div>
        </div>
        <div className="topbar-meta">
          {up && (
            <>
              <span className={`chip ${up.router ? "ok" : "warn"}`}>router_api {up.router ? "up" : "down"}</span>
              <span className={`chip ${up.inclusion ? "ok" : "warn"}`}>inclusion_api {up.inclusion ? "up" : "down"}</span>
            </>
          )}
          <button className="ghost start-over" onClick={signOut}>Sign out</button>
        </div>
      </header>

      <main className="page">
        <div className="ehr-tabs" role="tablist" aria-label="Service">
          {PAGES.map((p) => (
            <button key={p.id} role="tab" aria-selected={p.id === page} className={`ehr-tab ${p.id === page ? "active" : ""}`}
              onClick={() => setPage(p.id)}>
              <span className="ehr-name">{p.name}</span>
              <span className="muted small">{p.hint}</span>
            </button>
          ))}
        </div>
        {/* every page stays mounted, so switching keeps each page's request and answer */}
        <div hidden={page !== "inclusion"}><InclusionPage models={models} onAuthError={onAuthError} /></div>
        <div hidden={page !== "router"}><RouterPage models={models} onAuthError={onAuthError} /></div>
        <div hidden={page !== "types"}><DocumentTypesPage onAuthError={onAuthError} /></div>
      </main>
    </div>
  );
}
