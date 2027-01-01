// Storing a file from this device on the Spark, for every screen that takes one. The Spark checks
// the file itself; what is refused here only saves the person the wait.

import { ApiError, describe, tool } from "./api";
import { MAX_WAV_BYTES, fileToWav } from "./sound";

export type Artifact = { artifact_id: string; media_type: string; size_bytes: number; label: string; expires_at: string };

export const TYPES: Record<string, string> = {
  txt: "text/plain", md: "text/plain", pdf: "application/pdf", png: "image/png",
  jpeg: "image/jpeg", jpg: "image/jpeg",
  docx: "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
  xlsx: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
  pptx: "application/vnd.openxmlformats-officedocument.presentationml.presentation",
};
export const SOUNDS = new Set(["wav", "mp3", "m4a", "aac", "ogg", "opus", "flac", "webm"]);
/** One family of files; the Spark rebuilds each as MP4 (ADR-0051). */
export const VIDEOS = new Set(["mp4", "m4v", "mov"]);
const MAX_VIDEO_BYTES = 16 * 1024 * 1024;

export function accepted(sound: boolean, video: boolean): string {
  const more = (on: boolean, kinds: Set<string>) => (on ? [...kinds].map((s) => `,.${s}`).join("") : "");
  return `.txt,.md,.pdf,.docx,.xlsx,.pptx,.png,.jpg,.jpeg${more(video, VIDEOS)}${more(sound, SOUNDS)}`;
}

function base64(file: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(",", 2)[1] ?? "");
    reader.onerror = () => reject(new Error("unreadable"));
    reader.readAsDataURL(file);
  });
}

/** Store ``file``; ``say`` shows what is happening. Gives the stored file, or null if it was not. */
export async function storeFile(file: File, label: string, takes: { sound: boolean; video: boolean }, say: (text: string) => void): Promise<Artifact | null> {
  const ending = file.name.split(".").pop()?.toLowerCase() ?? "";
  const refuse = (text: string) => { say(text); return null; };
  const store = async (media_type: string, blob: Blob) => tool<Artifact>("store_artifact", { media_type, content_base64: await base64(blob), label });
  if (takes.sound && SOUNDS.has(ending)) {
    // Converted here to the one plain format the Spark accepts (ADR-0050): nothing decodes it there.
    if (file.size > 30_000_000) return refuse("This recording is larger than 30 MB.");
    say("Preparing the recording…");
    try {
      const wav = await fileToWav(file);
      if (wav.size > MAX_WAV_BYTES) return refuse("This recording is longer than about 2 minutes 15 seconds. Cut it into parts.");
      const kept = await store("audio/wav", wav);
      say(`Stored ${file.name}.`);
      return kept;
    } catch (e) {
      return refuse(e instanceof ApiError ? describe(e) : "This browser cannot read that sound file.");
    }
  }
  if (takes.video && VIDEOS.has(ending)) {
    if (file.size > MAX_VIDEO_BYTES) return refuse("This video is larger than 16 MB. Cut it or save it smaller first.");
    say("Uploading the video…");
    try {
      const kept = await store("video/mp4", file);
      say(`Stored ${file.name}, without its place and other hidden details.`);
      return kept;
    } catch (e) {
      return refuse(e instanceof ApiError && e.status === 422 ? "This video cannot be used: it must be an MP4 or MOV file (H.264 or H.265) of up to 10 minutes." : describe(e));
    }
  }
  const type = file.type && Object.values(TYPES).includes(file.type) ? file.type : TYPES[ending];
  if (!type) return refuse("This file type is not supported: use text, PDF, Word, Excel, PowerPoint, PNG or JPEG.");
  if (file.size > 4_400_000) return refuse("This file is larger than 4.4 MB.");
  say("Uploading…");
  try {
    const kept = await store(type, file);
    say(`Stored ${file.name}.`);
    return kept;
  } catch (e) {
    return refuse(describe(e));
  }
}
