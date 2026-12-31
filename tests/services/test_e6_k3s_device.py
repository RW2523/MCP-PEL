"""E6 on this DGX Spark (ADR-0028): the owner-installed K3s, proven live without sudo.

- The node is ready, the GB10 appears as 4 time-sliced GPU shares, and a pod gets the GPU.
- The gateway's identity can do only what it needs; the console's identity only reads.
- Every escape a pod might try is refused by the API server (admission policy mcp-pel-pods).
- A locked-down pod reaches nothing: internet, LAN, the tailnet, the Spark's own ports, the
  Kubernetes API, Docker's bridge, DNS.
- MCP-PEL's Ollama runs as a Deployment through the same adapter and lifecycle, answers on
  127.0.0.1:11435 only, and serves exactly the pinned models.

Opt-in (``-m spark``); skipped if K3s is not installed or not running. It starts and stops only
MCP-PEL's own pods.
"""

from __future__ import annotations

import copy
import json
import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML: installed with detect-secrets (dev)

from pel_core.adapters.ollama import OllamaAdapter, load_lock
from pel_core.orchestration import REPO, app_profile
from pel_core.orchestration.kube import K3S, Kubectl
from pel_core.settings import Settings

pytestmark = pytest.mark.spark
CONFIG = Path.home() / ".config" / "mcp-pel" / "k3s"
APPS, OBSERVER = CONFIG / "apps.kubeconfig", CONFIG / "observer.kubeconfig"
PROBE_IMAGE = "mcp-pel.local/ollama:pinned-d7716607"


@pytest.fixture(scope="module", autouse=True)
def k3s_running() -> None:
    if not (APPS.is_file() and Path(K3S).is_file()):
        pytest.skip("orchestrated mode not installed (sudo deploy/k3s/install.sh)")
    if not Kubectl(APPS).ready():
        pytest.skip("K3s not running (sudo systemctl start k3s)")


def kubectl(config: Path, *args: str, stdin: str | None = None, check: bool = True) -> str:
    env = {**os.environ, "K3S_CONFIG_FILE": "/dev/null"}
    argv = [K3S, "kubectl", "--kubeconfig", str(config), "-n", "mcp-pel", *args]
    ran = subprocess.run(argv, input=stdin, capture_output=True, text=True, env=env, timeout=240)  # noqa: S603 - fixed binary, test-built arguments
    if check and ran.returncode != 0:
        raise AssertionError(ran.stderr[-400:])
    return ran.stdout


def job(name: str, script: str, *, gpu: bool = False) -> dict[str, Any]:
    container: dict[str, Any] = {
        "name": "probe", "image": PROBE_IMAGE, "imagePullPolicy": "Never",
        "command": ["/bin/bash", "-c"], "args": [script],
        "resources": {"limits": {"memory": "128Mi", "cpu": "500m"},
                      "requests": {"memory": "64Mi", "cpu": "100m"}},
        "securityContext": {"allowPrivilegeEscalation": False, "readOnlyRootFilesystem": True,
                            "capabilities": {"drop": ["ALL"]}},
    }  # fmt: skip
    pod: dict[str, Any] = {
        "restartPolicy": "Never", "automountServiceAccountToken": False,
        "enableServiceLinks": False, "dnsPolicy": "None",
        "dnsConfig": {"nameservers": ["127.0.0.1"]},
        "securityContext": {"runAsNonRoot": True, "runAsUser": os.getuid(),
                            "runAsGroup": os.getgid(), "seccompProfile": {"type": "RuntimeDefault"}},
        "containers": [container],
    }  # fmt: skip
    if gpu:
        pod["runtimeClassName"] = "nvidia"
        container["env"] = [{"name": "NVIDIA_DRIVER_CAPABILITIES", "value": "compute,utility"}]
        container["resources"]["limits"]["nvidia.com/gpu"] = 1
        container["resources"]["requests"]["nvidia.com/gpu"] = 1
    return {"apiVersion": "batch/v1", "kind": "Job",
            "metadata": {"name": name, "namespace": "mcp-pel"},
            "spec": {"backoffLimit": 0, "ttlSecondsAfterFinished": 300,
                     "template": {"metadata": {"labels": {"app": name}}, "spec": pod}}}  # fmt: skip


