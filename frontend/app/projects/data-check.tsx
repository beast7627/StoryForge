"use client";

import Link from "next/link";
import { useState } from "react";
import { api } from "../../lib/api";

type ProjectRef = { id: string; name: string; status: string };
type Orphan = { id: string; name: string };
type Report = {
  frontend_count: number; backend_count: number; storage_folder_count: number; issue_count: number;
  both: ProjectRef[]; backend_only: ProjectRef[]; frontend_only: ProjectRef[];
  missing_folders: ProjectRef[]; orphan_folders: Orphan[];
  metadata_differences: { frontend: ProjectRef; backend: ProjectRef }[];
  duplicate_frontend_ids: string[]; unsafe_folders: string[];
};

export function ProjectDataCheck({ projects, refresh, loaded }: {
  projects: ProjectRef[];
  refresh: () => Promise<ProjectRef[] | undefined>;
  loaded: boolean;
}) {
  const [report, setReport] = useState<Report>();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [backupAvailable, setBackupAvailable] = useState(false);
  const [error, setError] = useState("");

  async function check(items: ProjectRef[]) {
    const displayed = items.map(({ id, name, status }) => ({ id, name, status }));
    setReport(await api<Report>("/projects/data-check", {
      method: "POST", body: JSON.stringify({ displayed_projects: displayed }),
    }));
  }

  async function perform(work: () => Promise<void>) {
    setBusy(true);
    setMessage("");
    setBackupAvailable(false);
    setError("");
    try { await work(); }
    catch (err) { setError(err instanceof Error ? err.message : "The data check could not finish."); }
    finally { setBusy(false); }
  }

  async function refreshAndCheck() {
    const current = await refresh();
    if (!current) throw new Error("Could not refresh the frontend project list.");
    await check(current);
  }

  function remove(item: Orphan, mode: "project" | "archive" | "purge") {
    const confirmation = mode === "purge"
      ? `Permanently delete “${item.name}” and all its existing StoryForge backups? This overrides the 30-day retention period and cannot be undone.`
      : mode === "archive"
        ? `Archive and remove the orphaned folder “${item.name}”? Its files will be available as a ZIP in Backups.`
        : `Delete “${item.name}” from the backend? StoryForge will create a project backup first.`;
    if (!window.confirm(confirmation)) return;
    void perform(async () => {
      if (mode === "purge") {
        const result = await api<{ backups_removed: number; cleanup_pending: boolean }>(
          `/projects/data-check/orphan-folders/${item.id}/purge`,
          { method: "POST", body: JSON.stringify({ confirm: true }) },
        );
        window.dispatchEvent(new Event("storyforge:backup-reviewed"));
        if (result.cleanup_pending) {
          setError("The folder and backups were removed from the app, but storage cleanup is incomplete.");
        } else {
          setMessage(`“${item.name}” was permanently removed with ${result.backups_removed} existing backups.`);
        }
        await refreshAndCheck();
        return;
      }
      if (mode === "archive") {
        await api(`/projects/data-check/orphan-folders/${item.id}/remove`, {
          method: "POST", body: JSON.stringify({ confirm: true }),
        });
      } else {
        await api(`/projects/${item.id}`, { method: "DELETE" });
      }
      setMessage(`“${item.name}” was removed from live storage. Its backup is available.`);
      setBackupAvailable(true);
      await refreshAndCheck();
    });
  }

  return <section className="card form">
    <h2>Project data check</h2>
    <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
      <button type="button" className="button" disabled={busy} onClick={() => perform(async () => {
        setReport(undefined);
        await check(projects);
      })}>{busy ? "Working…" : "Check frontend and backend data"}</button>
      <button type="button" className="button" disabled={busy} onClick={() => perform(refreshAndCheck)}>Refresh frontend from backend</button>
    </div>
    {!loaded && <small className="muted">Until the project list finishes loading, the check compares only the entries visible on this page.</small>}
    {error && <p role="alert" className="error">{error}</p>}
    {message && <p role="status">{message} {backupAvailable && <Link href="/backups">Open Backups</Link>}</p>}
    {report && <>
      <p>Frontend entries: {report.frontend_count} · Backend project records: {report.backend_count} · Project folders on disk: {report.storage_folder_count}</p>
      {report.issue_count ? <p role="alert" className="error">Data check found {report.issue_count} {report.issue_count === 1 ? "issue" : "issues"}. Review the details below.</p>
        : <p role="status">The frontend, backend records, and project folders match.</p>}
      <details open><summary>Present in both ({report.both.length})</summary>
        <ul>{report.both.map(item => <li key={item.id}>{item.name} · {item.status}</li>)}</ul>
      </details>
      {!!report.backend_only.length && <div><h3>Backend records missing from the frontend</h3>
        {report.backend_only.map(item => <div className="row" key={item.id}>
          <span>{item.name} · {item.status}</span>
          <button type="button" className="button" disabled={busy} onClick={() => remove(item, "project")}>Delete from backend</button>
        </div>)}
      </div>}
      {!!report.frontend_only.length && <div><h3>Frontend entries missing from the backend</h3>
        <ul>{report.frontend_only.map(item => <li key={item.id}>{item.name} · {item.status}</li>)}</ul>
      </div>}
      {!!report.orphan_folders.length && <div><h3>Orphaned folders in backend storage</h3>
        <p className="muted">These folders contain leftover storage for projects with no database record. Removing a folder saves its files in a ZIP first.</p>
        {report.orphan_folders.map(item => <div className="row" key={item.id}>
          <div>{item.name}<div className="muted">{item.id}</div></div>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
            <button type="button" className="button" disabled={busy} onClick={() => remove(item, "archive")}>Back up and remove folder</button>
            <button type="button" className="button" disabled={busy} onClick={() => remove(item, "purge")}>Delete folder and backups</button>
          </div>
        </div>)}
      </div>}
      {!!report.metadata_differences.length && <div><h3>Different project details</h3>
        <ul>{report.metadata_differences.map(({ frontend, backend }) =>
          <li key={backend.id}>Frontend shows {frontend.name} ({frontend.status}), backend shows {backend.name} ({backend.status}).</li>)}</ul>
      </div>}
      {!!report.missing_folders.length && <div><h3>Backend records missing a project folder</h3>
        <ul>{report.missing_folders.map(item => <li key={item.id}>{item.name}</li>)}</ul>
      </div>}
      {!!report.duplicate_frontend_ids.length && <p>Duplicate frontend project IDs: {report.duplicate_frontend_ids.join(", ")}</p>}
      {!!report.unsafe_folders.length && <p>Folder links require manual review: {report.unsafe_folders.join(", ")}</p>}
    </>}
  </section>;
}
