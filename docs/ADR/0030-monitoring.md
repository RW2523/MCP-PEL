# ADR-0030: Prometheus and Grafana monitoring (final stabilization)

Status: Accepted (2026-12-22). The owner approved Prometheus v3.13.7 and Grafana 13.3.4 (pinned
ARM64 images). Running on the Spark, see "Verified".

## Context

The owner asked for Prometheus and Grafana monitoring of:

- CPU and GPU utilization, unified-memory pressure, storage;
- temperature and power;
- application health and worker utilization;
- job latency and throughput, resource reservations;
- security refusals and service failures.

Important information should also appear in the operator console. Private prompts, documents
and credentials must never pass through monitoring.

E1 (ADR-0020) already had a measured snapshot and a loopback `/metrics` on the console. Before
this, NVIDIA's DGX dashboard and no exporter were available. Node Exporter and a GPU exporter were
not adopted: `/metrics` already measures what is needed from `/proc`, `/sys` and `nvidia-smi`.
DCGM does not report memory on the GB10's unified memory either.

## Decision

- **One source: the console's `/metrics`.** It now adds operational figures from the database:
  - worker busy state, utilization and finished counts;
  - unfinished and finished jobs per pool;
  - job p50 and p90 run time and p50 queue wait over the last hour;
  - reservations by holder;
  - refusals and errors by reason code over the last hour;
  - job failures by error code;
  - application failures;
  - free disk against the admission floor.

  These are counts, codes and seconds only, with no person, tenant, argument or result. A
  missing grant or table reads as no data, never as zero.
- **The scrape listener.** With `PEL_MONITORING_SCRAPE_ADDRESS` set, the console also serves
  `/metrics`, and nothing else, on that address, port 9466. That is the host's address on the
  no-egress Docker network (`monitoring.sh address`). The setting accepts only a private address
  that is not loopback, unspecified or in the tailnet range. The listener sits behind `FailClosed`.
- **Prometheus and Grafana** (`deploy/monitoring/monitoring.sh start | stop | status | address`):
  - both run on `mcp-pel-noegress`: no NAT, dead resolver, so no internet and no DNS;
  - both are published on 127.0.0.1 only (9090, 3000);
  - read-only roots, all capabilities dropped, no-new-privileges, the owner's user, and memory,
    CPU and process caps;
  - Prometheus has one scrape target, 15 days of retention and a 4 GB cap;
  - Grafana:
    - its only data source is that Prometheus;
    - analytics, update checks, news, the plugin catalogue, preinstalled plugins, external
      snapshots and gravatar are off;
    - no anonymous access or sign-up;
    - the admin password is an owner-only secret generated on first start and never printed;
    - one provisioned, read-only dashboard, "MCP-PEL overview", with 13 panels.
- **Console.** The Orchestration tab shows workers, pools, containers, budgets and container use;
  the System tab shows measured state and alerts.
- **Licence.** Grafana is AGPL-3.0. It runs unmodified as a separate service, and MCP-PEL neither
  links nor distributes it; the SBOM lists it as copyleft for review.

## Verified (2026-12-22, this Spark)

- The Prometheus target `192.168.16.1:9466` is `up`. CPU, disk, worker, refusal, job and
  GPU-temperature series are present.
- Grafana 13.3.4 reports `database: ok`.
- Ports 9090 and 3000 are closed on the LAN address.
- Neither container can reach the internet: `wget` to 1.1.1.1 and to grafana.com times out.
- Tests: `tests/unit/test_monitoring.py` (scrape target, dashboard metrics exist and carry no
  person, hardened profile, address rule, listener serves `/metrics` only) and the E1 canary tests
  (no private data in any metric).

## Consequences

- **Not at boot.** Monitoring runs only while started (`monitoring.sh start`) and while the console
  runs with the scrape address set.
- **LAN path.** The bridge address is reachable from the host only. A LAN neighbour could reach it
  only by routing deliberately through the Spark, and it serves numbers only.
