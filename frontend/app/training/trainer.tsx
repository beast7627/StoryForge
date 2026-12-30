"use client";

import { FormEvent, useEffect, useState } from "react";
import { api } from "../../lib/api";
import type { VideoProfile } from "../../lib/trainer";
import { LoRATraining } from "./lora";

type Result = { version_id: string; output: string; valid_json: boolean; shot_seconds: number | null; duration_error_seconds: number | null };

export function Trainer() {
  const [profiles, setProfiles] = useState<VideoProfile[]>([]);
  const [id, setId] = useState("");
  const [name, setName] = useState("");
  const [guidelines, setGuidelines] = useState("");
  const [references, setReferences] = useState("");
  const [transcript, setTranscript] = useState("");
  const [suggested, setSuggested] = useState("");
  const [left, setLeft] = useState("");
  const [right, setRight] = useState("");
  const [topic, setTopic] = useState("");
  const [audience, setAudience] = useState("General");
  const [duration, setDuration] = useState(60);
  const [format, setFormat] = useState("short-form");
  const [orientation, setOrientation] = useState("portrait");
  const [script, setScript] = useState("");
  const [preview, setPreview] = useState<{ version: string; context: object; text: string }>();
  const [results, setResults] = useState<Result[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const profile = profiles.find(item => item.id === id);

  useEffect(() => {
    api<VideoProfile[]>("/trainer/profiles").then(setProfiles).catch(error => setMessage(error.message));
  }, []);

  function select(profile?: VideoProfile) {
    const active = profile?.versions.find(version => version.id === profile.active_version_id);
    setId(profile?.id ?? "");
    setName(profile?.name ?? "");
    setGuidelines(active?.guidelines ?? "");
    setReferences(active?.references.map(item => `${item.url} | ${item.notes.replace(/\s+/g, " ")}`).join("\n") ?? "");
    setTranscript("");
    setLeft(active?.id ?? "");
    setRight(profile?.versions.find(version => version.id !== active?.id)?.id ?? "");
    setPreview(undefined);
    setResults([]);
    setSuggested("");
  }

  async function perform(work: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    try { await work(); }
    catch (error) { setMessage(error instanceof Error ? error.message : "Trainer request failed."); }
    finally { setBusy(false); }
  }

  function updateProfile(next: VideoProfile) {
    setProfiles(items => [...items.filter(item => item.id !== next.id), next].sort((a, b) => a.name.localeCompare(b.name)));
    select(next);
  }

  function save(event: FormEvent) {
    event.preventDefault();
    void perform(async () => {
      const rows = references.split("\n").filter(line => line.trim()).map(line => {
        const [url, ...notes] = line.split("|");
        return { url: url.trim(), notes: notes.join("|").trim() };
      });
      updateProfile(await api<VideoProfile>(id ? `/trainer/profiles/${id}` : "/trainer/profiles", {
        method: id ? "PUT" : "POST", body: JSON.stringify({ name, guidelines, references: rows }),
      }));
      setMessage("Profile version saved.");
    });
  }

  const context = { topic, audience, duration_seconds: duration, orientation, format };
  const matchesPreview = preview && preview.version === left && JSON.stringify(preview.context) === JSON.stringify(context);
  async function download() {
    const origin = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
    const response = await fetch(`${origin}/api/v1/trainer/examples.jsonl`);
    if (!response.ok) throw new Error("Could not export approved examples.");
    const url = URL.createObjectURL(await response.blob());
    const link = document.createElement("a");
    link.href = url;
    link.download = "storyforge-prompt-examples.jsonl";
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  return <>
    <div className="two">
      <form className="card form" onSubmit={save}>
        <h2>Video profiles</h2>
        <label>Profile<select value={id} disabled={busy} onChange={event => select(profiles.find(item => item.id === event.target.value))}>
          <option value="">New profile</option>
          {profiles.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}
        </select></label>
        <label>Title<input required maxLength={160} value={name} onChange={event => setName(event.target.value)} /></label>
        <label>Guidelines<textarea required rows={6} maxLength={12000} value={guidelines} onChange={event => setGuidelines(event.target.value)} placeholder="Describe the hook, structure, pacing, and visual style." /></label>
        <label>Video or article references and observations<textarea rows={5} value={references} onChange={event => setReferences(event.target.value)} placeholder="https://example.com/video | 0:12 — state the central question before the first cut" /></label>
        <small className="muted">Enter one URL and observation per line, separated by |. StoryForge uses the observations you provide.</small>
        <label>Optional transcript excerpt or extra observations<textarea rows={4} maxLength={12000} value={transcript} onChange={event => setTranscript(event.target.value)} /></label>
        <button type="button" className="button" disabled={busy || !(transcript.trim() || references.trim())} onClick={() => perform(async () => {
          const result = await api<{ guidelines: string }>("/trainer/extract-guidelines", {
            method: "POST", body: JSON.stringify({ observations: [transcript, references].filter(Boolean).join("\n\n").slice(0,12000) }),
          });
          setSuggested(result.guidelines);
        })}>Suggest guidelines from notes with Ollama</button>
        {suggested && <><textarea aria-label="Suggested guidelines" rows={5} value={suggested} onChange={event => setSuggested(event.target.value)} />
          <button type="button" className="button" onClick={() => { setGuidelines(suggested); setSuggested(""); }}>Use edited guidelines</button></>}
        <button className="button" disabled={busy}>Save new version</button>
      </form>
      <section className="card form">
        <h2>Prompt preview</h2>
        <label>Version<select value={left} disabled={busy} onChange={event => { setLeft(event.target.value); setResults([]); }}>
          {profile?.versions.map((version, index) => <option key={version.id} value={version.id}>Version {profile.versions.length - index}{version.id === profile.active_version_id ? " · active" : ""}</option>)}
        </select></label>
        <label>Topic<input value={topic} maxLength={5000} onChange={event => setTopic(event.target.value)} /></label>
        <label>Audience<input value={audience} maxLength={100} onChange={event => setAudience(event.target.value)} /></label>
        <label>Runtime in seconds<input type="number" min={15} max={36000} value={duration} onChange={event => setDuration(Number(event.target.value))} /></label>
        <label>Format<select value={format} onChange={event => setFormat(event.target.value)}><option>short-form</option><option>long-form</option></select></label>
        <label>Orientation<select value={orientation} onChange={event => setOrientation(event.target.value)}><option>portrait</option><option>landscape</option><option>square</option></select></label>
        <button className="button" disabled={busy || !left || !topic.trim()} onClick={() => perform(async () => {
          const result = await api<{ prompt: string }>(`/trainer/versions/${left}/preview`, { method: "POST", body: JSON.stringify(context) });
          setPreview({ version: left, context, text: result.prompt });
        })}>Preview prompt</button>
        {matchesPreview && <><label>Reviewed prompt<textarea rows={8} value={preview.text} maxLength={24000} onChange={event => setPreview({ ...preview, text: event.target.value })} /></label>
          <button className="button" disabled={busy || !preview.text.trim()} onClick={() => perform(async () => {
            await api(`/trainer/versions/${left}/examples`, { method: "POST", body: JSON.stringify({ ...context, approved_prompt: preview.text }) });
            setMessage("Approved prompt example saved.");
          })}>Approve as training example</button></>}
        <button className="button" disabled={busy} onClick={() => perform(download)}>Download approved examples</button>
      </section>
    </div>
    {profile && <section className="card form">
      <h2>Compare versions</h2>
      <label>Comparison version<select value={right} disabled={busy} onChange={event => { setRight(event.target.value); setResults([]); }}>
        <option value="">Choose another version</option>
        {profile.versions.map((version, index) => <option key={version.id} value={version.id}>Version {profile.versions.length - index}</option>)}
      </select></label>
      {left && right && left !== right && <div className="two">
        {[left, right].map(key => <pre key={key} style={{ whiteSpace: "pre-wrap" }}>{profile.versions.find(version => version.id === key)?.guidelines}</pre>)}
      </div>}
      <label>Same test script for both versions<textarea value={script} rows={5} maxLength={16000} onChange={event => setScript(event.target.value)} /></label>
      <button className="button" disabled={busy || !topic.trim() || !script.trim() || !left || !right || left === right} onClick={() => perform(async () => {
        setResults([]);
        setResults(await api<Result[]>("/trainer/compare", { method: "POST", body: JSON.stringify({ ...context, left_version_id: left, right_version_id: right, script }) }));
      })}>Run both versions with Ollama</button>
      <div className="two">{results.map(result => <div key={result.version_id}>
        <b>{result.valid_json ? `Valid plan · ${result.shot_seconds}s total · ${result.duration_error_seconds}s off target` : "Plan failed schema validation"}</b>
        <details><summary>View plan for manual coverage and fact review</summary><pre style={{ whiteSpace: "pre-wrap" }}>{result.output}</pre></details>
      </div>)}</div>
      <button className="button" disabled={busy || !left || left === profile.active_version_id} onClick={() => perform(async () => {
        updateProfile(await api<VideoProfile>(`/trainer/versions/${left}/activate`, { method: "POST" }));
        setMessage("Selected version is active for new projects.");
      })}>Make previewed version active</button>
    </section>}
    <p role="status">{busy ? "Working…" : message}</p>
    <LoRATraining key={profile?.id ?? "new"} profile={profile} />
    <LoRATraining task="scene_plan" />
  </>;
}
