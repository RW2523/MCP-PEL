#!/usr/bin/env bash
# Reviewed installer for MCP-PEL's orchestrated mode (E6, ADR-0028). The owner runs it:
#
#     sudo deploy/k3s/install.sh
#
# What it does, in order (nothing is downloaded; every file was staged and checked beforehand):
#   1. copies the staged K3s v1.36.8+k3s1 binary, its offline images and MCP-PEL's two images
#      to root-owned places, and checks each copy against deploy/k3s/files.sha256;
#   2. installs the K3s configuration, the registry block, the API audit policy, the host
#      firewall guard (guard.nft, its own nftables table) and two systemd units;
#   3. starts the guard, then K3s (neither is enabled at boot: start it on purpose);
#   4. applies the lockdown (namespace and quota, pod admission policy, network policy, two
#      narrow identities, NVIDIA's device plugin, the read-only model volume);
#   5. writes the two narrow credentials to the owner's ~/.config/mcp-pel/k3s/ (mode 600).
#
# What it does not do: it does not use K3s's `curl | sh` installer, enable anything at boot,
# change Docker, EchoMind, Tailscale or any other service, or give MCP-PEL the cluster's admin
# credential (that stays root-only in /etc/rancher/k3s/k3s.yaml). Side effect to know: K3s
# loads the br_netfilter kernel module (bridged traffic then passes the firewall), which Docker
# supports. Undo everything with: sudo deploy/k3s/uninstall.sh
set -euo pipefail

VERSION=v1.36.8+k3s1
HERE=$(cd "$(dirname "$0")" && pwd)

fail() { echo "install: $*" >&2; exit 1; }
step() { echo "==> $*"; }

[ "$(id -u)" -eq 0 ] || fail "run it with sudo"
OWNER=${SUDO_USER:-}
{ [ -n "$OWNER" ] && [ "$OWNER" != root ]; } || fail "run it with sudo from the owner's account"
OWNER_HOME=$(getent passwd "$OWNER" | cut -d: -f6)
OWNER_GID=$(id -g "$OWNER")
STAGE="$OWNER_HOME/.local/share/mcp-pel/k3s/$VERSION"
NODE=$(hostname | tr '[:upper:]' '[:lower:]')
KUBECTL=(/usr/local/bin/k3s kubectl --kubeconfig /etc/rancher/k3s/k3s.yaml)

# --- preflight -------------------------------------------------------------------------------
step "preflight"
[ "$(uname -m)" = aarch64 ] || fail "this installer is for the DGX Spark (aarch64)"
[ -x /usr/bin/nvidia-container-runtime ] || fail "the NVIDIA Container Toolkit is missing"
[ -x /usr/sbin/nft ] || fail "nft is missing"
[ -d "$OWNER_HOME/.local/share/mcp-pel/ollama/models/manifests" ] \
  || fail "MCP-PEL's Ollama model store is missing"
if [ -e /usr/local/bin/k3s ]; then
  /usr/local/bin/k3s --version | grep -q "k3s version $VERSION " \
    || fail "another K3s is installed in /usr/local/bin/k3s; not touching it"
fi
if ! systemctl is-active --quiet k3s; then
  for port in 6443 6444 10250; do
    ! ss -ltnH "sport = :$port" | grep -q . || fail "port $port is already in use"
  done
fi

