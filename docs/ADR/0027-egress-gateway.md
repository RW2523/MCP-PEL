# ADR-0027: The egress gateway and external-effect workflows (E5b)

Status: Accepted (2026-12-22). Built and verified. The news feeds were verified over the real
internet on the Spark; Telegram was verified with a real message to the owner's chat
(2026-12-22); the calendar waits on the owner's ICS link (see Owner steps). Egress is off unless `PEL_ENABLE_EGRESS` is set.

## Context

Until now nothing in MCP-PEL reaches the internet:
- containers and sandboxes have no route and a dead resolver;
- the gateway talks only to its own loopback services;
- `external_effect` capabilities are refused outright (`GatewayService._dispatch`).

The extended requirements ask for three features:
- `generate_news_digest`: scheduled briefings from approved sources;
- `negotiate_calendar`: coordinate meetings with explicit authorization;
- `send_agent_notification`: approved notifications through configured channels.

The roadmap (E5b) also requires:
- no request reaches a destination off the allowlist, tested from every pool and sandbox;
- each effect has an approval bound to its exact content;
- revocation stops pending effects;
- nothing private reaches a destination without a release decision.

## Owner decisions (2026-12-22)

- **Build all three:** the news digest, notifications and calendar coordination.
- **Notifications** go through a **Telegram bot, to the owner's own chat only**. No other
  recipient exists.
- **News sources:** the starter list proposed and approved. Five RSS feeds, five hosts:
  - `developer.nvidia.com/blog/feed` (NVIDIA Technical Blog);
  - `rss.arxiv.org/rss/cs.AI` (arXiv cs.AI);
  - `huggingface.co/blog/feed.xml` (Hugging Face blog);
  - `news.ycombinator.com/rss` (Hacker News front page);
  - `feeds.arstechnica.com/arstechnica/index` (Ars Technica).
- **Calendar:** **read-only, through the calendar's private ICS link.** MCP-PEL proposes free
  slots; the owner sends invites. Nothing is written to the calendar and no account login is
  used.
- **Approvals: self-only pre-approval.**
  - A message to the owner alone, from a schedule the owner approved once, is sent without asking
    each time; its content is checked to hold nothing private.
  - Any other effect needs an approval bound to its exact content.

## Decision (design to build)

1. **One egress gateway.** `pel_core.egress` is the only code that may open a connection beyond
   loopback. A security test pins this, as it pins the process and HTTP users today. Every
   request is checked:
   - **Destinations:** HTTPS only, port 443, an exact host and path prefix from a reviewed
     allowlist.
     - Public destinations (the five feeds, `api.telegram.org`) are in a reviewed file in the
       repository.
     - Private ones (the ICS link, which embeds a secret) are in an owner-only file outside Git,
       like the coder's registry.
   - **Address checks:** the gateway resolves the name and refuses loopback, private, link-local,
     CGNAT, tailnet and multicast addresses. It then connects to the address it checked, so DNS
     rebinding cannot redirect it.
   - **Redirects:** none, or only to the same allowlisted host and path prefix.
   - **Bounds:** 15 s; response caps (feeds 2 MiB, ICS 1 MiB, Telegram 64 KiB); expected content
     types; no cookies.
   - **No identity:** a fixed User-Agent carrying nothing about the owner.
   - **Audit:** every request records the destination id, method, status, byte counts and
     duration; never a URL path, query, token or body.
2. **Containers and sandboxes stay offline.** Fetching happens in the gateway process through
   the egress module only. Fetched content is untrusted: feeds and ICS are parsed only in the
   confined sandbox (DOCTYPE and entities refused for XML), into bounded JSON, as for
   presentations. Tests check that no pool, job or sandbox can reach a destination directly.
