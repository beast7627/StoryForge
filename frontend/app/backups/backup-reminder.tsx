"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { api } from "../../lib/api";

export function BackupReminder() {
  const [count, setCount] = useState(0);
  useEffect(() => {
    let active = true;
    async function check() {
      try {
        const due = await api<{ count: number }>("/backups/review-due");
        if (active) setCount(due.count);
      } catch {
        // Keep the current reminder when the backend is temporarily disconnected.
      }
    }
    void check();
    const timer = setInterval(check, 60_000);
    window.addEventListener("focus", check);
    window.addEventListener("storyforge:backup-reviewed", check);
    return () => {
      active = false;
      clearInterval(timer);
      window.removeEventListener("focus", check);
      window.removeEventListener("storyforge:backup-reviewed", check);
    };
  }, []);
  return <div aria-live="polite">{count > 0 && <p className="card">
    {count === 1 ? "One backup is" : `${count} backups are`} ready for review. <Link href="/backups">Choose which backups to keep or delete</Link>.
  </p>}</div>;
}
