# Connecting a Mac, a phone or a tablet

Three ways in, all through your own Tailscale network. Nothing is published to the internet.

| What | From | Address | Checked on real devices |
|---|---|---|---|
| MCP tools in Claude Code or another MCP host | Mac | `https://<spark>.<tailnet>.ts.net/mcp` | **yes**: Mac with Claude Code, 2026-12-21 and 2026-12-23. The check after the later security changes is still open |
| Workspace | Mac, phone, tablet | `https://<spark>.<tailnet>.ts.net/workspace/` | **Mac: yes**, chat and voice, 2026-12-30 (browser not recorded). Phone, tablet: no, tested at these screen sizes in Chromium only |
| Private viewer | Mac, phone, tablet | `https://<spark>.<tailnet>.ts.net/viewer/` | **no**, as above |

Not reachable from other devices: the operator console and the application API
([APPLICATION_API.md](APPLICATION_API.md)). Both answer on the Spark only.

## On the Spark (the owner)

One-time preparation is in [MAC_CONNECT_TAILSCALE.md](MAC_CONNECT_TAILSCALE.md). To check what is forwarded:

```bash
deploy/tailnet/serve.sh status
```

The gateway must be running with the features you want, for example:

```bash
PEL_ENABLE_WORKSPACE=true PEL_ENABLE_VIEWER=true PEL_ENABLE_LOCAL_INFERENCE=true PEL_ENABLE_DOCUMENTS=true uv run python -m pel_core.gateway
```

While the cooling problem is open, leave out `PEL_ENABLE_LOCAL_INFERENCE` (and so documents): everything
that uses a model puts load on the GPU.

In the Tailscale access rules, allow only your own devices to reach the Spark on ports 443 and 8443.

## Every device: join the tailnet

1. Install Tailscale from its official site or app store and sign in to the same tailnet as the Spark.
2. Turn on Tailscale's DNS, or the Spark's name will not be found. On a Mac:

   ```bash
   tailscale set --accept-dns=true
   ```

3. Open the workspace address. You should see "Your private AI workspace" and a **Sign in** button.
   If the browser warns about the certificate, stop: do not continue past the warning.

## Mac: MCP tools in Claude Code

```bash
claude mcp add --transport http --client-id pel-device-mac-1 --callback-port 33418 mcp-pel https://<spark>.<tailnet>.ts.net/mcp
```

Then run `/mcp` in Claude Code, choose `mcp-pel` and sign in in the browser. Ask "Using mcp-pel, list my tools".

- You see only the tools you are allowed to use. After a grant or role changes, reconnect: the list is remembered.
- Another MCP host must accept a client id that is registered in advance, and use PKCE.
- **What a host receives may go to its own cloud model.** Files and pictures therefore come back only as
  references; open them in the viewer. Details: [MCP_CLIENT_GUIDE.md](MCP_CLIENT_GUIDE.md).

## Phone or tablet: the workspace

1. Turn Tailscale on and open the workspace address in Safari (iPhone, iPad) or Chrome (Android).
2. Sign in. The bottom bar holds four sections; the rest is under **More**.
3. To install it: on an iPhone or iPad *Share*, then *Add to Home Screen*; on Android *Install app* in the menu.
   The app keeps only its own page files. Your data is asked for each time.

- **Notifications** appear only while the page is open, and never say what finished.
- **Camera** (Live): the viewer asks for permission when you press *Start camera*, and turns the camera off when you
  leave the page or lock the phone.
- **Approvals** can be seen on a phone but not given there. That is on purpose.
- **Voice** needs `PEL_ENABLE_SPEECH=true` and the reviewed model files (ADR-0050).

Please use a screen lock. If a phone is lost: sign it out under **Sessions** on another device, remove it in
the Tailscale admin console, and tell the owner.

## If it does not work

| Problem | Likely cause |
|---|---|
| The name is not found | Tailscale is off, or its DNS is not used (step 2) |
| The page does not load | The gateway is stopped, or the path is not forwarded (`serve.sh status`) |
| Sign-in page loads, then "not available for your account" | Your role may not use the workspace |
| "Session ended" often | 15 minutes without use, or the gateway was restarted |
| Claude Code shows an old tool list | Reconnect the server with `/mcp` |
| An answer takes minutes the first time | The model is loading; ask for the job's result again |

More: [TROUBLESHOOTING.md](TROUBLESHOOTING.md).

## Checks still to do on real devices

Write the device, system and browser version next to each.

| Check | Mac | iPhone or iPad | Android |
|---|---|---|---|
| Tools list, one allowed and one refused request in Claude Code | | – | – |
| Sign in, chat, close the page, find the answer on another device | | | |
| Install as an app; open it with the network off (page only, no data) | | | |
| Upload a synthetic file and open it in the viewer | | | |
| Camera starts, shows the red mark, stops when the page is left | | | |
| Sign another browser out; it closes at its next action | | | |