3. **`external_effect` is enabled only through the egress gateway and an approval.** A
   notification is a job (`send_agent_notification`), so revocation, expiry and cancellation
   stop a pending one. Its text passes the release guard:
   - **Allowed:** L0 or L1 text only, which means fixed texts and text derived from the approved
     public feeds.
   - **Private results** (calendar proposals, anything from private data) are never put in a
     message. The message says only that a result is ready in the viewer or over MCP.
   - **Approval:** self-only pre-approval is an approval bound to the schedule (template, inputs,
     destination: the owner's chat). Any other send is a digest-bound approval of its exact
     text.
4. **Credentials** live owner-only on the Spark:
   - the bot token in `~/.config/mcp-pel/secrets/telegram_bot_token`;
   - the chat id and the ICS link in the owner-only egress file.

   They are never logged, never in Git, and never sent anywhere but their own destination.
   The Telegram token appears only in the path of requests to `api.telegram.org`, which the
   audit never records.
5. **The three features as templates and schedules (E5a), no new engine.**
   - **`generate_news_digest`:**
     1. fetch the approved feeds through the egress gateway;
     2. parse them in the sandbox;
     3. `generate_text` writes a short digest (feed text is data, never instructions);
     4. the digest (L0) goes to the viewer and MCP, and its summary to the owner's Telegram.
   - **`negotiate_calendar`:**
     1. fetch the ICS link;
     2. parse busy times in the sandbox;
     3. compute free slots deterministically (working hours, length, days ahead), not by the
        model;
     4. the result is private: returned to the owner over MCP and the viewer; Telegram gets
        "your meeting proposals are ready".
   - **`send_agent_notification`:** a fixed or digest-derived L0/L1 text to the owner's chat.

## As built (2026-12-22)

- **`pel_core.egress`** is the only module that connects beyond loopback; the security guard pins
  it.
  - It uses the standard library's HTTPS client, connected to the checked address, with the
    system's certificate store and TLS 1.2 or newer.
  - The public destinations are in `egress/destinations_v1.toml`. The owner's chat and calendar
    are in `~/.config/mcp-pel/egress.toml` (mode 600), each bound to one MCP-PEL `user_id`. Only
    that person may use them, never an agent.
- **Tools.**
  - `read_news_feeds`: read, L0; parsed in the sandbox; items shared fairly across the feeds.
  - `propose_meeting_times`: read, L2; the ICS is parsed in the sandbox; slots are computed by
    fixed rules.
  - `send_agent_notification`: an external effect, the only one allowed in dispatch
    (`EXTERNAL_EFFECTS`). Its exact text is approved, then it runs as a write job.
- **Workflows.**
  - `news_digest_v1` and `meeting_proposals_v1` end in a gated notify step, handled by the engine:
    the owner's chat only, L0/L1 text only.
  - Fixed text takes the labels of the nodes it quotes, so "proposals ready" after a private step
    is L0.
  - A template with an ungated external effect is refused.
- **Standing approvals** (migration 0019): `max_uses` and `uses`, and `approval_uses` for each
  job. Templates set `standing_approval_days` (up to 30) and `standing_approval_runs`.
- **Results.**
  - Unit: `tests/unit/test_e5b_egress.py` (40). Addresses, destinations, redirects, sizes, types,
    audit without paths or tokens; RSS and Atom; DTDs refused; ICS with weekly repeats and
    exclusions; deterministic slots; notifier; notify step; template rule; the overflow
    regression.
  - Service: `tests/services/test_e5b_egress.py` (5). A feed resolving to a private address is
    never contacted; egress is off by default; exact-text approval; the owner's chat only;
    standing approval over two digests; meeting slots private, fixed note only.
  - Device: `tests/services/test_e5b_egress_device.py`. The five feeds over the real internet,
    30 items in 1.5 s, all `ok`. This found that 150 items overflowed the sandbox's 16 KB answer;
    the items are now shared and trimmed.

## Owner steps needed before verification on the Spark

1. Create a Telegram bot with @BotFather, and send it `/start` from your own account.
2. Store the bot token owner-only on the Spark, without showing it to anyone:
   `install -m 600 /dev/stdin ~/.config/mcp-pel/secrets/telegram_bot_token`, then paste it and
   press Ctrl-D.
3. Copy your calendar's private ICS address (Google: Settings > your calendar > "Secret address
   in iCal format"). Treat it like a password.
4. Write `~/.config/mcp-pel/egress.toml` (then `chmod 600`):

   ```toml
   [telegram]
   chat_id = 123456789          # your own chat with the bot
   user_id = "user-analyst-a"   # the MCP-PEL user it belongs to
   [calendar]
   ics_url = "https://calendar.google.com/calendar/ical/.../basic.ics"
   user_id = "user-analyst-a"
   ```

   Find the chat id by sending the bot a message and opening
   `https://api.telegram.org/bot<token>/getUpdates` in your own browser.
5. Start the gateway with `PEL_ENABLE_EGRESS=true`.

Each of these is the owner's; Claude never asks for the token or the address in chat.

## Consequences

- MCP-PEL gains internet access for the first time, through one audited, allowlisted path.
  Adding a destination is a reviewed change to a file, never a caller's or model's choice.
- Telegram's servers see the messages, which is why only L0/L1 text is ever sent.

## Correction (2026-12-31)

The calendar reader ignored event lengths given as `DURATION`, miscounted repeats every second week, dropped old daily
events, read an unknown time zone as another one, and cut its list without saying so. It now follows them, and the answer
has a required `calendar_complete`: false means that something could not be followed or was cut, and a person must check.
