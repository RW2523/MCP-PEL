#!/usr/bin/env bash
# Reviewed profile for MCP-PEL's monitoring (final stabilization, ADR-0030; owner approved
# 2026-12-22): Prometheus v3.13.7 and Grafana 13.3.4, both pinned by digest (ARM64).
#
#   deploy/monitoring/monitoring.sh start | stop | status | address
#
# - Both run on MCP-PEL's no-egress Docker network (no NAT, dead resolver): no internet, no DNS.
#   Grafana's own outbound features (update checks, analytics, news, plugin installs, external
#   snapshots, gravatar) are switched off as well.
# - Published on 127.0.0.1 only: Prometheus 9090, Grafana 3000.
# - Prometheus scrapes one target: the operator console's /metrics on this host's address on that
#   network (port 9466; set PEL_MONITORING_SCRAPE_ADDRESS to what `address` prints). Measurements
#   and counts only.
# - Read-only root filesystems, all capabilities dropped, no-new-privileges, the owner's user,
#   memory, CPU and process caps; data in MCP-PEL's own folders; Grafana's admin password is an
#   owner-only secret generated on first start (never printed).
set -euo pipefail

HERE=$(cd "$(dirname "$0")" && pwd)
NETWORK=mcp-pel-noegress
PROM_NAME=mcp-pel-prometheus
GRAF_NAME=mcp-pel-grafana
PROM_IMAGE=prom/prometheus@sha256:61fa7448e788100a03f24106d87954075b08b267c22b841e7c55b0fdf1001096
GRAF_IMAGE=grafana/grafana@sha256:5fe99657a2489ab275aa52012dba7298be5e1992b33ace9c23e6c25d44a522fe
DATA="$HOME/.local/share/mcp-pel/monitoring"
SECRET="$HOME/.config/mcp-pel/secrets/grafana_admin_password"

ensure_network() {
  if ! docker network inspect "$NETWORK" >/dev/null 2>&1; then
    docker network create --driver bridge \
      --opt com.docker.network.bridge.enable_ip_masquerade=false \
      --label org.mcp-pel=network "$NETWORK" >/dev/null
  fi
}

address() {
  docker network inspect "$NETWORK" --format '{{range .IPAM.Config}}{{.Gateway}}{{end}}'
}

case "${1:-}" in
  start)
    ensure_network
    scrape=$(address)
    [ -n "$scrape" ] || { echo "no address on $NETWORK" >&2; exit 1; }
    install -d -m 0700 "$DATA" "$DATA/prometheus" "$DATA/grafana" "$DATA/config"
    sed "s/@SCRAPE@/$scrape/" "$HERE/prometheus.yml" > "$DATA/config/prometheus.yml"
    chmod 600 "$DATA/config/prometheus.yml"
    if [ ! -s "$SECRET" ]; then
      install -d -m 0700 "$(dirname "$SECRET")"
      (umask 077 && head -c 24 /dev/urandom | base64 | tr -d '/+=' > "$SECRET")
    fi
    docker run -d --rm --name "$PROM_NAME" \
      --network "$NETWORK" --dns 127.0.0.1 \
      -p 127.0.0.1:9090:9090 \
      --read-only --user "$(id -u):$(id -g)" \
      --cap-drop ALL --security-opt no-new-privileges:true \
      --pids-limit 256 --memory 2g --cpus 2 \
      -v "$DATA/config/prometheus.yml:/etc/prometheus/prometheus.yml:ro" \
      -v "$DATA/prometheus:/prometheus:rw" \
      "$PROM_IMAGE" \
      --config.file=/etc/prometheus/prometheus.yml \
      --storage.tsdb.path=/prometheus \
      --storage.tsdb.retention.time=15d \
      --storage.tsdb.retention.size=4GB \
      --web.listen-address=0.0.0.0:9090 >/dev/null
    docker run -d --rm --name "$GRAF_NAME" \
      --network "$NETWORK" --dns 127.0.0.1 \
      -p 127.0.0.1:3000:3000 \
      --read-only --user "$(id -u):$(id -g)" \
      --tmpfs /tmp:rw,size=256m \
      --cap-drop ALL --security-opt no-new-privileges:true \
      --pids-limit 256 --memory 1g --cpus 2 \
      -v "$DATA/grafana:/var/lib/grafana:rw" \
      -v "$HERE/grafana/provisioning:/etc/grafana/provisioning:ro" \
      -v "$HERE/grafana/dashboards:/etc/grafana/dashboards:ro" \
      -v "$SECRET:/run/secrets/grafana_admin_password:ro" \
      -e GF_SECURITY_ADMIN_USER=admin \
      -e GF_SECURITY_ADMIN_PASSWORD__FILE=/run/secrets/grafana_admin_password \
      -e GF_SERVER_HTTP_ADDR=0.0.0.0 -e GF_SERVER_ROOT_URL=http://127.0.0.1:3000/ \
      -e GF_ANALYTICS_REPORTING_ENABLED=false -e GF_ANALYTICS_CHECK_FOR_UPDATES=false \
      -e GF_ANALYTICS_CHECK_FOR_PLUGIN_UPDATES=false -e GF_NEWS_NEWS_FEED_ENABLED=false \
      -e GF_PLUGINS_PLUGIN_ADMIN_ENABLED=false -e GF_PLUGINS_PREINSTALL_DISABLED=true \
      -e GF_SNAPSHOTS_EXTERNAL_ENABLED=false -e GF_SECURITY_DISABLE_GRAVATAR=true \
      -e GF_AUTH_ANONYMOUS_ENABLED=false -e GF_USERS_ALLOW_SIGN_UP=false \
      -e GF_PATHS_DATA=/var/lib/grafana -e GF_LOG_MODE=console \
      "$GRAF_IMAGE" >/dev/null
    echo "started $PROM_NAME (127.0.0.1:9090) and $GRAF_NAME (127.0.0.1:3000); scrape $scrape:9466"
    ;;
  stop)
    docker stop "$GRAF_NAME" "$PROM_NAME" >/dev/null 2>&1 || true
    echo "stopped monitoring"
    ;;
  status)
    docker ps --filter "name=^mcp-pel-(prometheus|grafana)$" --format '{{.Names}} {{.Status}} {{.Ports}}'
    ;;
  address)
    ensure_network
    address
    ;;
  *)
    echo "usage: $0 start|stop|status|address" >&2
    exit 2
    ;;
esac
