"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";

type Provider = {
  available: boolean;
  detail?: string;
  model?: string | null;
  active_model?: string | null;
  models?: string[];
  capabilities?: string[];
};
type Check = { provider?: Provider; error?: string };

const providers = [
  { label: "Ollama", path: "/models/providers" },
  { label: "ComfyUI images", path: "/images/provider" },
  { label: "ComfyUI video", path: "/videos/provider" },
  { label: "Piper narration", path: "/voices/provider" },
] as const;
const timeoutMs = 5000;

export default function Providers() {
  const [checks, setChecks] = useState<Record<string, Check>>({});
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    for (const { path } of providers) {
      const deadline = AbortSignal.timeout(timeoutMs);
      const signal = AbortSignal.any([controller.signal, deadline]);
      void api<Provider | Provider[]>(path, { signal }).then(response => {
        const provider = Array.isArray(response) ? response[0] : response;
        if (!provider) throw new Error("The API returned no provider status.");
        if (!controller.signal.aborted) setChecks(current => ({ ...current, [path]: { provider } }));
      }).catch(error => {
        if (controller.signal.aborted) return;
        const message = deadline.aborted
          ? "The status check timed out. Check that the StoryForge backend is responding."
          : error instanceof TypeError
            ? "Could not reach the StoryForge backend. Check that the API is running and the frontend API URL is correct."
            : error instanceof Error ? error.message : "Could not check this provider.";
        setChecks(current => ({ ...current, [path]: { error: message } }));
      });
    }
    return () => controller.abort();
  }, [attempt]);

  return <>
    <div className="eyebrow">Runtime integrations</div>
    <h1 className="title">LLM &amp; media providers</h1>
    <button className="button" type="button" onClick={() => {
      setChecks({});
      setAttempt(current => current + 1);
    }}>Refresh provider status</button>
    <div style={{ display: "grid", gap: 14, marginTop: 16 }}>
      {providers.map(({ label, path }) => {
        const check = checks[path];
        const provider = check?.provider;
        return <section className="card" key={path}>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 12 }}>
            <h2>{label}</h2>
            <span className="status" role="status">
              {check?.error ? "Check failed" : provider ? (provider.available ? "Available" : "Unavailable") : "Checking…"}
            </span>
          </div>
          {check?.error && <p className="error">{check.error}</p>}
          {provider?.detail && <p className="muted">{provider.detail}</p>}
          {provider?.model && <p className="muted">Voice model: {provider.model}</p>}
          {provider?.models && provider.available && <p className="muted">
            Configured model: {provider.active_model || "None"} · Installed: {provider.models.join(", ") || "None"}
          </p>}
          {!!provider?.capabilities?.length && <p>{provider.capabilities.join(" · ")}</p>}
        </section>;
      })}
    </div>
  </>;
}
