# ADR-0020: Unified resource manager and observability (E1)

Status: Accepted (2026-12-21), extended phase E1 (`docs/EXTENDED_ROADMAP.md`).

## Context

The owner's extended requirements (sections 8, 9 and 11) ask for one view of the Spark's GPU,
unified memory, storage, thermal and power state, with alerts, quotas, clean-up and model
unloading. Telemetry must be measured, or else reported as unavailable. MCP-PEL already has
memory reservations (P3.6), a live `MemAvailable` check, app lifecycle state, artifact and payload
retention, and a console status view.

What this Spark offers, checked on 2026-12-21:
- `nvidia-smi` reports GPU utilization, temperature, power draw, SM clock, and per-process GPU
  memory (`--query-compute-apps`). Total and used GPU memory are `[N/A]`: on the GB10 the GPU
  shares the 128 GB of system memory.
- `/proc/meminfo`, `/proc/stat` and `/proc/loadavg` report memory, CPU time and load.
- `/sys/class/thermal` has seven ACPI zones. `hwmon` reports NVMe temperatures. There is no
  system power sensor.
- NVIDIA's DGX Dashboard (port 11000) is a UI, and `nvidia-dgx-telemetry` is NVIDIA's usage
  reporting. Neither offers a local metrics API to reuse. DCGM is not installed.

## Decision

1. **One collector, `pel_core.system`**, reads those sources with fixed commands and timeouts.
   Every reading carries its value, unit and source, or `available: false` with a reason. Nothing
   is estimated and shown as measured. The collector reads; it changes nothing.
2. **Memory is one pool.** The memory view shows physical memory, `MemAvailable`, swap,
   MCP-PEL's reservations and the GPU processes' allocations as parts of the same 128 GB. It never
   shows them as separate CPU and GPU memories.
3. **Admin authority only.** Readings, alerts and actions are console APIs under Cedar actions
   held by `pel_operator` (ADR-0018), never MCP tools. GPU process names and directory sizes are
   operator information. A metrics endpoint (Prometheus text format) is served by the console
   process on loopback. It carries counts and measurements only, never a prompt, document, token,
   result or person.
4. **Alerts are deterministic rules over readings:** memory pressure, disk space, GPU
   temperature, failed or incompatible apps, and reservations near capacity. Each alert names its
   rule, threshold and reading.
5. **Actions reuse what exists:**
   - storage clean-up runs the existing artifact sweep and payload purge;
   - quotas extend artifact retention;
   - "unload a model" goes through the gateway's lifecycle (the only controller of the apps) by
     a command the gateway picks up, never by the console touching containers.
6. **Exporters (Node Exporter, a GPU exporter, Prometheus, Grafana) are not installed now.**
   Each is a download and a new service; they need the owner's approval. The metrics endpoint
   lets any of them scrape MCP-PEL later without changes.

## Consequences

- Operators get one truthful view; ordinary users and agents get nothing new.
- E2 (worker pools) and E7 (resource-aware planning) read the same collector.
- Measurements that the GB10 does not provide stay visibly unavailable.
