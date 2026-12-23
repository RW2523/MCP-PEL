# Shared by MCP-PEL's orchestrated-mode profiles (E6, ADR-0028); sourced, never run. Each
# profile sets APP (the org.mcp-pel/app label and Deployment name), MANIFEST and PORT, runs its
# own pre-start checks, then calls k3s_profile "$@". The profile uses the gateway's narrow
# identity (mcp-pel-apps, namespace mcp-pel only), never the cluster's admin credential.
KUBECONFIG_FILE="${PEL_K3S_KUBECONFIG:-$HOME/.config/mcp-pel/k3s/apps.kubeconfig}"
K3S_EMPTY=$(mktemp)
trap 'rm -f "$K3S_EMPTY"' EXIT

kubectl() {
  # K3s's kubectl reads the server's root-only config file by default; it is not needed here.
  K3S_CONFIG_FILE="$K3S_EMPTY" /usr/local/bin/k3s kubectl --kubeconfig "$KUBECONFIG_FILE" \
    -n mcp-pel "$@"
}

k3s_profile() {
  [ -r "$KUBECONFIG_FILE" ] || { echo "orchestrated mode is not installed" >&2; exit 1; }
  case "${1:-}" in
    start)
      sed -e "s/@UID@/$(id -u)/" -e "s/@GID@/$(id -g)/" "$MANIFEST" \
        | kubectl apply -f - 2> >(grep -v "^Warning: would violate PodSecurity" >&2) >/dev/null
      # Fail fast if the admission policy refuses the pod; the adapter then polls health.
      for _ in $(seq 1 30); do
        [ -n "$(kubectl get pods -l "org.mcp-pel/app=$APP" -o name 2>/dev/null)" ] && break
        sleep 1
      done
      if [ -z "$(kubectl get pods -l "org.mcp-pel/app=$APP" -o name 2>/dev/null)" ]; then
        kubectl get events --field-selector reason=FailedCreate -o jsonpath='{.items[-1:].message}' >&2
        echo >&2
        echo "refused: no $APP pod was created" >&2
        exit 1
      fi
      echo "started $APP (k3s) on 127.0.0.1:${PORT}"
      ;;
    stop)
      kubectl delete deployment "$APP" --ignore-not-found --wait=true --timeout=90s >/dev/null 2>&1 || true
      kubectl wait --for=delete pod -l "org.mcp-pel/app=$APP" --timeout=90s >/dev/null 2>&1 || true
      echo "stopped $APP (k3s)"
      ;;
    status)
      kubectl get pods -l "org.mcp-pel/app=$APP" \
        -o jsonpath='{range .items[*]}{.metadata.name} {.status.phase}{"\n"}{end}'
      ;;
    *)
      echo "usage: $0 start|stop|status" >&2
      exit 2
      ;;
  esac
}
