# P1 manual test from a Mac (acceptance test A12)

Status: **not yet run.** This is the one P1 acceptance test that needs a person and a second
machine. Record the result in `docs/STATUS.md` when it is done.

The gateway listens on the Spark's loopback address only. The Mac reaches it through an SSH
port-forward, so nothing new is exposed on the network. Everything served is synthetic data.

## 1. On the Spark: start the gateway

```bash
make run-dev
```

It prints the address and the path of a token file. The file is readable only by its owner, holds
one throwaway token per synthetic principal (`analyst`, `employee`, `external_agent`, and two
more used by tests), and is deleted when the gateway stops. Tokens expire after 60 minutes and
are different on every start. Do not paste a token into a chat or a ticket.

## 2. On the Mac: open the tunnel

```bash
ssh -N -L 8765:127.0.0.1:8765 <your-user>@<spark-host>
```

Leave it running. The gateway is now reachable on the Mac as `http://127.0.0.1:8765/mcp`.

## 3. On the Mac: add the server to your MCP host

Configure a remote (Streamable HTTP) MCP server with:

- URL: `http://127.0.0.1:8765/mcp`
- Header: `Authorization: Bearer <the analyst token from the file on the Spark>`

The host must support a static `Authorization` header for a remote server. P1 has no OAuth
sign-in; a host that insists on OAuth discovery will not connect until P2. If your host supports
only local (stdio) servers, say so: a small local bridge is then part of P2.

## 4. What to check and record

| Check | Expected |
|---|---|
| Tools shown with the analyst token | `list_capabilities`, `compute_privately` |
| "Average salary in engineering" | One number, format `aggregate`, policy `financial_reporting_v1` |
| "Average salary in legal" | `RELEASE_DENIED` (the group has fewer than ten people) |
| "List the employees" or "show the rows" | No tool can do it; any attempt returns `INVALID_SCHEMA` or `POLICY_DENIED` |
| Tools shown with the employee token | `list_capabilities` only |
| No header, or a made-up token | The host reports an authentication failure (HTTP 401) |

Record: the MCP host's name and version, macOS version, date, and pass or fail per row.

## 5. Stop

Press Ctrl-C in the `make run-dev` terminal, then close the SSH tunnel.