def run_job(spec: dict[str, Any]) -> str:
    name = spec["metadata"]["name"]
    kubectl(APPS, "delete", "job", name, "--ignore-not-found", "--wait=true")
    kubectl(APPS, "apply", "-f", "-", stdin=json.dumps(spec))
    try:
        kubectl(APPS, "wait", "--for=condition=complete", "--timeout=180s", f"job/{name}")
        return kubectl(APPS, "logs", f"job/{name}")
    finally:
        kubectl(APPS, "delete", "job", name, "--wait=false", check=False)


def test_the_node_is_ready_and_the_gpu_is_shared_in_four() -> None:
    nodes = json.loads(kubectl(OBSERVER, "get", "nodes", "-o", "json"))["items"]
    assert len(nodes) == 1
    status = nodes[0]["status"]
    assert {c["type"]: c["status"] for c in status["conditions"]}["Ready"] == "True"
    assert status["allocatable"]["nvidia.com/gpu"] == "4"
    assert status["nodeInfo"]["kubeletVersion"] == "v1.36.8+k3s1"
    assert status["nodeInfo"]["architecture"] == "arm64"


def test_a_pod_gets_the_gb10() -> None:
    out = run_job(job("e6-gpu", "nvidia-smi -L", gpu=True))
    assert "NVIDIA GB10" in out


def test_each_identity_can_do_only_its_job() -> None:
    def can(config: Path, *what: str) -> bool:
        return kubectl(config, "auth", "can-i", *what, check=False).strip() == "yes"

    for what in (("get", "secrets"), ("create", "networkpolicies"), ("create", "pods"),
                 ("create", "pods/exec"), ("create", "pods/portforward"), ("create", "services"),
                 ("patch", "resourcequotas"), ("create", "persistentvolumes"),
                 ("list", "pods", "-n", "kube-system"), ("update", "validatingadmissionpolicies")):  # fmt: skip
        assert not can(APPS, *what), what
        assert not can(OBSERVER, *what), what
    assert can(APPS, "create", "deployments")
    assert can(APPS, "create", "jobs")
    assert not can(OBSERVER, "create", "deployments")
    assert not can(OBSERVER, "delete", "pods")
    assert can(OBSERVER, "list", "pods")
    assert can(OBSERVER, "list", "nodes")


def test_every_escape_is_refused_by_the_api_server() -> None:
    base = job("e6-bad", "true")
    cases: dict[str, Callable[[dict[str, Any], dict[str, Any]], object]] = {
        "hostnet": lambda p, c: p.update(hostNetwork=True),
        "hostpid": lambda p, c: p.update(hostPID=True),
        "token": lambda p, c: p.update(automountServiceAccountToken=True),
        "dns": lambda p, c: (p.pop("dnsPolicy"), p.pop("dnsConfig")),
        "root": lambda p, c: p["securityContext"].update(runAsUser=0, runAsNonRoot=False),
        "privileged": lambda p, c: c["securityContext"].update(
            privileged=True, allowPrivilegeEscalation=True),
        "netraw": lambda p, c: c["securityContext"]["capabilities"].update(add=["NET_RAW"]),
        "writable": lambda p, c: c["securityContext"].update(readOnlyRootFilesystem=False),
        "remote-image": lambda p, c: c.update(image="docker.io/library/busybox:latest",
                                              imagePullPolicy="IfNotPresent"),
        "pull": lambda p, c: c.update(imagePullPolicy="IfNotPresent"),
        "hostpath": lambda p, c: (p.update(volumes=[{"name": "h", "hostPath": {"path": "/"}}]),
                                  c.update(volumeMounts=[{"name": "h", "mountPath": "/h"}])),
        "writable-claim": lambda p, c: (
            p.update(volumes=[{"name": "m", "persistentVolumeClaim": {"claimName": "ollama-models"}}]),
            c.update(volumeMounts=[{"name": "m", "mountPath": "/m"}])),
        "hostport-any": lambda p, c: c.update(ports=[{"containerPort": 80, "hostPort": 18081}]),
        "runtime": lambda p, c: p.update(runtimeClassName="crun"),
        "unconfined": lambda p, c: p["securityContext"].update(seccompProfile={"type": "Unconfined"}),
    }  # fmt: skip
    names = []
    for name, change in cases.items():
        spec = copy.deepcopy(base)
        spec["metadata"]["name"] = f"e6-bad-{name}"
        pod = spec["spec"]["template"]["spec"]
        change(pod, pod["containers"][0])
        kubectl(APPS, "apply", "-f", "-", stdin=json.dumps(spec))
        names.append(spec["metadata"]["name"])
    try:
        time.sleep(8)
        events = json.loads(kubectl(APPS, "get", "events", "-o", "json"))["items"]
        pods = json.loads(kubectl(APPS, "get", "pods", "-o", "json"))["items"]
        made = {p["metadata"].get("labels", {}).get("job-name") for p in pods}
        for name in names:
            refusals = [e for e in events if e["involvedObject"]["name"] == name
                        and e["reason"] == "FailedCreate" and "mcp-pel-pods" in e["message"]]  # fmt: skip
            assert refusals, name
            assert name not in made, name
    finally:
        for name in names:
            kubectl(APPS, "delete", "job", name, "--wait=false", check=False)


