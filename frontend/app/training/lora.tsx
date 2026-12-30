"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";
import type { VideoProfile } from "../../lib/trainer";

type Job = { id: string; status: string; progress: number; message: string };
type Run = Job & { base_model: string; candidate: string; training_count: number; held_out_count: number; comparison: Job | null };
type Output = { text: string; reference_overlap?: number; truncated: boolean; valid_plan?: boolean;
  scene_count?: number; shot_count?: number; shot_seconds?: number; duration_error_seconds?: number };
type Case = { topic: string; approved: string; base: Output; candidate: Output; target_seconds?: number; input?: string };
type Setup = { issues: string[]; base_model: string };
type PlannerSelection = { model: string; base_model: string; training_id: string | null };

function sceneSummary(cases: Case[], model: "base" | "candidate") {
  const valid = cases.map(item => item[model]).filter(item => item.valid_plan && !item.truncated);
  const mean = valid.length
    ? valid.reduce((sum, item) => sum + (item.duration_error_seconds ?? 0), 0) / valid.length
    : null;
  return `${valid.length}/${cases.length} complete valid plans${mean === null ? "" : ` · ${mean.toFixed(1)}s mean runtime error`}`;
}

export function LoRATraining({ profile, task = "prompt" }: { profile?: VideoProfile; task?: "prompt" | "scene_plan" }) {
  const [setup, setSetup] = useState<Setup>();
  const [runs, setRuns] = useState<Run[]>([]);
  const [matching, setMatching] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [review, setReview] = useState<{ id: string; comparisonId: string; cases: Case[] }>();
  const [planner, setPlanner] = useState<PlannerSelection>();
  const [reviewed, setReviewed] = useState(false);
  const [brief, setBrief] = useState("");
  const [initial, setInitial] = useState("");
  const [result, setResult] = useState("");
  const profileId = profile?.id;
  const scenePlanner = task === "scene_plan";
  const runsEndpoint = scenePlanner ? "/trainer/lora/runs?task=scene_plan" : profileId ? `/trainer/lora/runs?profile_id=${profileId}` : null;

  useEffect(() => {
    api<Setup>("/trainer/lora/status").then(setSetup).catch(err => setError(err.message));
  }, []);

  useEffect(() => {
    if (scenePlanner) api<PlannerSelection>("/trainer/lora/scene-planner").then(setPlanner).catch(err => setError(err.message));
  }, [scenePlanner]);

  useEffect(() => {
    if (!runsEndpoint) return;
    const endpoint = runsEndpoint;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout>;
    async function poll() {
      try {
        const current = await api<Run[]>(endpoint);
        if (!stopped) setRuns(current);
      } catch (err) {
        if (!stopped) setError(err instanceof Error ? err.message : "Could not load training runs.");
      } finally {
        if (!stopped) timer = setTimeout(poll, 3000);
      }
    }
    void poll();
    return () => { stopped = true; clearTimeout(timer); };
  }, [runsEndpoint]);

  async function action(work: () => Promise<void>) {
    setError("");
    setBusy(true);
    try { await work(); }
    catch (err) { setError(err instanceof Error ? err.message : "LoRA action failed."); }
    finally { setBusy(false); }
  }

  const active = (job: Job) => job.status === "queued" || job.status === "running";
  async function refresh() {
    if (runsEndpoint) setRuns(await api<Run[]>(runsEndpoint));
  }

  return <section className="card form">
    <h2>{scenePlanner ? "Scene planner LoRA" : "LoRA prompt training"}</h2>
    {scenePlanner && planner && <div className="form" aria-live="polite">
      <p>Active scene planner: <b>{planner.model || "base model not configured"}</b> ({planner.training_id ? "reviewed candidate" : "base"})</p>
      <small className="muted">This applies to new scene generation across projects. You can still open and render existing plans.</small>
      {!!planner.training_id && <button className="button" type="button" disabled={busy}
        onClick={() => action(async () => {
          setPlanner(await api<PlannerSelection>("/trainer/lora/scene-planner/base", { method: "POST" }));
        })}>Switch back to base model</button>}
    </div>}
    <p>{scenePlanner
      ? "Approve corrected plans in Scene Manager for at least three independent projects with distinct scripts. Entire project/script groups are held out."
      : "Train on reviewed prompts from this profile. At least three distinct topics are required, and entire topics are held out for comparison."}</p>
    <button className="button" type="button" disabled={busy} onClick={() => action(async () => setSetup(await api<Setup>("/trainer/lora/status")))}>Check setup</button>
    {setup && <p>Base Ollama model: {setup.base_model || "not configured"}</p>}
    {!!setup?.issues.length && <ul>{setup.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
    <label><input type="checkbox" checked={matching} onChange={event => setMatching(event.target.checked)} />
      I verified that the local training checkpoint matches the configured base model.</label>
    <button className="button" type="button" disabled={!runsEndpoint || !matching || busy || !setup || !!setup.issues.length || runs.some(active)}
      onClick={() => action(async () => {
        await api("/trainer/lora/runs", { method: "POST", body: JSON.stringify({ task, profile_id: profileId, confirm_matching_checkpoint: matching }) });
        await refresh();
      })}>Train adapter and import candidate</button>
    {!scenePlanner && !profileId && <p>Select a saved video profile to train.</p>}
    {runs.map(run => <div key={run.id} className="card form">
      <div><b>{run.candidate}</b><div className="muted">Base {run.base_model} · {run.training_count} training · {run.held_out_count} held out</div></div>
      <p>{run.status} · {Math.round(run.progress)}% · {run.message}</p>
      {run.comparison && <p>Comparison {run.comparison.status} · {run.comparison.message}</p>}
      {[run, run.comparison].filter((job): job is Job => Boolean(job && active(job))).map(job => (
        <button className="button" type="button" disabled={busy} key={job.id} onClick={() => action(async () => {
          await api(`/jobs/${job.id}/cancel`, { method: "POST" });
          await refresh();
        })}>Cancel {job.id === run.id ? "training" : "comparison"}</button>
      ))}
      {run.status === "completed" && <button className="button" type="button" disabled={busy || Boolean(run.comparison && active(run.comparison))}
        onClick={() => action(async () => {
          setReview(undefined); setResult(""); setReviewed(false);
          await api(`/trainer/lora/runs/${run.id}/compare`, { method: "POST" });
          await refresh();
        })}>Compare with base model</button>}
      {run.comparison?.status === "completed" && <button className="button" type="button" disabled={busy}
        onClick={() => action(async () => {
          if (!run.comparison) return;
          setReview({ id: run.id, comparisonId: run.comparison.id,
            cases: await api<Case[]>(`/trainer/lora/runs/${run.id}/comparison`) });
          setReviewed(false); setResult("");
        })}>Review comparison</button>}
      {review?.id === run.id && <>
        <p>{scenePlanner ? "Compare JSON validity and timing, then review story coverage and how much editing each plan needs."
          : "Word overlap is a rough reference check. Review factual accuracy, structure, and fit by reading both results."}</p>
        {scenePlanner && <div className="two">
          <p><b>Base:</b> {sceneSummary(review.cases, "base")}</p>
          <p><b>Candidate:</b> {sceneSummary(review.cases, "candidate")}</p>
        </div>}
        {review.cases.map((item, index) => <details key={index} open={index === 0}>
          <summary>{item.topic}{item.target_seconds ? ` · ${item.target_seconds}s target` : ""}</summary>
          {item.input && <details><summary>Unseen script and planner inputs</summary><pre style={{ whiteSpace: "pre-wrap" }}>{item.input}</pre></details>}
          <details><summary>Approved reference</summary><pre style={{ whiteSpace: "pre-wrap" }}>{item.approved}</pre></details>
          <div className="two">{([["Base", item.base], ["Candidate", item.candidate]] as const).map(([label, output]) => (
            <div key={label}><b>{label} · {scenePlanner
              ? output.valid_plan
                ? `Valid · ${output.scene_count} scenes · ${output.shot_count} shots · ${output.shot_seconds}s total · ${output.duration_error_seconds}s off target`
                : "Invalid plan"
              : `${Math.round((output.reference_overlap ?? 0) * 100)}% word overlap`}{output.truncated ? " · truncated" : ""}</b>
              <pre style={{ whiteSpace: "pre-wrap" }}>{output.text}</pre></div>
          ))}</div>
        </details>)}
        {scenePlanner && <>
          <label><input type="checkbox" checked={reviewed} onChange={event => setReviewed(event.target.checked)} /> I reviewed the held-out plans.</label>
          <button className="button" type="button" disabled={busy || !reviewed || planner?.training_id === run.id ||
            review.comparisonId !== run.comparison?.id || !review.cases.some(item => item.candidate.valid_plan && !item.candidate.truncated)}
            onClick={() => action(async () => {
              setPlanner(await api<PlannerSelection>(`/trainer/lora/runs/${run.id}/activate-scene-planner`, {
                method: "POST", body: JSON.stringify({ comparison_id: review.comparisonId, reviewed_comparison: reviewed }),
              }));
            })}>Use candidate for scene planning</button>
        </>}
        {!scenePlanner && <><label><input type="checkbox" checked={reviewed} onChange={event => setReviewed(event.target.checked)} /> I reviewed the comparison.</label>
        <label>New brief<textarea value={brief} maxLength={5000} onChange={event => setBrief(event.target.value)} /></label>
        <label>Initial production prompt<textarea value={initial} maxLength={12000} onChange={event => setInitial(event.target.value)} /></label>
        <button className="button" type="button" disabled={busy || !reviewed || !brief.trim() || !initial.trim()}
          onClick={() => action(async () => {
            const refined = await api<{ text: string; truncated: boolean }>(`/trainer/lora/runs/${run.id}/refine`, {
              method: "POST", body: JSON.stringify({ brief, initial_prompt: initial, reviewed_comparison: reviewed }),
            });
            setResult(refined.text);
            if (refined.truncated) setError("The candidate reached its output limit. Review the incomplete result.");
          })}>Refine a prompt with this candidate</button>
        {result && <label>Candidate prompt to review and copy<textarea rows={8} value={result} onChange={event => setResult(event.target.value)} /></label>}</>}
      </>}
    </div>)}
    {error && <p role="alert">{error}</p>}
  </section>;
}
