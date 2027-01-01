// A person's own picture, video or sound inside the page (ADR-0061, owner 2027-01-01). The Spark
// checks the session, the policy, the owner and the label each time; this page only shows it.

import { useState } from "react";

export type Kind = "picture" | "video" | "sound";

const KINDS: Record<string, Kind> = { "image/png": "picture", "image/jpeg": "picture", "video/mp4": "video", "audio/wav": "sound" };
const MADE_BY: Record<string, Kind> = { generate_image: "picture", generate_video: "video", generate_video_from_image: "video", generate_audio: "sound" };

/** What a tool's stored result is, when it can be shown here. */
export function kindOf(name: string, result: Record<string, unknown>): Kind | null {
  return typeof result.media_type === "string" ? KINDS[result.media_type] ?? null : MADE_BY[name] ?? null;
}

export function Preview({ id, kind, about }: { id: string; kind: Kind; about?: string | undefined }) {
  const [gone, setGone] = useState(false);
  const from = `api/v1/previews/${encodeURIComponent(id)}`;
  const label = about ? `${kind === "picture" ? "Picture" : kind === "video" ? "Video" : "Sound"}: ${about}` : `The ${kind}`;
  const lost = () => setGone(true);
  return (
    <figure className="space-y-1">
      {gone ? <p role="status" className="rounded-xl border border-slate-200 p-3 text-sm dark:border-slate-700">This {kind} cannot be shown here. It may be deleted or no longer kept.</p>
        : kind === "picture" ? <img src={from} alt={label} loading="lazy" onError={lost} className="max-h-[32rem] max-w-full rounded-xl border border-slate-200 dark:border-slate-700" />
          : kind === "video" ? <video src={from} aria-label={label} controls playsInline preload="metadata" onError={lost} className="max-h-[32rem] max-w-full rounded-xl border border-slate-200 dark:border-slate-700" />
            : <audio src={from} aria-label={label} controls preload="metadata" onError={lost} className="w-full" />}
      <figcaption className="text-xs text-slate-500 dark:text-slate-400"><a href="../viewer/" className="text-indigo-700 underline dark:text-indigo-300">Download it in the managed viewer</a></figcaption>
    </figure>
  );
}