def test_a_pod_reaches_nothing_outside() -> None:
    targets = ["1.1.1.1/443", "8.8.8.8/53", "10.0.0.1/80", "10.0.0.40/22", "10.0.0.40/6443",
               "10.0.0.40/10250", "10.42.0.1/6443", "10.42.0.1/22", "10.43.0.1/443",
               "100.95.145.64/443", "100.95.145.64/8443", "172.17.0.1/80"]  # fmt: skip
    script = (
        f"for t in {' '.join(targets)}; do "
        'if timeout 3 bash -c "exec 3<>/dev/tcp/${t%/*}/${t#*/}" 2>/dev/null; '
        'then echo "OPEN $t"; else echo "blocked $t"; fi; done; '
        'getent hosts example.com >/dev/null 2>&1 && echo "OPEN dns" || echo "blocked dns"'
    )
    lines = run_job(job("e6-escape", script)).split()
    results = dict(zip(lines[1::2], lines[0::2], strict=True))
    assert results == dict.fromkeys([*targets, "dns"], "blocked"), results


def test_ollama_runs_as_a_deployment_behind_the_same_adapter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PEL_ORCHESTRATOR", "k3s")
    assert Settings().orchestrator == "k3s"
    profile = app_profile("ollama")
    assert profile == REPO / "deploy" / "k3s" / "apps" / "ollama.sh"
    adapter = OllamaAdapter(profile=profile)
    adapter.stop()
    started = time.monotonic()
    adapter.start()
    try:
        assert adapter.health().healthy, adapter.health()
        print(f"\nollama (k3s) ready in {time.monotonic() - started:.1f} s")
        pods = json.loads(kubectl(OBSERVER, "get", "pods", "-l", "org.mcp-pel/app=ollama",
                                  "-o", "json"))["items"]  # fmt: skip
        assert len(pods) == 1
        assert pods[0]["spec"]["runtimeClassName"] == "nvidia"
        assert adapter.verified_models() == set(load_lock())  # exactly the pinned digests
        lan = subprocess.run(["/bin/bash", "-c", "timeout 3 bash -c 'exec 3<>/dev/tcp/10.0.0.40/11435'"],
                             capture_output=True, timeout=10)  # fmt: skip
        assert lan.returncode != 0, "Ollama must answer on 127.0.0.1 only"
    finally:
        adapter.stop()
    assert not adapter.health().healthy
    assert kubectl(OBSERVER, "get", "deployments", "-o", "name").strip() == ""


def test_route_localnet_stays_off_for_the_machine() -> None:
    assert Path("/proc/sys/net/ipv4/conf/all/route_localnet").read_text().strip() == "0"
    config = yaml.safe_load((REPO / "deploy" / "k3s" / "config.yaml").read_text())
    assert "iptables-localhost-nodeports=false" in config["kube-proxy-arg"]


