"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";

type Job = { status: string; progress: number; message: string };
type Output = { content_url: string };
const apiOrigin = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export function DraftPreview({ endpoint, label, disabled = false }: {
  endpoint: string;
  label: string;
  disabled?: boolean;
}) {
  const [jobId, setJobId] = useState("");
  const [job, setJob] = useState<Job>();
  const [output, setOutput] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [placeholdersOnly, setPlaceholdersOnly] = useState(false);
  const storyDraft = endpoint.endsWith("/draft");

  useEffect(() => {
    let stopped = false;
    setBusy(true);
    api<{ job_id: string | null }>(endpoint).then(result => {
      if (stopped) return;
      if (result.job_id) setJobId(result.job_id);
      else setBusy(false);
    }).catch(err => {
      if (stopped) return;
      setError(err instanceof Error ? err.message : "Could not load the previous preview.");
      setBusy(false);
    });
    return () => { stopped = true; };
  }, [endpoint]);

  useEffect(() => {
    if (!jobId) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const current = await api<Job>(`/jobs/${jobId}`);
        if (stopped) return;
        setJob(current);
        if (current.status === "queued" || current.status === "running") {
          timer = setTimeout(poll, 1500);
          return;
        }
        if (current.status === "completed") {
          const asset = await api<Output>(`/draft-jobs/${jobId}/asset`);
          if (!stopped) setOutput(new URL(asset.content_url, apiOrigin).href);
        }
        if (!stopped) setBusy(false);
      } catch (err) {
        if (!stopped) {
          setError(err instanceof Error ? err.message : "Could not load preview status.");
          setBusy(false);
        }
      }
    }
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [jobId]);

  async function start() {
    setBusy(true);
    setError("");
    setJob(undefined);
    setJobId("");
    try {
      const result = await api<{ job_id: string }>(endpoint, {
        method: "POST", ...(storyDraft ? { body: JSON.stringify({ placeholders_only: placeholdersOnly }) } : {}),
      });
      setJobId(result.job_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not queue preview.");
      setBusy(false);
    }
  }

  return <div className="form">
    {storyDraft && <label><input type="checkbox" checked={placeholdersOnly} disabled={busy}
      onChange={event => setPlaceholdersOnly(event.target.checked)} /> Quick draft (skip new ComfyUI images)</label>}
    <button className="button" type="button" disabled={disabled || busy} onClick={start}>{label}</button>
    {busy && <p role="status">{job ? `${Math.round(job.progress)}% · ${job.message}` : "Queuing preview…"}</p>}
    {!busy && job && job.status !== "completed" && <p role="status">{job.message}</p>}
    {error && <p role="alert">{error}</p>}
    {output && <video key={output} src={output} controls playsInline preload="metadata" style={{ width: "100%" }} />}
  </div>;
}
