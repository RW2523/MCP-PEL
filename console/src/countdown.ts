// A live session's time left (W5, ADR-0044), shared by the workspace and the managed viewer:
// the server's seconds_left, counted down locally between its answers.
import { useEffect, useState } from "react";

export function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

export function useCountdown(seconds: number | null | undefined): number | null {
  const [left, setLeft] = useState<number | null>(seconds ?? null);
  useEffect(() => {
    setLeft(seconds ?? null);
    if (seconds === null || seconds === undefined) return;
    const started = Date.now();
    const t = window.setInterval(() => setLeft(Math.max(0, seconds - (Date.now() - started) / 1000)), 1000);
    return () => window.clearInterval(t);
  }, [seconds]);
  return left;
}
