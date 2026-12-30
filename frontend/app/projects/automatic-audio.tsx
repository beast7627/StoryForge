"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api } from "../../lib/api";

type Job = { status: string; progress: number; message: string };
type Render = { job_id: string; output_name: string };
type Export = { relative_path: string; content_url: string; provenance: { audio_warnings?: string[] } };
type Setup = { library_configured: boolean; moss_configured: boolean };
const origin = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export function AutomaticAudio({ projectId, onQueued }: { projectId: string; onQueued: () => void }) {
  const [preset, setPreset] = useState("battle");
  const [setup, setSetup] = useState<Setup>();
  const [render, setRender] = useState<Render>();
  const [job, setJob] = useState<Job>();
  const [output, setOutput] = useState<Export>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    const abort = new AbortController();
    api<Setup>("/rendering/automatic-audio", { signal: abort.signal }).then(setSetup).catch(() => {});
    return () => abort.abort();
  }, []);

  useEffect(() => {
    if (!render) return;
    const currentRender = render;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const current = await api<Job>(`/jobs/${currentRender.job_id}`, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setJob(current);
        if (current.status === "queued" || current.status === "running") {
          timer = setTimeout(poll, 1500);
        } else {
          if (current.status === "completed") {
            const assets = await api<Export[]>(`/assets/projects/${projectId}?asset_type=render`, { signal: controller.signal });
            const result = assets.find(item => item.relative_path === `renders/${currentRender.output_name}`);
            if (!controller.signal.aborted) setOutput(result);
          }
          if (!controller.signal.aborted) setBusy(false);
        }
      } catch (err) {
        if (controller.signal.aborted) return;
        setError(err instanceof Error ? err.message : "Could not check export progress.");
        setBusy(false);
      }
    }
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [projectId, render]);

  async function start() {
    setBusy(true);
    setError("");
    setJob(undefined);
    setOutput(undefined);
    setRender(undefined);
    try {
      setRender(await api<Render>(`/rendering/projects/${projectId}/automatic-audio`, {
        method: "POST", body: JSON.stringify({ audio_preset: preset }),
      }));
      onQueued();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not queue automatic audio.");
      setBusy(false);
    }
  }

  return <section className="card form">
    <h2>Automatic audio</h2>
    <p>Render from your latest movie timeline, or build one automatically from approved shot visuals. Existing timeline items stay as they are.</p>
    {setup && <p className="muted">Local sound library: {setup.library_configured ? "configured" : "not configured"} · MOSS: {setup.moss_configured ? "configured" : "optional, not configured"}</p>}
    <label>Sound preset<select disabled={busy} value={preset} onChange={event => setPreset(event.target.value)}>
      <option value="battle">Battle — effects and ambience</option>
      <option value="calm">Calm — rain or wind ambience</option>
      <option value="narration">Narration only — skip new effects and music</option>
    </select></label>
    <button type="button" className="button" disabled={busy} onClick={start}>{busy ? "Preparing export…" : "Render with automatic audio"}</button>
    {job && <p role="status">{Math.round(job.progress)}% · {job.message}</p>}
    {error && <p role="alert" className="error">{error}</p>}
    {output && <><video src={new URL(output.content_url, origin).href} controls playsInline preload="metadata" style={{ width: "100%" }} />
      {!!output.provenance.audio_warnings?.length && <ul>{output.provenance.audio_warnings.map((warning, index) => <li key={index}>{warning}</li>)}</ul>}
    </>}
    {render && <Link href="/jobs">View render job in Job Center</Link>}
  </section>;
}
