# ADR-0051: Recorded video is rebuilt, looked at and cut in a confined step

- Status: accepted (2026-12-31)
- Requirements: Stage 2 "analyze_video" and "process_video"; blueprint §10 `analyze_video`
- Related: ADR-0033 (confined readers), ADR-0038 (video generation), ADR-0049 (pictures of pages),
  ADR-0050 (speech)

## Context

A person wants to ask what a recorded video shows and to take a part of it. Video files are the most
complicated thing MCP-PEL accepts: a decoder reads hostile input, a playlist can name other files or
addresses, and a phone writes the place and the owner's name into the file. Qwen4 can look at
pictures; it is not given video files.

## Decision

1. **DGX OS's own ffmpeg, only inside a confined step** (`pel_core.sandbox.video_step`): no
   download. The step may execute `/usr/bin/ffmpeg` and `/usr/bin/ffprobe` and nothing else, has no
   network, reads one file, and has memory, time, processor and output limits. The input is opened as
   MP4 (`-f mov`) with only the `file` protocol, so a playlist or a list of files is not followed.
   The gateway never opens a video itself.
2. **A video is rebuilt when it is stored.** One picture track (H.264 or H.265) and one AAC sound
   track are copied into a new MP4 without metadata, chapters, data tracks or the messages between
   pictures. Anything else is refused. At most 16 MiB, 10 minutes and 4096 x 2304 points.
3. **16 MiB only from the workspace.** MCP and the application API keep their 6 MB request limit
   (about 4.4 MB of video); other file types keep their limit everywhere.
4. **`analyze_video`** draws up to 8 small pictures spread over the video, asks the local vision model
   about each one in plain text, and sums them up (or answers the person's question) from those
   descriptions. Where speech is on, the first 8 minutes of sound are written down too. Labels up to
   L2; an L3 video is never shown to a model. The model has no tools: words or signs in a video are
   content, never an instruction. The answer says it is model-made and lists the moments it saw.
5. **`process_video`** makes a new private file: a cut of up to 2 minutes, one picture, or the sound.
   It keeps the video's label, lives at most 7 days and never longer than the video, and only its
   handle is returned. It never runs twice for one job.
6. **Times are whole milliseconds** (`start_ms`, `end_ms`): signed requests hold no decimal numbers.
7. Cutting runs in its own `video` pool on the processor's efficient cores and stops claiming work
   when the board is hot; `analyze_video` runs in the GPU-guarded `ocr` pool.

## Consequences

- The model sees moments, not motion. Something that happens between two pictures is missed, and the
  tool says so.
- Metadata is removed, faces and places *in the picture* are not.
- ffmpeg is large and has had security defects. The confined step limits what a defect can reach; it
  does not prevent one. Ubuntu's updates to ffmpeg still matter.
- Video formats other than MP4/MOV with H.264 or H.265 must be converted by the person first.
- Without ffmpeg on the machine neither tool is offered and videos cannot be uploaded.
