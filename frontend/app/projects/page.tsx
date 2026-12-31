"use client";
import Link from"next/link";import{useEffect,useState}from"react";import{api}from"../../lib/api";
import {ProjectDataCheck} from "./data-check";
type Project={id:string;name:string;story_title:string;description:string;genre:string;status:string;video_format:string;orientation:string;target_duration_seconds:number;research_session_id?:string|null};
export default function Projects(){const[items,setItems]=useState<Project[]>([]),[error,setError]=useState(""),[loaded,setLoaded]=useState(false);const [deleting, setDeleting] = useState(false);async function load(){try{const current=await api<Project[]>("/projects");setItems(current);setError("");setLoaded(true);return current}catch(e){setError(e instanceof Error?e.message:"Unable to load")}}useEffect(()=>{void load()},[]);async function archive(p:Project){await api(`/projects/${p.id}`,{method:"PATCH",body:JSON.stringify({status:p.status==="archived"?"draft":"archived"})});await load()}async function duplicate(id:string){try{await api(`/projects/${id}/duplicate`,{method:"POST"});await load()}catch(e){setError(e instanceof Error?e.message:"Duplicate failed")}}async function remove(p: Project, purge: boolean) {
  const message = purge
    ? `Permanently delete “${p.name}” and all its backups? This cannot be undone.`
    : `Delete “${p.name}”? A new snapshot and any existing backups will be available in Backups.`;
  if (!window.confirm(message)) return;
  setDeleting(true);
  try {
    const result = purge
      ? await api<{ cleanup_pending: boolean }>(`/projects/${p.id}/purge?confirm=true`, { method: "POST" })
      : await api<undefined>(`/projects/${p.id}`, { method: "DELETE" });
    window.dispatchEvent(new Event("storyforge:backup-reviewed"));
    await load();
    if (result?.cleanup_pending) {
      setError("The project and backups were removed from StoryForge, but some staged files could not be cleared from disk.");
    }
  } catch (e) {
    setError(e instanceof Error ? e.message : "Deletion failed");
  } finally {
    setDeleting(false);
  }
}
return <><div className="eyebrow">Control center</div><div style={{display:"flex",justifyContent:"space-between"}}><h1 className="title">Projects</h1><Link className="button" href="/projects/new">New project</Link></div>{error&&<div className="card error">{error}</div>}<ProjectDataCheck projects={items} refresh={load} loaded={loaded}/><div style={{display:"grid",gap:14,marginTop:14}}>{items.map(p=><article className="card" key={p.id}><div style={{display:"flex",justifyContent:"space-between",gap:20}}><div><h2>{p.name}</h2><div className="muted">{p.story_title} · {p.genre}</div><div className="muted">{p.video_format} · {p.orientation} · {p.target_duration_seconds}s</div><p>{p.description}</p></div><span className="status">{p.status}</span></div><div style={{display:"flex",gap:8,flexWrap:"wrap"}}><Link className="button" href={`/projects/${p.id}`}>Story</Link><Link className="button" href={`/projects/${p.id}/scenes`}>Scenes</Link><Link className="button" href={`/projects/${p.id}/manage`}>Manage</Link><Link className="button" href={`/projects/${p.id}/media`}>Generate media</Link><Link className="button" href={`/projects/${p.id}/editor`}>Editor</Link>{p.research_session_id&&<Link className="button" href={`/research/${p.research_session_id}`}>Research &amp; sources</Link>}</div><div style={{display:"flex",gap:8,flexWrap:"wrap",marginTop:12,paddingTop:12,borderTop:"1px solid #252b3e"}}><Link className="button" href={`/projects/${p.id}/assets/images`}>Generated images</Link><Link className="button" href={`/projects/${p.id}/assets/clips`}>Generated clips</Link><Link className="button" href={`/projects/${p.id}/assets/final`}>Final videos</Link><button className="button" onClick={()=>duplicate(p.id)}>Duplicate</button><button className="button" onClick={()=>archive(p)}>{p.status==="archived"?"Restore":"Archive"}</button><details>
  <summary>Delete project</summary>
  <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginTop: 8 }}>
    <button className="button" type="button" disabled={deleting} onClick={() => remove(p, false)}>Delete project only</button>
    <button className="button" type="button" disabled={deleting} style={{ background: "#9f1239" }} onClick={() => remove(p, true)}>Delete project and backups</button>
  </div>
</details></div></article>)}</div></>}
