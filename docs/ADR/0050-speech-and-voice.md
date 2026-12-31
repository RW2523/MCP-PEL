# ADR-0050: Speech and voice

Status: accepted (owner: "Yes, download them", 2026-12-30). Run on the DGX Spark with the real models the same
day, on synthetic sentences. The owner tried it from a Mac later that day.

## Context

Speech and voice are mandatory (A1). The owner's rule: "Voice instructions must follow exactly the same
permission, approval and disclosure controls as text instructions", and microphone sessions "must have explicit
lifetimes, visible indicators and termination rules". The GPU still runs hot, so speech should not need it.

## Decision

1. **Three downloads, all approved and pinned** (`deploy/model-profiles/speech-models.lock.json`, `uv.lock`):

   | Part | Use | Licence | Size |
   |---|---|---|---|
   | sherpa-onnx 2.0.4 | runs both models | Apache-2.0, **contains espeak-ng code (GPL-3.0-or-later)** | about 30 MB |
   | Parakeet TDT 0.6B v3, int8 | speech to text, 25 European languages | CC-BY-4.0, credit NVIDIA | 672 MB |
   | Kokoro 82M v1.0 | text to speech, English | Apache-2.0; its espeak-ng data is GPL-3.0-or-later | 354 MB |

   Because of the GPL parts the library is a separate `uv` dependency group, not a dependency of the `mcp-pel`
   package. Only the confined speech step loads it, and MCP-PEL redistributes none of it. Anyone who ships a
   built image or bundle with it must meet the GPL for that bundle.
2. **A library in a confined step, not a server** (`pel_core.sandbox.speech_step`). Each step loads its model (about one
   second), does one piece of work and ends. It has no network, can run no program, can read only the model files and
   has the usual kernel caps. It uses the processor's efficient cores only (four threads to
   write down, eight to speak) and no GPU. The files' hashes are checked before use; a
   changed file fails closed.
3. **Sound is plain WAV only.** `check_wav` accepts 16-bit PCM and rebuilds the file from its samples, so names and
   notes inside it are dropped. The Spark decodes no compressed sound: the browser converts MP3, M4A and others.
4. **Four tools** (`PEL_ENABLE_SPEECH`, off by default): `transcribe_audio` and `generate_audio` for private files (labels
   up to L2; sound plays only in the managed viewer), `start_voice_session` and `stop_voice_session` for the workspace.
   Four stock voices. There is no voice cloning and no input for a sample of someone's voice.
5. **A voice session can only turn sound into words and words into sound.** The page shows the words and sends them as
   an ordinary message. So a spoken request takes the same path as a typed one: policy, approvals, release guard and
   ledger. Nothing in the voice path can call a tool or decide an approval.
6. **Lifetimes and indicators.** A session lasts 1 to 10 minutes, ends after 2 minutes without a turn, and ends when the
   grant ends or is revoked (checked before every turn and every five seconds), on Stop and on the emergency stop. The
   microphone is on only between "Talk" and "Done talking" (at most 55 seconds), and is released when the page is
   hidden. A red indicator with the time left and Stop is on every workspace screen.
7. **Nothing said is kept.** Sound and words of a turn stay in memory until it is answered. The job stores the number of
   turns and why it ended; the audit record has no content. What a person sends as a message is stored like any message.
8. **Speech has its own pools** (`audio`, `voice`; migration 0039) and the heat guard covers them: the processor heats the
   same board.

9. **An answer is read in parts** (added 2026-12-31). The page cuts the words at sentence ends and asks for one part at a
   time, while the parts before it play. The first part is short (about 100 characters); the next ones are as long as the
   Spark can make in the time that is left (at most 300, or 380 to keep a sentence whole). Each part is an ordinary speak
   turn: same permission check, same audit record. Talking, Stop speaking, or leaving the page ends the reading, and no
   further part is asked for. `turns` in the job's result counts parts.

10. **Words while you talk** (added 2026-12-31, off unless ticked). The page sends the recording so far as an ordinary
    listen turn, again and again, and shows the words as a first reading. They are never sent as a message: at the end the
    whole recording is written down once more, and only that counts. "Done talking" waits for the reading in progress
    (up to about 2.4 s).
11. **A finished job is said aloud** (added 2026-12-31, on in a voice session, can be unticked). The words are fixed and
    name no job and no content. It waits until the person has stopped talking and the answer has been read. Only while
    the conversation is open on the screen.

## Not built

- Recognition by a true streaming model, and sound streamed out of a single step. They need another model.
- **Full duplex** (listening while it speaks). Judged not feasible with this design: every reading costs about 2.4 s, and
  the microphone would hear the Spark's own voice. Talk interrupts an answer with one press instead.
- Separate voice commands for workflows and coding agents. Spoken words reach what a typed chat message reaches.
- Compressed sound through MCP or the API. Languages other than English for speaking.

## Consequences

- The fast cores heated the board to 83 °C while a long answer was spoken (seen 2026-12-30), so the step keeps itself on
  the efficient cores: at most 55 °C with the longest text. A long answer takes about 1.7 times as long to prepare. On a
  machine whose cores are all alike it uses any of them. Eight threads fail on long recordings (address-space cap).
- A turn costs about 2.4 s to write down and 3.5 s to speak a sentence, most of it loading the model. Keeping a model
  loaded would be faster, but would need a long-lived process that holds what people say.
- Reading in parts loads the model once for each part, so a whole answer takes longer to make (21 s instead of about 12 s
  for 637 characters), but its first words come after 3.5 s. A person who interrupts waits until the part being made is
  finished (up to about 8 s) before their own words are written down; they are not lost.
- Recognition can be wrong, so the page shows the words. "Send my words right away" can be switched off to correct them.
- `store_artifact` takes about 4.4 MB: 2 minutes 15 seconds of sound at 16 kHz.
