"use client";

import { useState } from "react";
import Link from "next/link";
import { api } from "../../lib/api";

type Report = {
  planned_seconds: number;
  target_seconds: number;
  missing_visuals: number;
  draft_image_requests_estimate: number;
  needs_scene_planning: boolean;
  draft_providers: string[];
  issues: { message: string; scene_id: string | null; shot_id: string | null }[];
};

export function Preflight({ projectId }: { projectId: string }) {
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function check() {
    setBusy(true);
    setError("");
    try { setReport(await api<Report>(`/production/projects/${projectId}/quality-report`)); }
    catch (err) { setReport(undefined); setError(err instanceof Error ? err.message : "Could not check this plan."); }
    finally { setBusy(false); }
  }
  return <section className="card form">
    <h2>Production preflight</h2>
    <button type="button" className="button" disabled={busy} onClick={check}>{busy ? "Checking…" : "Check plan and preview provider usage"}</button>
    {error && <p role="alert">{error}</p>}
    {report && <>
      <p>{report.planned_seconds.toFixed(1)}s planned / {report.target_seconds}s target · {report.missing_visuals} shots missing approved visuals</p>
      <p>Draft tools: {[...report.draft_providers, ...(report.needs_scene_planning ? ["Ollama for planning"] : [])].join(", ")}.
        Estimated image requests: {report.draft_image_requests_estimate}{report.needs_scene_planning ? " before shots are planned" : ""}. Quick draft skips new image requests.</p>
      <p>Final timeline export uses existing media and FFmpeg. Review the timeline before rendering.</p>
      {report.issues.length ? <ul>{report.issues.map((item, index) => <li key={index}>
        {item.scene_id ? <Link href={`/projects/${projectId}/scenes?scene=${item.scene_id}${item.shot_id ? `&shot=${item.shot_id}` : ""}`}>{item.message}</Link> : item.message}
      </li>)}</ul> : <p>No preflight issues found.</p>}
    </>}
  </section>;
}
