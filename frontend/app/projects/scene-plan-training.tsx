"use client";

import { useEffect, useState } from "react";
import { api } from "../../lib/api";

type Story = { id: string; title: string; approved: boolean; content: string };
type Snapshot = { source_revision: string; plan: object; prompt: string; target_seconds: number };

export function ScenePlanTraining({ projectId }: { projectId: string }) {
  const [stories, setStories] = useState<Story[]>([]);
  const [storyId, setStoryId] = useState("");
  const [snapshot, setSnapshot] = useState<Snapshot>();
  const [corrected, setCorrected] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let current = true;
    api<Story[]>(`/projects/${projectId}/stories`).then(items => {
      if (!current) return;
      const approved = items.filter(item => item.approved && item.content.trim());
      setStories(approved);
      setStoryId(approved[0]?.id ?? "");
    }).catch(err => { if (current) setError(err.message); });
    return () => { current = false; };
  }, [projectId]);

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    setMessage("");
    try { await action(); }
    catch (err) { setError(err instanceof Error ? err.message : "Scene plan request failed."); }
    finally { setBusy(false); }
  }

  return <details className="card">
    <summary>Approve scene plan for training</summary>
    <div className="form">
      <p>Load the current scenes and shots, correct the JSON if needed, then approve a snapshot for the training dataset. Your production timeline stays as it is.</p>
      {stories.length > 0 ? <label>Approved script
        <select value={storyId} disabled={busy} onChange={event => { setStoryId(event.target.value); setSnapshot(undefined); }}>
          {stories.map(story => <option key={story.id} value={story.id}>{story.title}</option>)}
        </select>
      </label> : <p>Save and approve a script first.</p>}
      <button className="button" type="button" disabled={!storyId || busy} onClick={() => run(async () => {
        setSnapshot(undefined);
        const source = await api<Snapshot>(`/trainer/scene-plans/${storyId}/snapshot`);
        setSnapshot(source);
        setCorrected(JSON.stringify(source.plan, null, 2));
      })}>Load current plan</button>
      {snapshot && <>
        <details><summary>Training input · target {snapshot.target_seconds}s</summary><pre style={{ whiteSpace: "pre-wrap" }}>{snapshot.prompt}</pre></details>
        <label>Corrected scene and shot plan<textarea rows={16} maxLength={200000} value={corrected}
          onChange={event => setCorrected(event.target.value)} spellCheck={false} /></label>
        <button className="button" type="button" disabled={busy || !corrected.trim()} onClick={() => run(async () => {
          const result = await api<{ metrics: { shot_seconds: number; duration_error_seconds: number } }>(
            `/trainer/scene-plans/${storyId}/examples`, {
              method: "POST", body: JSON.stringify({ source_revision: snapshot.source_revision, corrected_plan_json: corrected }),
            },
          );
          setMessage(`Approved scene plan saved. Total shot time: ${result.metrics.shot_seconds}s (${result.metrics.duration_error_seconds}s off target).`);
        })}>Approve as training example</button>
      </>}
      {error && <p role="alert">{error}</p>}
      {message && <p role="status">{message}</p>}
    </div>
  </details>;
}
