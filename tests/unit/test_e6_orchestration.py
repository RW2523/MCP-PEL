"""E6 (ADR-0028): orchestrated mode, without a cluster.

- Which profile each application uses in each mode; the adapter's port and interface stay.
- The operator's worker controls: the pool file stays the ceiling, a running job is never cut
  short, a restart ends a drain.
- The K3s reader runs fixed commands only, reads only a few kinds, and treats any failure as
  unavailable.
- The operator views list MCP-PEL's own containers only and never show environment, arguments,
  mounts or logs.
- The reviewed deploy files keep their lockdown (static checks; the device test proves it live).
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML: installed with detect-secrets (dev)

from pel_core.orchestration import PROFILES, REPO, app_profile, placement
from pel_core.orchestration.kube import K3S, Kubectl
from pel_core.orchestration.view import OrchestratorView
from pel_core.orchestration.workers import WorkerControl
from pel_core.system.commands import CommandRunner

K3S_DIR = REPO / "deploy" / "k3s"


def now() -> datetime:
    return datetime(2026, 12, 22, 20, 0, tzinfo=UTC)


# --- profiles -------------------------------------------------------------------------------------


def test_only_reviewed_k3s_profiles_move_and_the_rest_stay_on_docker() -> None:
    assert app_profile("ollama", "standalone").name == "ollama.sh"
    assert app_profile("ollama", "standalone").parent.name == "model-profiles"
    assert app_profile("ollama", "k3s") == K3S_DIR / "apps" / "ollama.sh"
    assert placement("ollama", "k3s") == "k3s"
    assert placement("ollama", "standalone") == "docker"
    for app in ("vllm-qwen4", "comfyui"):
        assert placement(app, "k3s") == "k3s"
        assert app_profile(app, "k3s") == K3S_DIR / "apps" / f"{app}.sh"
    assert placement("vllm-qwen36", "k3s") == "docker"  # its own image is not imported
    assert app_profile("vllm-qwen36", "k3s") == app_profile("vllm-qwen36", "standalone")
    for modes in PROFILES.values():
        assert all(path.is_file() for path in modes.values())
    with pytest.raises(KeyError):
        app_profile("not-an-app", "k3s")


def test_the_k3s_profile_has_the_same_interface_and_port_as_the_docker_one() -> None:
    docker = (REPO / "deploy" / "model-profiles" / "ollama.sh").read_text()
    k3s = (K3S_DIR / "apps" / "ollama.sh").read_text() + (
        K3S_DIR / "apps" / "common.sh"
    ).read_text()
    for verb in ("start)", "stop)", "status)"):
        assert verb in docker
        assert verb in k3s
    assert "PORT=11435" in docker
    assert "PORT=11435" in k3s
    common = (K3S_DIR / "apps" / "common.sh").read_text()
    assert "apps.kubeconfig" in common  # the gateway's narrow identity
    assert "k3s.yaml" not in common + k3s  # never the admin credential


# --- worker controls ------------------------------------------------------------------------------


def control() -> WorkerControl:
    c = WorkerControl(None, now, "gw-test")
    for index in (1, 2):
        c.add(f"cpu-{index}", "cpu", index)
    c.add("llm-1", "llm", 1)
    return c


def test_scaling_stays_within_the_pool_file_and_drains_the_highest_workers() -> None:
    c = control()
    assert c.scale("cpu", 3) == "above_pool_file"
    assert c.scale("gpu", 1) == "unknown_pool"
    assert c.scale("cpu", 1) == "scaled"
    assert c.may_claim("cpu-1")
    assert not c.may_claim("cpu-2")
    assert c.scale("cpu", 0) == "scaled"
    assert not c.may_claim("cpu-1")
    assert c.scale("cpu", 2) == "scaled"
    assert c.may_claim("cpu-1")
    assert c.may_claim("cpu-2")
    assert c.may_claim("llm-1")  # another pool is untouched


def test_a_drain_waits_for_the_current_job_and_a_restart_ends_it() -> None:
    c = control()
    c.busy("llm-1")
    assert c.drain("llm-1") == "draining"
    assert c.snapshot()[2]["state"] == "busy"  # the running job is not cut short
    c.idle("llm-1", "succeeded")
    assert [s["state"] for s in c.snapshot() if s["name"] == "llm-1"] == ["draining"]
    assert not c.may_claim("llm-1")
    assert not c.take_restart("llm-1")
    assert c.request_restart("llm-1") == "restart_requested"
    assert c.take_restart("llm-1")
    assert c.may_claim("llm-1")
    assert not c.take_restart("llm-1")  # once per request
    row = next(s for s in c.snapshot() if s["name"] == "llm-1")
    assert (row["jobs_done"], row["jobs_failed"], row["restarts"]) == (1, 0, 1)
    assert c.drain("nobody") == "unknown_worker"
    assert c.request_restart("x") == "unknown_worker"


def test_a_restart_ends_a_drain_but_never_lifts_a_worker_above_its_pool_scale() -> None:
    c = control()
    assert c.scale("cpu", 1) == "scaled"
    assert c.request_restart("cpu-2") == "restart_requested"
    assert c.take_restart("cpu-2")
    assert not c.may_claim("cpu-2")  # still above the pool's count of 1
    assert c.scale("cpu", 2) == "scaled"
    assert c.may_claim("cpu-2")


def test_counts_follow_outcomes_and_nothing_names_a_person_or_job() -> None:
    c = control()
    for outcome in ("succeeded", "failed", "timed_out", "canceled", None):
        c.busy("cpu-1")
        c.idle("cpu-1", outcome)
    row = next(s for s in c.snapshot() if s["name"] == "cpu-1")
    assert (row["jobs_done"], row["jobs_failed"]) == (1, 2)
    assert set(row) == {"name", "pool", "state", "jobs_done", "jobs_failed", "restarts",
                        "busy_seconds", "started_at"}  # fmt: skip
    with pytest.raises(ValueError, match="bad worker name"):
        c.add("Bad Name", "cpu", 3)


class FakeWorkers:
    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []

    def scale(self, pool: str, count: int) -> str:
        self.calls.append(("scale", pool, str(count)))
        return "scaled" if count >= 0 else "above_pool_file"

    def drain(self, name: str) -> str:
        self.calls.append(("drain", name))
        return "draining"

    def request_restart(self, name: str) -> str:
        self.calls.append(("restart", name))
        return "unknown_worker"


def test_the_gateway_carries_out_worker_requests_through_its_own_control() -> None:
    workers = FakeWorkers()
    runner = CommandRunner(None, now, None, None, None, None, workers=workers)  # type: ignore[arg-type]
    assert runner._carry_out("scale_workers", "cpu", 1) == ("done", "scaled", None)
    assert runner._carry_out("scale_workers", "cpu", None)[:2] == ("refused", "above_pool_file")
    assert runner._carry_out("drain_worker", "cpu-2") == ("done", "draining", None)
    assert runner._carry_out("restart_worker", "x-1") == ("refused", "unknown_worker", None)
    no_workers = CommandRunner(None, now, None, None, None, None)  # type: ignore[arg-type]
    assert no_workers._carry_out("drain_worker", "cpu-1")[:2] == ("refused", "no_workers")


# --- the K3s reader -------------------------------------------------------------------------------


class Recorder:
    def __init__(self, answers: dict[str, str | None]) -> None:
        self.answers = answers
        self.argv: list[list[str]] = []

    def __call__(self, argv: Sequence[str]) -> str | None:
        self.argv.append(list(argv))
        for key, answer in self.answers.items():
            if key in argv:
                return answer
        return None


def kube(
    tmp_path: Path, answers: dict[str, str | None], monkeypatch: pytest.MonkeyPatch
) -> tuple[Kubectl, Recorder]:
    config = tmp_path / "observer.kubeconfig"
    config.write_text("apiVersion: v1\n")
    monkeypatch.setattr(Kubectl, "available", lambda self: True)
    recorder = Recorder(answers)
    return Kubectl(config, recorder), recorder


def test_the_reader_runs_fixed_reads_in_mcp_pel_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, rec = kube(tmp_path, {"pods": json.dumps({"items": [{"metadata": {"name": "a"}}, 7]}),
                             "nodes": json.dumps({"items": []}), "/version":
                             json.dumps({"gitVersion": "v1.36.8+k3s1"}), "/readyz": "ok"},
                  monkeypatch)  # fmt: skip
    assert k.get("pods") == [{"metadata": {"name": "a"}}]
    assert k.get("nodes") == []
    assert k.version() == "v1.36.8+k3s1"
    assert k.ready()
    pods, nodes = rec.argv[0], rec.argv[1]
    assert pods[:4] == [K3S, "kubectl", "--kubeconfig", str(tmp_path / "observer.kubeconfig")]
    assert pods[-6:] == ["-n", "mcp-pel", "get", "pods", "-o", "json"]
    assert "-n" not in nodes
    assert nodes[-4:] == ["get", "nodes", "-o", "json"]
    for kind in ("secrets", "configmaps", "pods/log", "networkpolicies", "pods -A"):
        with pytest.raises(ValueError, match="not readable here"):
            k.get(kind)
    verbs = {a for argv in rec.argv for a in argv} & {"delete", "apply", "exec", "logs", "edit"}
    assert not verbs


def test_any_failure_reads_as_unavailable(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    k, _ = kube(tmp_path, {"pods": "not json", "/version": None, "/readyz": "not ok"}, monkeypatch)
    assert k.get("pods") is None
    assert k.get("jobs") is None
    assert k.version() is None
    assert not k.ready()
    monkeypatch.undo()
    missing = Kubectl(tmp_path / "absent.kubeconfig", Recorder({}))
    assert not missing.available()
    assert missing.get("pods") is None
    assert not missing.ready()


# --- the operator views ---------------------------------------------------------------------------

PS = "\n".join(json.dumps(row) for row in (
    {"Names": "mcp-pel-postgres", "State": "running", "Status": "Up 3 hours (healthy)"},
    {"Names": "echomind-api", "State": "running", "Status": "Up"},
    {"Names": "mcp-pel-ollama;rm", "State": "running", "Status": "Up"},
))  # fmt: skip
INSPECT = json.dumps([{
    "State": {"Status": "running", "Health": {"Status": "healthy"}, "StartedAt": "2026-12-22"},
    "RestartCount": 0,
    "Config": {"Image": "postgres:18.7-trixie", "Env": ["POSTGRES_PASSWORD=s3cret"],
                                  "Cmd": ["postgres", "-c", "x"]},
    "HostConfig": {"ReadonlyRootfs": True, "Memory": 1024, "PidsLimit": 256, "CapDrop": ["ALL"],
                   "NetworkMode": "mcp-pel-noegress", "Binds": ["/home/x:/data"]},
    "Mounts": [{"Source": "/home/x"}],
    "NetworkSettings": {"Ports": {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "54329"}]}},
}])  # fmt: skip


def view(runner: Recorder, mode: str = "standalone") -> OrchestratorView:
    return OrchestratorView(mode, None, now, None, lambda: {}, runner)  # type: ignore[arg-type]


def test_only_mcp_pels_own_containers_are_listed() -> None:
    v = view(Recorder({"ps": PS}))
    assert [c["name"] for c in v.containers()["docker"]] == ["mcp-pel-postgres"]
    assert v.container("echomind-api") is None
    assert v.container("mcp-pel-x; docker rm -f echomind") is None


def test_container_detail_never_shows_environment_arguments_or_mounts() -> None:
    rec = Recorder({"inspect": INSPECT})
    detail = view(rec).container("mcp-pel-postgres")
    assert detail is not None
    assert detail["state"] == "running"
    assert detail["health"] == "healthy"
    assert detail["ports"] == {"5432/tcp": ["127.0.0.1:54329"]}
    text = json.dumps(detail)
    for secret in ("s3cret", "POSTGRES_PASSWORD", "/home/x", "-c"):
        assert secret not in text
    assert rec.argv[-1][-4:] == ["inspect", "--type", "container", "mcp-pel-postgres"]


def test_k3s_views_say_unavailable_instead_of_guessing() -> None:
    v = view(Recorder({"version": "29.2.1\n"}), mode="k3s")
    status = v.status()
    assert status["mode"] == "k3s"
    assert status["docker"] == {"available": True, "version": "29.2.1"}
    assert status["k3s"]["available"] is False
    assert "install" in status["k3s"]["note"]
    assert status["apps"] == {
        "ollama": "k3s",
        "vllm-qwen4": "k3s",
        "comfyui": "k3s",
        "vllm-qwen36": "docker",
        "trtllm-qwen3-8b": "docker",  # F2: Docker in both modes (ADR-0034)
    }
    assert v.nodes()["available"] is False
    assert v.containers()["k3s"]["available"] is False


# --- the reviewed deploy files --------------------------------------------------------------------


def manifests() -> list[dict[str, Any]]:
    docs = []
    for path in sorted((K3S_DIR / "manifests").glob("*.yaml")):
        docs += [d for d in yaml.safe_load_all(path.read_text()) if d]
    return docs


def test_the_cluster_runs_nothing_optional_and_pulls_nothing() -> None:
    config = yaml.safe_load((K3S_DIR / "config.yaml").read_text())
    assert set(config["disable"]) == {"traefik", "servicelb", "metrics-server", "coredns",
                                      "local-storage"}  # fmt: skip
    assert config["flannel-backend"] == "host-gw"  # no VXLAN socket on the network
    assert config["disable-default-registry-endpoint"] is True
    assert config["write-kubeconfig-mode"] == "0600"
    assert config["secrets-encryption"] is True
    assert "iptables-localhost-nodeports=false" in config["kube-proxy-arg"]
    registries = yaml.safe_load((K3S_DIR / "registries.yaml").read_text())
    assert registries == {"mirrors": {"*": {"endpoint": ["https://127.0.0.1:9"]}}}


def test_the_host_guard_drops_k3s_ports_and_pod_traffic() -> None:
    guard = (K3S_DIR / "guard.nft").read_text()
    for rule in ('iifname "cni0" drop', "tcp dport { 6443, 6444, 10010, 10248-10259 } drop",
                 'iifname "cni0" oifname != "cni0" drop', 'oifname "cni0" iifname != "cni0" drop',
                 'ip daddr 127.0.0.0/8 drop'):  # fmt: skip
        assert rule in guard
    assert "accept" not in guard.split("policy accept;")[-1].split("}")[-1]
    unit = (K3S_DIR / "k3s.service").read_text()
    assert "Requires=mcp-pel-k3s-guard.service" in unit


def test_the_gateway_identity_cannot_loosen_the_lockdown() -> None:
    roles = {d["metadata"]["name"]: d for d in manifests() if d["kind"] in ("Role", "ClusterRole")}
    granted = {(g, r, v) for rule in roles["mcp-pel-apps"]["rules"] for g in rule["apiGroups"]
               for r in rule["resources"] for v in rule["verbs"]}  # fmt: skip
    for forbidden in (
        "secrets",
        "networkpolicies",
        "resourcequotas",
        "persistentvolumes",
        "pods/exec",
        "pods/portforward",
        "pods/attach",
        "services",
        "roles",
        "rolebindings",
        "validatingadmissionpolicies",
        "pods/ephemeralcontainers",
    ):
        assert not {v for _, r, v in granted if r == forbidden} - {"get", "list", "watch"}, (
            forbidden
        )
    assert ("", "pods", "create") not in granted
    observer = {v for rule in roles["mcp-pel-observer"]["rules"] for v in rule["verbs"]}
    assert observer == {"get", "list", "watch"}
    assert {v for rule in roles["mcp-pel-nodes-read"]["rules"] for v in rule["verbs"]} <= {
        "get", "list", "watch"}  # fmt: skip


def test_the_admission_policy_covers_every_escape_the_device_test_tries() -> None:
    policy = next(d for d in manifests() if d["kind"] == "ValidatingAdmissionPolicy")
    expressions = " ".join(v["expression"] for v in policy["spec"]["validations"])
    for needle in ("hostNetwork", "hostPID", "hostIPC", "automountServiceAccountToken",
                   "dnsPolicy", "ephemeralContainers", "runtimeClassName", "seccompProfile",
                   "runAsNonRoot", "privileged", "allowPrivilegeEscalation",
                   "readOnlyRootFilesystem", "'ALL'", "capabilities.?add", "mcp-pel.local/",
                   "'Never'", "hostIP", "persistentVolumeClaim.?readOnly"):  # fmt: skip
        assert needle in expressions, needle
    assert policy["spec"]["failurePolicy"] == "Fail"
    binding = next(d for d in manifests() if d["kind"] == "ValidatingAdmissionPolicyBinding")
    assert binding["spec"]["validationActions"] == ["Deny"]


def test_the_ollama_deployment_matches_the_docker_profile_lockdown() -> None:
    deployment = yaml.safe_load(
        (K3S_DIR / "apps" / "ollama.yaml")
        .read_text()
        .replace("@UID@", "1000")
        .replace("@GID@", "1000")
    )
    pod = deployment["spec"]["template"]["spec"]
    container = pod["containers"][0]
    assert pod["automountServiceAccountToken"] is False
    assert pod["dnsPolicy"] == "None"
    assert container["image"].startswith("mcp-pel.local/")
    assert container["imagePullPolicy"] == "Never"
    assert container["ports"] == [
        {"containerPort": 11434, "hostPort": 11435, "hostIP": "127.0.0.1"}
    ]
    assert container["securityContext"]["readOnlyRootFilesystem"] is True
    assert container["resources"]["limits"]["memory"] == "80Gi"
    assert all(v.get("persistentVolumeClaim", {}).get("readOnly", True) for v in pod["volumes"])


def test_the_installer_downloads_nothing_and_checks_every_file() -> None:
    install = (K3S_DIR / "install.sh").read_text()
    code = "\n".join(line for line in install.splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\b(curl|wget)\b|\| *sh\b|systemctl enable", code)
    # each copy is checked in a root-only folder before it is moved into place
    assert '[ "$(sha256sum "$copy" | cut -d\' \' -f1)" = "$digest" ]' in code
    assert 'install -d -m 0700 -o root -g root "$INCOMING"' in code
    listed = [line.split()[1] for line in (K3S_DIR / "files.sha256").read_text().splitlines()]
    assert listed[:2] == ["k3s-arm64", "k3s-airgap-images-arm64.tar.zst"]
    images = {name.removeprefix("images/").removesuffix(".tar") for name in listed[2:]}
    assert images == {"ollama", "k8s-device-plugin", "vllm-openai", "comfyui"}
    manifests_text = " ".join(p.read_text() for p in (K3S_DIR / "apps").glob("*.yaml"))
    for image in re.findall(r"image: (mcp-pel\.local/\S+)", manifests_text):
        assert image in (K3S_DIR / "k3s.lock.json").read_text(), image  # every image is locked
    uninstall = (K3S_DIR / "uninstall.sh").read_text()
    assert "advertise-routes" not in "\n".join(
        line for line in uninstall.splitlines() if not line.lstrip().startswith("#"))  # fmt: skip


# --- the K3s views, with Kubernetes's own JSON shapes ------------------------------------------

NODE = {"metadata": {"name": "node-a"}, "status": {
    "conditions": [{"type": "Ready", "status": "True"},
                   {"type": "MemoryPressure", "status": "True"},
                   {"type": "DiskPressure", "status": "False"}],
    "nodeInfo": {"kubeletVersion": "v1.36.8+k3s1", "containerRuntimeVersion": "containerd://2.3.8",
                 "machineID": "secret-machine-id"},
    "allocatable": {"cpu": "20", "memory": "125Gi", "pods": "32", "nvidia.com/gpu": "4"},
    "addresses": [{"type": "InternalIP", "address": "10.9.9.9"}]}}  # fmt: skip
POD = {"metadata": {"name": "ollama-abc", "labels": {"org.mcp-pel/app": "ollama"}},
       "spec": {"runtimeClassName": "nvidia", "containers": [{
           "name": "ollama", "env": [{"name": "TOKEN", "value": "s3cret"}],
           "resources": {"limits": {"memory": "80Gi"}},
           "ports": [{"containerPort": 11434, "hostPort": 11435, "hostIP": "127.0.0.1"}]}]},
       "status": {"phase": "Running", "startTime": "2026-12-22T20:00:00Z", "containerStatuses": [
           {"ready": True, "restartCount": 2, "image": "mcp-pel.local/ollama:pinned-d7716607",
            "imageID": "sha256:7567"}]}}  # fmt: skip


def test_k3s_nodes_and_pods_show_state_but_never_addresses_ids_or_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    k, _ = kube(tmp_path, {"nodes": json.dumps({"items": [NODE]}),
                           "pods": json.dumps({"items": [POD]})}, monkeypatch)  # fmt: skip
    v = OrchestratorView("k3s", None, now, k, lambda: {}, Recorder({}))  # type: ignore[arg-type]
    node = v.nodes()["nodes"][0]
    assert node["ready"] is True
    assert node["pressure"] == ["MemoryPressure"]
    assert node["allocatable"]["nvidia.com/gpu"] == "4"
    pods = v.containers()["k3s"]
    assert pods == [{"name": "ollama-abc", "runtime": "k3s", "phase": "Running", "app": "ollama",
                     "ready": True, "restarts": 2}]  # fmt: skip
    detail = v.container("ollama-abc")
    assert detail is not None
    assert detail["host_ports"] == ["127.0.0.1:11435"]
    assert detail["images"] == [{"image": "mcp-pel.local/ollama:pinned-d7716607",
                                 "image_id": "sha256:7567"}]  # fmt: skip
    text = json.dumps([v.nodes(), pods, detail])
    for hidden in ("10.9.9.9", "secret-machine-id", "s3cret", "TOKEN"):
        assert hidden not in text
    assert v.container("not-a-pod") is None


def test_an_owner_only_k3s_credential_is_required_before_anything_is_opened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from pel_core.gateway.app import StartupError, build_real_gateway
    from pel_core.settings import PelMode, Settings

    config = tmp_path / "apps.kubeconfig"
    settings = Settings(mode=PelMode.REAL, orchestrator="k3s", k3s_apps_kubeconfig=config)
    opened: list[str] = []
    monkeypatch.setattr("pel_core.gateway.app.make_engine", lambda *a, **k: opened.append("db"))
    with pytest.raises(StartupError, match="missing or not owner-only"):
        build_real_gateway(settings)
    config.write_text("apiVersion: v1\n")
    config.chmod(0o644)
    with pytest.raises(StartupError, match="missing or not owner-only"):
        build_real_gateway(settings)
    config.chmod(0o600)
    monkeypatch.setattr(Kubectl, "ready", lambda self: False)
    with pytest.raises(StartupError, match="K3s is not running"):
        build_real_gateway(settings)
    assert opened == []  # refused before any database connection


def test_every_model_server_has_hard_memory_and_cpu_caps_in_both_modes() -> None:
    for profile in ("ollama.sh", "qwen4-35b-a3b-fp8.sh", "qwen36-35b-a3b-fp8.sh", "comfyui.sh"):
        text = (REPO / "deploy" / "model-profiles" / profile).read_text()
        assert re.search(r"--memory \d+g", text), profile
        assert re.search(r"--cpus \d+", text), profile
        assert "--pids-limit" in text, profile
    for app in ("ollama", "vllm-qwen4", "comfyui"):
        deployment = yaml.safe_load((K3S_DIR / "apps" / f"{app}.yaml").read_text()
                                    .replace("@UID@", "1000").replace("@GID@", "1000"))  # fmt: skip
        limits = deployment["spec"]["template"]["spec"]["containers"][0]["resources"]["limits"]
        assert {"cpu", "memory", "nvidia.com/gpu"} <= set(limits), app
