// Voice in a conversation (A1, ADR-0050). A voice session turns sound into words and words into
// sound; it cannot do anything else. What a person says is written down on the Spark, shown, and
// sent as an ordinary message, so it gets every check a typed one gets. The microphone is on only
// between "Talk" and "Done talking", never while the page is hidden, and the sound is not kept.
// Words shown while someone still talks are a first reading: only the whole recording is sent on.

import { useCallback, useEffect, useRef, useState } from "react";

import { ApiError, FINISHED, api, describe, tool, type MyJob } from "./api";
import { clock, useCountdown } from "../countdown";
import { parts, spoken } from "./say";
import { Player, Recording } from "./sound";

export const VOICE_NAMES: Record<string, string> = {
  us_heart: "Heart (US)", us_michael: "Michael (US)", gb_emma: "Emma (UK)", gb_george: "George (UK)",
};
const MAX_TALK_SECONDS = 55;
const FIRST_WORDS_MS = 1500; // then again as soon as the reading before has come back
/** Fixed words: which job, and what it found, stay on the screen. */
const JOB_FINISHED = "One of your jobs has finished. You can see it on the Automation screen.";

type Listed = { session_id: string; voice: string; turns: number; seconds_left: number };
export type VoiceState = { id: string; ready: boolean; left: number | null };

/** The person's own voice session, if one is waiting or running, and the time it has left. */
export function useVoiceSession(jobs: MyJob[] | null, refresh: () => void): VoiceState | null {
  const id = (jobs ?? []).find((j) => j.tool === "start_voice_session" && !FINISHED.has(j.state))?.job_id ?? null;
  const [listed, setListed] = useState<Listed | null>(null);
  const seen = useRef(false);
  const ready = listed !== null && listed.session_id === id;
  useEffect(() => {
    seen.current = false;
    setListed(null);
  }, [id]);
  useEffect(() => {
    if (id === null) return;
    const read = () =>
      api.get<{ sessions: Listed[] }>("voice").then((r) => {
        const mine = r.sessions.find((s) => s.session_id === id) ?? null;
        if (mine !== null) seen.current = true;
        else if (seen.current) refresh(); // it has ended
        setListed(mine);
      }, () => undefined);
    void read();
    const t = window.setInterval(() => { if (document.visibilityState === "visible") void read(); }, ready ? 5000 : 1000);
    return () => window.clearInterval(t);
  }, [id, ready, refresh]);
  const left = useCountdown(ready ? listed.seconds_left : null);
  return id === null ? null : { id, ready, left };
}

/** Red, on every screen, while a voice session runs. */
export function VoiceIndicator({ voice, onChanged }: { voice: VoiceState; onChanged: () => void }) {
  const stop = () => tool("stop_voice_session", { session_id: voice.id }).then(onChanged, () => undefined);
  return (
    <span role="group" aria-label="Voice session" className="inline-flex items-center gap-2 rounded-full bg-rose-600 py-0.5 pl-2 pr-1 text-xs font-semibold text-white">
      <a href="#/chat" className="whitespace-nowrap"><span aria-hidden="true">● </span>Voice{voice.left !== null ? ` ${clock(voice.left)}` : ""}</a>
      <button type="button" onClick={stop} className="rounded-full bg-white/20 px-2 py-0.5 hover:bg-white/30">Stop</button>
    </span>
  );
}

function problem(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 404 || e.status === 410) return "The voice session has ended.";
    if (e.code === "busy") return "The last turn is still being worked on.";
    if (e.code === "speech_failed" || e.code === "timeout") return "The Spark could not do that turn. Try again.";
  }
  if (e instanceof DOMException) return e.name === "NotAllowedError" ? "This browser does not allow the microphone for this page." : "No microphone could be opened.";
  return describe(e);
}

export type VoiceTools = { session: VoiceState | null; refresh: () => void; finished: number };

