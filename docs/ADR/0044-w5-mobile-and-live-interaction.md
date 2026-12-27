# ADR-0044: W5 mobile and live interaction in the workspace

Status: Accepted (2026-12-27) for everything below. The **microphone is blocked**: it needs A1's
speech models (a download and GPU load, which waits for the owner's cooling check). Requirements:
`docs/WORKSPACE_REQUIREMENTS.md` (W5).

## Context

Several W5 items already exist:
- the workspace is responsive, its navigation moves to the bottom on a phone, and it installs as
  an app with MCP-PEL's own manifest and service worker (W1, ADR-0035);
- live vision is in the managed viewer from the person's own camera (E4, ADR-0024);
- durable jobs continue when the browser goes away, and the person sees them with `list_my_jobs`
  (W4, ADR-0039);
- approvals are shown in the workspace and decided only by the owner (ADR-0039).

What was missing:
- a way to start, change and stop a live session from the workspace;
- the time a session has left, shown wherever the person looks;
- rules that release the camera when the person stops looking;
- a phone layout that still works with eight or more sections;
- a way to learn that work finished without keeping the Automation screen open;
- an install button;
- viewers that read well on a narrow screen.

The owner decided on 2026-12-27 to **keep approvals off the phone**: the workspace shows them
on every device, and they are decided with `pelctl` or the console only, as in ADR-0039.

## Decision

1. **Live screen.**
   - The workspace gets a Live section when the person may use `start_vision_session`.
   - It starts, changes and stops sessions through the existing allowlisted relay. Four tools are
     added to `WORKSPACE_TOOLS`: `start_vision_session`, `get_vision_observations`,
     `update_vision_session` and `stop_vision_session`.
   - Running sessions are found with `list_my_jobs` (`start_vision_session`, active), so there is
     no new listing tool.
   - Camera frames still come only from the person's signed-in managed viewer (ADR-0024). The
     Live screen links to `/viewer/#vision` and never opens a camera itself. The workspace's
     `Permissions-Policy` keeps denying the camera and microphone.
2. **Explicit lifetimes and a visible indicator.**
   - `get_vision_observations` 0.2.0 and the viewer's session list report `seconds_left`: the
     time until the session ends, or null while the model is still loading.
   - The workspace header shows a red "Live camera" indicator with the time left and a Stop
     button, on every screen, while any of the person's sessions runs.
   - The viewer shows the same indicator while its camera is on.
3. **Termination rules.** A session ends:
   - at its lifetime (1 to 10 minutes, fixed when it starts);
   - when the person presses Stop in the workspace, the viewer or over MCP;
   - when the grant ends or is revoked, or a role is removed (re-checked every 5 seconds and
     before every frame, ADR-0024);
   - on the owner's emergency stop (ADR-0033).

   The viewer's camera is released when the page is hidden (another app, a locked phone, another
   tab), when the session ends, and when the panel closes. The session itself keeps running until
   one of the rules above ends it, and the person can turn the camera on again. Nothing ever asks
   for the microphone: `audio: false` is fixed, and both pages' policies deny it.
4. **Phone layout.**
   - On a narrow screen the bottom bar shows at most four sections (Home first, then Chat, Live
     and Automation when the person has them) plus "More". "More" opens a list of the rest.
   - The Home screen shows how many of the person's jobs are running and links to Automation.
5. **Job monitoring across devices.**
   - The shell checks `list_my_jobs` every 15 seconds while the page is visible (paused while
     hidden, checked again when it becomes visible). It shares the answer with Automation, so
     the list is fetched once.
   - Jobs belong to the person, not the browser, so work started on the Mac shows on the phone.
     It keeps running after a browser closes and is fetched again through `get_job_result`
     (ADR-0032).
6. **Secure notifications.**
   - A new preference, `notify_finished`, is off by default and stored on the Spark (migration
     0034).
   - When the person turns it on, the browser's own permission prompt appears, and only from that
     click.
   - The notification text is fixed: "A job finished. Open the workspace to see it." It never
     carries a tool name, an input or a result, because phones show notifications on the lock
     screen.
   - Notifications are raised by an open workspace page only. There is no web push: it would
     route through Google's or Apple's push services, an egress this project has not approved.
7. **Install.** Settings shows "Install as an app" when the browser offers it
   (`beforeinstallprompt`), and otherwise one line on how to add it to the home screen.
8. **Responsive viewers.**
   - The managed viewer's lists, file views and HR records fit a phone.
   - Text and code keep their line breaks, wrap on narrow screens and scroll sideways when a
     line cannot wrap.

## Consequences

- No new execution path, no new authority, no new egress: every action is one gateway call under
  the person's context.
- Notifications reach the person only while a workspace page is open on that device; the
  Telegram notifications of ADR-0027 remain the way to be told when nothing is open.
- Blocked: the microphone and voice sessions (A1: speech-model download and GPU, after the cooling
  check). Not verified: a real phone (R1) and the real vision model behind the Live screen (GPU).
