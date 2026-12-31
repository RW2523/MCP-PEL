# ADR-0053: Long video work pauses while the board is hot

- Status: accepted (2026-12-31)
- Related: ADR-0038 (video generation), the heat guard (2026-12-26, `docs/references/KNOWN_ISSUES.md`)

## Context

Making a video keeps the GPU at about 92 W and 96 % for minutes. This Spark cannot carry that heat away: it
froze three times on 24 and 25 December. The heat guard can only stop such a job, so a
longer video could not finish. On 2026-12-31 even a one-second clip took the board to 84 °C.

## Decision

1. **While a video is made, MCP-PEL holds its own ComfyUI container still** (`docker pause`) when the hottest
   board zone reaches `PEL_HEAT_PAUSE_C` (70 °C), and lets it go on at 10 °C less. The work continues where it
   stopped; nothing is computed twice.
2. **A pause lasts at most 20 seconds**, because requests to the program wait at most 30, and the program then
   runs for at least one second.
3. **The container runs with `CUDA_LAUNCH_BLOCKING=1`.** Without it, the program had already queued several
   seconds of GPU work, which went on during a pause.
4. **The program always goes on afterwards**: when the job ends, fails or is cancelled the pause ends too, and
   stopping the container ends a pause first. A container left paused by a dead gateway is stopped when the next
   gateway starts.
5. **The heat guard stays as it was.** It still stops a running GPU job at `PEL_HEAT_STOP_C`. Pacing is not a
   safety limit; it only makes reaching that limit unlikely.
6. Pacing touches one container by its fixed name, through its reviewed profile. It never changes fans, clocks or
   power, and never touches another program.

## Consequences

- Videos take longer: much of the time is spent waiting. Measured times are in `docs/BENCHMARKS.md`.
- In K3s mode the profile has no pause, and video is not offered there (2026-12-31).
- A failed pause is undone and tried again, up to five times in a row; before, one failure ended pacing for the rest of
  the video. Cancelling a job during a pause lets the program run at once, so that it can be told to stop.
- Text, images and picture reading are not paced: they take seconds and stayed below the limits.
- This is a way to live with the heat, not a repair. Better cooling is still needed for 720p.
