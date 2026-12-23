#!/usr/bin/env bash
# Removes MCP-PEL's K3s completely (E6, ADR-0028). The owner runs it:
#
#     sudo deploy/k3s/uninstall.sh
#
# Adapted from the k3s-killall.sh and k3s-uninstall.sh that K3s's installer writes (k3s-io/k3s
# install.sh at v1.36.8+k3s1), with one change: K3s's version also resets Tailscale's advertised
# routes (`tailscale set --advertise-routes=`); MCP-PEL never advertises routes, so that line is
# left out and Tailscale is not touched. Docker and its containers are not touched either. The
# staged downloads in ~/.local/share/mcp-pel/k3s stay, so a reinstall needs no download.
set -uo pipefail

[ "$(id -u)" -eq 0 ] || { echo "uninstall: run it with sudo" >&2; exit 1; }
OWNER=${SUDO_USER:-}
DATA=/var/lib/rancher/k3s
set -x

systemctl stop k3s 2>/dev/null

# Containers K3s started (its own containerd shims only, found under its data directory).
for pid in $(ps -e -o pid= -o args= | awk -v d="$DATA/data/" 'index($2, d) == 1 && $2 ~ /containerd-shim/ {print $1}'); do
  pkill -9 -P "$pid" 2>/dev/null
  kill -9 "$pid" 2>/dev/null
done

unmount_and_remove() {
  { set +x; } 2>/dev/null
  while read -r _ path _; do
    case "$path" in "$1"*) echo "$path" ;; esac
  done < /proc/self/mounts | sort -r | xargs -r -n 1 sh -c 'umount -f "$0" && rm -rf "$0"'
  set -x
}
unmount_and_remove /run/k3s
unmount_and_remove /var/lib/kubelet/pods
unmount_and_remove /var/lib/kubelet/plugins
unmount_and_remove /run/netns/cni-
ip netns show 2>/dev/null | grep cni- | awk '{print $1}' | xargs -r -n 1 ip netns delete

ip link show 2>/dev/null | grep 'master cni0' | while read -r _ iface _; do
  iface=${iface%%@*}
  [ -z "$iface" ] || ip link delete "$iface"
done
for iface in cni0 flannel.1 flannel-v6.1 kube-ipvs0 flannel-wg flannel-wg-v6; do
  ip link delete "$iface" 2>/dev/null
done

iptables-save | grep -v KUBE- | grep -v CNI- | grep -iv flannel | iptables-restore
ip6tables-save | grep -v KUBE- | grep -v CNI- | grep -iv flannel | ip6tables-restore

systemctl stop mcp-pel-k3s-guard 2>/dev/null
nft delete table inet mcp_pel_k3s 2>/dev/null
systemctl disable k3s mcp-pel-k3s-guard 2>/dev/null
rm -f /etc/systemd/system/k3s.service /etc/systemd/system/mcp-pel-k3s-guard.service
systemctl reset-failed k3s mcp-pel-k3s-guard 2>/dev/null
systemctl daemon-reload

rm -rf /etc/rancher/k3s /etc/mcp-pel/k3s /run/k3s /run/flannel "$DATA" /var/lib/kubelet \
  /var/lib/cni /usr/local/bin/k3s
rmdir /etc/rancher /etc/mcp-pel /var/lib/rancher 2>/dev/null
if [ -n "$OWNER" ] && [ "$OWNER" != root ]; then
  rm -rf "$(getent passwd "$OWNER" | cut -d: -f6)/.config/mcp-pel/k3s"
fi
{ set +x; } 2>/dev/null
echo "MCP-PEL's K3s is removed."
