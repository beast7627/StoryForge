import { BackupReminder } from "./backups/backup-reminder";
import "./globals.css";
import Link from "next/link";
import type { ReactNode } from "react";
export const metadata = { title: "StoryForge", description: "Local-first AI storytelling and filmmaking studio" };
export default function Layout({children}:{children:ReactNode}){return <html lang="en"><body><div className="shell"><aside className="sidebar"><div className="brand">Story<span>Forge</span></div><div className="muted">Creative production OS</div><nav><Link href="/">Dashboard</Link><Link href="/projects">Projects & stories</Link><Link href="/projects/new">New project</Link><Link href="/jobs">Job center</Link><Link href="/projects">Scene manager · choose project</Link><Link href="/providers">LLM & media providers</Link><Link href="/training">Trainer</Link><Link href="/backups">Backups</Link></nav></aside><main className="main"><BackupReminder/>{children}</main></div></body></html>}
