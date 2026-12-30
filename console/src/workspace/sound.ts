// Sound in the page (A1, ADR-0050): record, make a plain WAV (16 kHz, one channel, 16-bit), play.
// Everything stays in this page's memory until it is sent to the Spark, and is dropped after.

const RATE = 16_000;
/** store_artifact's limit; about 2 minutes 15 seconds of this WAV. */
export const MAX_WAV_BYTES = 4_400_000;

async function resample(sound: AudioBuffer): Promise<Float32Array> {
  const length = Math.max(1, Math.ceil(sound.duration * RATE));
  const offline = new OfflineAudioContext(1, length, RATE); // one channel: the browser mixes them
  const source = offline.createBufferSource();
  source.buffer = sound;
  source.connect(offline.destination);
  source.start();
  return (await offline.startRendering()).getChannelData(0);
}

export function wavOf(samples: Float32Array, rate = RATE): Blob {
  const view = new DataView(new ArrayBuffer(44 + samples.length * 2));
  const ascii = (at: number, text: string) => { for (let i = 0; i < text.length; i++) view.setUint8(at + i, text.charCodeAt(i)); };
  ascii(0, "RIFF"); view.setUint32(4, 36 + samples.length * 2, true); ascii(8, "WAVE");
  ascii(12, "fmt "); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  ascii(36, "data"); view.setUint32(40, samples.length * 2, true);
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i] ?? 0));
    view.setInt16(44 + i * 2, Math.round(s * 32767), true);
  }
  return new Blob([view.buffer as ArrayBuffer], { type: "audio/wav" });
}

/** Any sound file this browser can read (MP3, M4A, OGG, WAV…), as a plain WAV. */
export async function fileToWav(file: File): Promise<Blob> {
  const reader = new OfflineAudioContext(1, 1, RATE);
  return wavOf(await resample(await reader.decodeAudioData(await file.arrayBuffer())));
}

/** One recording. ``stop`` gives the WAV and turns the microphone off; ``discard`` only turns it off. */
export class Recording {
  private readonly parts: Float32Array[] = [];
  private constructor(private readonly stream: MediaStream, private readonly context: AudioContext) {}

  static async start(): Promise<Recording> {
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true }, video: false,
    });
    const context = new AudioContext();
    const recording = new Recording(stream, context);
    try {
      await context.audioWorklet.addModule(new URL("./recorder-worklet.js", import.meta.url));
      const node = new AudioWorkletNode(context, "pel-recorder", { numberOfOutputs: 0 });
      node.port.onmessage = (e: MessageEvent<Float32Array>) => recording.parts.push(e.data);
      context.createMediaStreamSource(stream).connect(node);
      await context.resume();
    } catch (e) {
      recording.discard();
      throw e;
    }
    return recording;
  }

  discard(): void {
    for (const track of this.stream.getTracks()) track.stop();
    if (this.context.state !== "closed") void this.context.close();
  }

  /** The recording, or null when it is too short to hold a word. */
  async stop(): Promise<Blob | null> {
    const rate = this.context.sampleRate;
    this.discard();
    const length = this.parts.reduce((n, p) => n + p.length, 0);
    if (length < rate * 0.3) return null;
    const sound = new AudioBuffer({ length, numberOfChannels: 1, sampleRate: rate });
    let at = 0;
    for (const p of this.parts) { sound.copyToChannel(p as Float32Array<ArrayBuffer>, 0, at); at += p.length; }
    this.parts.length = 0;
    return wavOf(await resample(sound));
  }
}

/** Plays one answer at a time; a new one, or the person starting to talk, ends the last. */
export class Player {
  private context: AudioContext | null = null;
  private source: AudioBufferSourceNode | null = null;

  /** Called from a click, so that the browser allows sound later. */
  unlock(): void {
    this.context ??= new AudioContext();
    void this.context.resume();
  }

  async play(wav: ArrayBuffer, onEnd: () => void): Promise<void> {
    this.stop();
    this.context ??= new AudioContext();
    const source = this.context.createBufferSource();
    source.buffer = await this.context.decodeAudioData(wav);
    source.connect(this.context.destination);
    source.onended = () => { if (this.source === source) { this.source = null; onEnd(); } };
    this.source = source;
    source.start();
  }

  stop(): void {
    const source = this.source;
    this.source = null;
    source?.stop();
  }

  close(): void {
    this.stop();
    void this.context?.close();
    this.context = null;
  }
}