# --- 1. copy, then check the copies ------------------------------------------------------------
# Each staged file is copied once into a root-only folder on the same filesystem as its target,
# checked there (so a file swapped after the check cannot be installed), then moved into place.
# A file already installed with the expected digest is left alone, so a re-run copies only what
# changed (the model images are tens of GB).
step "copying and checking the staged files"
install -d -m 0755 /etc/rancher/k3s /etc/mcp-pel/k3s /var/lib/rancher/k3s/agent/images
INCOMING=/var/lib/rancher/k3s/.mcp-pel-incoming
rm -rf "$INCOMING"
install -d -m 0700 -o root -g root "$INCOMING"
trap 'rm -rf "$INCOMING"' EXIT
target() {
  case "$1" in
    k3s-arm64) echo /usr/local/bin/k3s ;;
    k3s-airgap-images-arm64.tar.zst) echo /var/lib/rancher/k3s/agent/images/$1 ;;
    images/*.tar) echo "/var/lib/rancher/k3s/agent/images/mcp-pel-${1#images/}" ;;
    *) fail "unexpected file in files.sha256: $1" ;;
  esac
}
while read -r digest name; do
  dest=$(target "$name")
  if [ -f "$dest" ] && [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$digest" ]; then
    echo "    $name: already installed"
    continue
  fi
  [ -f "$STAGE/$name" ] || fail "staged file missing: $name"
  copy="$INCOMING/$(basename "$name")"
  cp --no-preserve=all "$STAGE/$name" "$copy"
  [ "$(sha256sum "$copy" | cut -d' ' -f1)" = "$digest" ] || fail "staged file does not match: $name"
  if [ "$name" = k3s-arm64 ]; then
    install -m 0755 -o root -g root "$copy" "$dest"
  else
    chmod 0600 "$copy" && mv -f "$copy" "$dest"
  fi
  echo "    $name: installed"
done < "$HERE/files.sha256"

# --- 2. install files -------------------------------------------------------------------------
step "installing K3s $VERSION and its configuration"
install -m 0600 -o root -g root "$HERE/config.yaml" /etc/rancher/k3s/config.yaml
install -m 0600 -o root -g root "$HERE/registries.yaml" /etc/rancher/k3s/registries.yaml
install -m 0600 -o root -g root "$HERE/audit-policy.yaml" /etc/rancher/k3s/audit-policy.yaml
install -m 0644 -o root -g root "$HERE/guard.nft" /etc/mcp-pel/k3s/guard.nft
install -m 0644 -o root -g root "$HERE/mcp-pel-k3s-guard.service" /etc/systemd/system/
install -m 0644 -o root -g root "$HERE/k3s.service" /etc/systemd/system/
systemctl daemon-reload

# --- 3. start ---------------------------------------------------------------------------------
step "starting the firewall guard, then K3s"
# A re-run applies changed files: the guard is reloaded in one step (guard.nft replaces its own
# table atomically) and K3s restarts; its pods keep running across a restart (KillMode=process).
systemctl reload-or-restart mcp-pel-k3s-guard
nft list table inet mcp_pel_k3s >/dev/null || fail "the firewall guard did not load"
if systemctl is-active --quiet k3s; then systemctl restart k3s; else systemctl start k3s; fi
for _ in $(seq 1 90); do
  "${KUBECTL[@]}" get node "$NODE" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' \
    2>/dev/null | grep -q True && break
  sleep 2
done
"${KUBECTL[@]}" get node "$NODE" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' \
  | grep -q True || fail "the node did not become ready (journalctl -u k3s)"

# --- 4. lockdown ------------------------------------------------------------------------------
step "applying the lockdown"
for manifest in "$HERE"/manifests/*.yaml; do
  sed -e "s#@HOME@#$OWNER_HOME#g" -e "s#@NODE@#$NODE#g" "$manifest" | "${KUBECTL[@]}" apply -f -
done
for _ in $(seq 1 30); do
  "${KUBECTL[@]}" get runtimeclass nvidia >/dev/null 2>&1 && break
  sleep 2
done
"${KUBECTL[@]}" get runtimeclass nvidia >/dev/null || fail "K3s did not register the nvidia runtime"
for _ in $(seq 1 60); do
  gpus=$("${KUBECTL[@]}" get node "$NODE" -o jsonpath='{.status.allocatable.nvidia\.com/gpu}')
  [ "${gpus:-0}" = 4 ] && break
  sleep 2
done
[ "${gpus:-0}" = 4 ] || fail "the GPU did not appear (kubectl -n kube-system logs ds/nvidia-device-plugin-daemonset)"

# --- 5. the two narrow credentials --------------------------------------------------------------
step "writing MCP-PEL's two narrow credentials"
DIR="$OWNER_HOME/.config/mcp-pel/k3s"
install -d -m 0700 -o "$OWNER" -g "$OWNER_GID" "$DIR"
CA=$(base64 -w0 /var/lib/rancher/k3s/server/tls/server-ca.crt)
for who in apps observer; do
  token=""
  for _ in $(seq 1 30); do
    token=$("${KUBECTL[@]}" -n mcp-pel get secret "mcp-pel-$who-token" \
      -o jsonpath='{.data.token}' 2>/dev/null | base64 -d || true)
    [ -n "$token" ] && break
    sleep 1
  done
  [ -n "$token" ] || fail "no token for mcp-pel-$who"
  umask 077
  cat > "$DIR/$who.kubeconfig" <<EOF
apiVersion: v1
kind: Config
clusters:
  - name: mcp-pel
    cluster:
      server: https://127.0.0.1:6443
      certificate-authority-data: $CA
users:
  - name: mcp-pel-$who
    user:
      token: $token
contexts:
  - name: mcp-pel-$who
    context:
      cluster: mcp-pel
      user: mcp-pel-$who
      namespace: mcp-pel
current-context: mcp-pel-$who
EOF
  chown "$OWNER:$OWNER_GID" "$DIR/$who.kubeconfig"
  chmod 0600 "$DIR/$who.kubeconfig"
done

step "done"
"${KUBECTL[@]}" get node -o wide
echo "GPU shares on $NODE: $gpus (time-sliced; MCP-PEL's resource ledger still decides what fits)"
echo "K3s is not enabled at boot. Start it again with: sudo systemctl start k3s"
echo "Check it without sudo: make k3s-verify"