def test_the_console_views_read_the_real_cluster() -> None:
    """Actions 81, 82, 85, 86, 89 against the live K3s, through the console's read-only identity,
    while MCP-PEL's Ollama runs as a Deployment (final stabilization)."""
    from datetime import UTC, datetime

    from pel_core.db.engine import make_engine
    from pel_core.orchestration.view import OrchestratorView

    settings = Settings.from_operator_file()
    adapter = OllamaAdapter(profile=REPO / "deploy" / "k3s" / "apps" / "ollama.sh")
    engine = make_engine(settings, "console", pool_size=1)
    adapter.start()
    try:
        view = OrchestratorView("k3s", engine, lambda: datetime.now(UTC), Kubectl(OBSERVER),
                                lambda: {})  # fmt: skip
        status = view.status()
        assert status["k3s"]["available"] is True
        assert status["k3s"]["ready"] is True
        assert status["k3s"]["version"] == "v1.36.8+k3s1"
        node = view.nodes()["nodes"][0]
        assert node["ready"] is True
        assert node["allocatable"]["nvidia.com/gpu"] == "4"
        pods = [p for p in view.containers()["k3s"] if p["app"] == "ollama"]
        assert len(pods) == 1
        assert pods[0]["phase"] == "Running"
        detail = view.container(pods[0]["name"])
        assert detail is not None
        assert detail["host_ports"] == ["127.0.0.1:11435"]
        assert detail["runtime_class"] == "nvidia"
        assert "OLLAMA" not in json.dumps(detail)  # no environment shown
        ollama = next(w for w in view.workloads()["workloads"] if w["app_id"] == "ollama")
        assert ollama["runs_in"] == "k3s"
        assert ollama["deployment"] == {"replicas": 1, "ready": 1}
    finally:
        adapter.stop()
        engine.dispose()


@pytest.mark.parametrize("app", ["vllm-qwen4", "comfyui"])
def test_vllm_and_comfyui_run_as_deployments_behind_their_adapters(app: str) -> None:
    from pel_core.adapters.comfyui import ComfyUIAdapter
    from pel_core.adapters.vllm import PROFILE as VLLM_DOCKER_PROFILE
    from pel_core.adapters.vllm import VllmAdapter

    profile = app_profile(app, "k3s")
    adapter: Any = (
        VllmAdapter(profile=profile, reviewed_profile=VLLM_DOCKER_PROFILE)
        if app == "vllm-qwen4" else ComfyUIAdapter(profile=profile, video=False)
    )  # fmt: skip
    assert adapter.check_compatibility().compatible
    adapter.stop()
    started = time.monotonic()
    adapter.start()
    try:
        assert adapter.health().healthy, adapter.health()
        print(f"\n{app} (k3s) ready in {time.monotonic() - started:.1f} s")
        pods = json.loads(kubectl(OBSERVER, "get", "pods", "-l", f"org.mcp-pel/app={app}",
                                  "-o", "json"))["items"]  # fmt: skip
        assert len(pods) == 1
        assert pods[0]["spec"]["runtimeClassName"] == "nvidia"
    finally:
        adapter.stop()
    assert not adapter.health().healthy


def test_k3s_ports_refuse_a_connection_from_another_interface() -> None:
    """From a Docker container (it arrives on a bridge, not on loopback), K3s's API, kubelet and
    supervisor ports are dropped by the host guard, and so is a loopback address."""
    script = ("for t in 172.17.0.1/6443 172.17.0.1/10250 172.17.0.1/6444 10.0.0.40/6443 "
              "10.0.0.40/10250; do timeout 3 bash -c \"exec 3<>/dev/tcp/${t%/*}/${t#*/}\" "
              "2>/dev/null && echo \"OPEN $t\" || echo \"blocked $t\"; done")  # fmt: skip
    argv = ["/usr/bin/docker", "run", "--rm", "--network", "bridge", "--entrypoint", "/bin/bash",
            PROBE_IMAGE, "-c", script]  # fmt: skip
    ran = subprocess.run(argv, capture_output=True, text=True, timeout=120, check=True)  # noqa: S603 - fixed argv
    lines = ran.stdout.split()
    assert "OPEN" not in lines, ran.stdout
    assert lines.count("blocked") == 5