/** The voice row under the message box. ``say`` is an answer to read aloud, once per ``key``. */
export function Talk({ voice, onWords, say }: {
  voice: VoiceTools; onWords: (words: string, send: boolean) => void; say: { key: string; text: string } | null;
}) {
  const { session, refresh, finished } = voice;
  const [minutes, setMinutes] = useState(5);
  const [name, setName] = useState("us_heart");
  const [direct, setDirect] = useState(true);
  const [state, setState] = useState<"idle" | "starting" | "recording" | "writing" | "speaking">("idle");
  const [message, setMessage] = useState<string | null>(null);
  const [seconds, setSeconds] = useState(0);
  const [live, setLive] = useState(false); // show my words while I talk
  const [announce, setAnnounce] = useState(true); // say when a job finishes
  const [early, setEarly] = useState("");
  const [preparing, setPreparing] = useState(false); // an answer is on its way to being heard
  const recording = useRef<Recording | null>(null);
  const opening = useRef(0); // a microphone that opens after it is no longer wanted is closed again
  const player = useRef(new Player());
  const reading = useRef(0); // the answer being read aloud; a new number ends the one before
  const making = useRef<Promise<unknown>>(Promise.resolve()); // the part the Spark is making now
  const id = session?.id ?? null;

  const release = useCallback(() => {
    opening.current += 1;
    recording.current?.discard();
    recording.current = null;
  }, []);
  const hush = useCallback(() => {
    reading.current += 1;
    player.current.stop();
    setPreparing(false);
  }, []);
  useEffect(() => {
    const p = player.current;
    return () => { release(); hush(); p.close(); };
  }, [release, hush]);
  useEffect(() => {
    if (id === null) { release(); hush(); setState("idle"); }
  }, [id, release, hush]);
  useEffect(() => {
    const hidden = () => {
      if (document.visibilityState === "visible") return;
      if (recording.current !== null) setMessage("The microphone was turned off because you left the page.");
      release();
      hush();
      setState((s) => (s === "writing" ? s : "idle"));
    };
    document.addEventListener("visibilitychange", hidden);
    return () => document.removeEventListener("visibilitychange", hidden);
  }, [release, hush]);

  const start = () => {
    setMessage(null);
    setState("starting");
    tool("start_voice_session", { minutes, voice: name }).then(refresh, (e: unknown) => setMessage(describe(e))).finally(() => setState("idle"));
  };
  const talk = () => {
    hush(); // talking interrupts the answer
    player.current.unlock();
    setMessage(null);
    const mine = ++opening.current;
    Recording.start().then(
      (r) => {
        if (mine !== opening.current) return r.discard();
        hush(); // something may have started to play while the microphone opened
        recording.current = r;
        setSeconds(0);
        setEarly("");
        setState("recording");
      },
      (e: unknown) => { setMessage(problem(e)); setState("idle"); },
    );
  };
  const done = useCallback(async () => {
    const r = recording.current;
    if (r === null || id === null) return;
    recording.current = null;
    setState("writing");
    try {
      const wav = await r.stop();
      await making.current; // a session does one thing at a time: let an interrupted part finish
      const heard = wav === null ? "" : (await api.sound<{ text: string }>(`voice/${id}/listen`, wav)).text.trim();
      if (heard) onWords(heard, direct);
      else setMessage("I did not hear any words.");
    } catch (e) {
      setMessage(problem(e));
      if (e instanceof ApiError && (e.status === 404 || e.status === 410)) refresh();
    } finally {
      setState("idle");
    }
  }, [id, direct, onWords, refresh]);
  useEffect(() => {
    if (state !== "recording") return;
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000);
    const limit = window.setTimeout(() => void done(), MAX_TALK_SECONDS * 1000);
    return () => { window.clearInterval(t); window.clearTimeout(limit); };
  }, [state, done]);
  useEffect(() => {
    if (state !== "recording" || !live || id === null) return;
    let on = true;
    const wait = (ms: number) => new Promise((go) => window.setTimeout(go, ms));
    const listen = async () => {
      await wait(FIRST_WORDS_MS);
      while (on) {
        await making.current;
        const wav = on ? await recording.current?.soFar() : null;
        if (!on) return;
        if (wav) {
          const words = api.sound<{ text: string }>(`voice/${id}/listen`, wav);
          making.current = words.catch(() => undefined); // "Done talking" waits for this one
          const text = await words.then((r) => r.text.trim(), () => null);
          if (!on || text === null) return; // the whole recording is still written down at the end
          setEarly(text);
        }
        await wait(500);
      }
    };
    void listen();
    return () => { on = false; };
  }, [state, live, id]);

  /** Read an answer aloud, part by part: each part is asked for while the ones before it play. */
  const read = useCallback(async (session: string, words: string) => {
    hush();
    const mine = reading.current;
    setPreparing(true);
    const wanted = () => mine === reading.current;
    const quiet = () => setState((s) => (s === "speaking" ? "idle" : s));
    try {
      for (const text of parts(words)) {
        await making.current;
        if (!wanted()) return;
        const sound = api.speech(`voice/${session}/speak`, { text });
        making.current = sound.catch(() => undefined);
        const wav = await sound;
        if (!wanted()) return; // they are talking, or stopped it
        await player.current.add(wav);
        if (!wanted()) return;
        setState("speaking");
      }
    } catch (e) {
      if (wanted()) setMessage(problem(e));
    }
    if (!wanted()) return;
    setPreparing(false);
    player.current.whole(quiet); // what was made still plays to its end
  }, [hush]);

  const said = useRef<string | null>(null);
  useEffect(() => {
    if (say === null || id === null || said.current === say.key) return;
    said.current = say.key;
    const words = spoken(say.text);
    if (!words || recording.current !== null || document.visibilityState !== "visible") return;
    void read(id, words);
  }, [say, id, read]);

  const told = useRef(finished);
  useEffect(() => {
    if (told.current === finished) return;
    if (id === null || !announce) { told.current = finished; return; }
    if (state !== "idle" || preparing) return; // never over the person or an answer: said after it
    told.current = finished;
    if (document.visibilityState === "visible") void read(id, JOB_FINISHED);
  }, [finished, id, announce, state, preparing, read]);

  const small = "rounded-lg border border-slate-300 bg-white px-2 py-1 text-sm dark:border-slate-700 dark:bg-slate-900";
  const button = "rounded-lg border border-slate-300 px-3 py-1 text-sm hover:bg-slate-100 disabled:opacity-50 dark:border-slate-700 dark:hover:bg-slate-800";
  return (
    <div role="group" aria-label="Voice" className="mt-2 border-t border-slate-200 pt-2 dark:border-slate-800">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        {session === null ? (
          <>
            <button type="button" className={button} disabled={state === "starting"} onClick={start}>Start voice</button>
            <select aria-label="Voice session length" value={minutes} onChange={(e) => setMinutes(Number(e.target.value))} className={small}>
              {[1, 2, 5, 10].map((m) => <option key={m} value={m}>{m} min</option>)}
            </select>
            <select aria-label="Voice to answer with" value={name} onChange={(e) => setName(e.target.value)} className={small}>
              {Object.entries(VOICE_NAMES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
            <span className="text-xs text-slate-500">Your voice stays on this Spark and is not kept.</span>
          </>
        ) : !session.ready ? (
          <span role="status">Starting voice…</span>
        ) : state === "recording" ? (
          <>
            <button type="button" className="rounded-lg bg-rose-600 px-3 py-1 text-sm font-medium text-white hover:bg-rose-500" onClick={() => void done()}>Done talking</button>
            <button type="button" className={button} onClick={() => { release(); setState("idle"); }}>Discard</button>
            <span role="status" className="font-semibold text-rose-700 dark:text-rose-300">● Microphone on, {clock(seconds)}</span>
          </>
        ) : (
          <>
            <button type="button" className={button} disabled={state === "writing"} onClick={talk}>Talk</button>
            {state === "writing" && <span role="status">Writing down what you said…</span>}
            {state === "speaking" && <button type="button" className={button} onClick={() => { hush(); setState("idle"); }}>Stop speaking</button>}
            <label className="text-xs"><input type="checkbox" checked={direct} onChange={(e) => setDirect(e.target.checked)} /> Send my words right away</label>
            <label className="text-xs"><input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} /> Show my words while I talk</label>
            <label className="text-xs"><input type="checkbox" checked={announce} onChange={(e) => setAnnounce(e.target.checked)} /> Say when a job finishes</label>
          </>
        )}
      </div>
      {state === "recording" && early && <p aria-label="Your words so far" className="mt-1 text-sm italic text-slate-600 dark:text-slate-300">{early} …</p>}
      {message && <p role="status" className="mt-1 text-xs text-slate-600 dark:text-slate-300">{message}</p>}
    </div>
  );
}
