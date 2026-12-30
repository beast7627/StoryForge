"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api } from "../../lib/api";

type Backup = {
  id: string; project_name: string; backup: string; size_bytes: number;
  reason: string; item_label: string | null; created_at: string;
  review_at: string; kept: boolean; review_due: boolean; can_delete: boolean;
  restore_scope: "project" | "scene" | null;
};
type Manifest = { records?: Record<string, unknown[]> };
type RestoreResult = { project_id: string; scene_id: string | null; messages: string[] };
const origin = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export default function Backups() {
  const [items, setItems] = useState<Backup[]>([]);
  const [manifest, setManifest] = useState<{ id: string; data: Manifest }>();
  const [busy, setBusy] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [restored, setRestored] = useState<{ backupId: string; result: RestoreResult }>();

  async function load() {
    const backups = await api<Backup[]>("/backups");
    setItems(backups);
    setLoaded(true);
  }
  useEffect(() => {
    void load().catch(err => setError(err.message));
  }, []);

  async function perform(work: () => Promise<void>) {
    setError("");
    setBusy(true);
    try { await work(); }
    catch (err) { setError(err instanceof Error ? err.message : "Could not update backups."); }
    finally { setBusy(false); }
  }

  async function review(item: Backup, keep: boolean) {
    if (!keep && !window.confirm(`Permanently delete the backup for “${item.project_name}”? This cannot be undone.`)) return;
    await perform(async () => {
      await api(keep ? `/backups/${item.id}/keep` : `/backups/${item.id}`, keep
        ? { method: "POST" } : { method: "DELETE", body: JSON.stringify({ confirm: true }) });
      if (!keep && manifest?.id === item.id) setManifest(undefined);
      window.dispatchEvent(new Event("storyforge:backup-reviewed"));
      await load();
    });
  }

  async function restore(item: Backup) {
    const scope = item.restore_scope;
    if (!scope || !window.confirm(scope === "scene"
      ? `Restore “${item.item_label ?? "this scene"}” to its original project?`
      : `Restore the project “${item.project_name}” from this snapshot?`)) return;
    await perform(async () => {
      const result = await api<RestoreResult>(`/backups/${item.id}/restore`, {
        method: "POST", body: JSON.stringify({ scope }),
      });
      setRestored({ backupId: item.id, result });
      await load();
    });
  }

  return <>
    <h1 className="title">Backups</h1>
    <p>Download project snapshots, including saved records and media. Backups stay protected for at least 30 days. StoryForge asks you to review them after that.</p>
    <button className="button" type="button" disabled={busy} onClick={() => perform(load)}>Refresh backups</button>
    {error && <p className="card error" role="alert">{error}</p>}
    {restored && <div className="card" role="status">
      <p>{restored.result.scene_id ? "Scene restored." : "Project restored."}{" "}
        <Link href={restored.result.scene_id
          ? `/projects/${restored.result.project_id}/scenes?scene=${restored.result.scene_id}`
          : `/projects/${restored.result.project_id}`}>Open restored {restored.result.scene_id ? "scene" : "project"}</Link>
      </p>
      {restored.result.messages.map(message => <p key={message}>{message}</p>)}
    </div>}
    {!loaded && !error && <p role="status">Loading backups…</p>}
    {loaded && !items.length && <p>No backups yet. Create one from a project’s Manage page or delete an item to create one automatically.</p>}
    <div style={{ display: "grid", gap: 12, marginTop: 16 }}>
      {items.map(item => <article className="card form" key={item.id}>
        <div>
          <h2>{item.project_name}</h2>
          <p>{item.reason}{item.item_label ? ` · ${item.item_label}` : ""} · {(item.size_bytes / 1048576).toFixed(2)} MB</p>
          <p className="muted">Saved {new Date(item.created_at).toLocaleString()} · Review {new Date(item.review_at).toLocaleString()}</p>
          {item.review_due && <p role="status">30 days have passed. Keep this backup or delete it permanently?</p>}
          {item.kept && <span className="status">Kept</span>}
        </div>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
          <a className="button" href={`${origin}/api/v1/backups/${item.id}/download`}>Download ZIP</a>
          {item.restore_scope && restored?.backupId !== item.id && (
            <button className="button" type="button" disabled={busy} onClick={() => restore(item)}>
              {item.restore_scope === "project" ? "Restore project" : "Restore scene"}
            </button>
          )}
          <button className="button" type="button" disabled={busy} onClick={() => perform(async () => {
            if (manifest?.id === item.id) setManifest(undefined);
            else setManifest({ id: item.id, data: await api<Manifest>(`/backups/${item.id}/manifest`) });
          })}>{manifest?.id === item.id ? "Hide saved data" : "View saved data"}</button>
          {item.review_due && <button className="button" type="button" disabled={busy} onClick={() => review(item, true)}>Keep backup</button>}
          {item.can_delete && <button className="button" type="button" disabled={busy} onClick={() => review(item, false)}>Delete permanently</button>}
        </div>
        {manifest?.id === item.id && <details open>
          <summary>Project records in this backup</summary>
          {Object.entries(manifest.data.records ?? {}).map(([name, records]) => <details key={name}>
            <summary>{name.replaceAll("_", " ")} ({records.length})</summary>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>{JSON.stringify(records, null, 2)}</pre>
          </details>)}
        </details>}
      </article>)}
    </div>
  </>;
}
