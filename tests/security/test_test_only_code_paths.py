"""Test-only components must refuse real mode on their own, not rely on Settings alone.

``Settings`` already rejects test shortcuts in real mode. These tests build a
settings object that skips that validation, the way a future bug or a careless
refactor might, and confirm every mock component still refuses to load.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest

from pel_core.gateway.app import build_dev_gateway
from pel_core.gateway.mcp_server import build_mcp_server
from pel_core.identity.dev import DevIdentityProvider
from pel_core.runtime.aggregate import SyntheticFinanceStore
from pel_core.settings import MockOnlyFeatureError, PelMode, Settings
from pel_core.synthetic import SyntheticDataset

SRC = Path(__file__).resolve().parents[2] / "src" / "pel_core"


@pytest.fixture
def forged_real_settings() -> Settings:
    """Real mode with every test shortcut switched on, bypassing validation."""
    return Settings.model_construct(
        mode=PelMode.REAL,
        enable_test_identity=True,
        enable_mock_adapters=True,
        strict_local=True,
        port=8765,
        dev_token_file=Path("var/dev-tokens.json"),
    )


def test_identity_provider_refuses_real_mode(forged_real_settings: Settings, clock: Any) -> None:
    with pytest.raises(MockOnlyFeatureError, match="real mode"):
        DevIdentityProvider(forged_real_settings, clock)


def test_synthetic_store_refuses_real_mode(
    forged_real_settings: Settings, dataset: SyntheticDataset
) -> None:
    with pytest.raises(MockOnlyFeatureError, match="real mode"):
        SyntheticFinanceStore(forged_real_settings, dataset)


def test_gateway_composition_refuses_real_mode(forged_real_settings: Settings, clock: Any) -> None:
    with pytest.raises(MockOnlyFeatureError, match="real mode"):
        build_dev_gateway(forged_real_settings, clock)


@pytest.mark.parametrize(("identity", "mocks"), [(False, False), (True, False), (False, True)])
def test_gateway_needs_both_test_switches(
    clean_env: pytest.MonkeyPatch, clock: Any, identity: bool, mocks: bool
) -> None:
    settings = Settings(
        mode=PelMode.TEST, enable_test_identity=identity, enable_mock_adapters=mocks
    )
    with pytest.raises(MockOnlyFeatureError):
        build_dev_gateway(settings, clock)


def test_no_request_telemetry_middleware_is_installed(gateway: Any) -> None:
    server = build_mcp_server(gateway.service, gateway.identity)
    assert server.middleware == []


def test_the_bind_address_is_a_constant_not_a_setting() -> None:
    assert "host" not in Settings.model_fields
    app_source = (SRC / "gateway" / "app.py").read_text()
    main_source = (SRC / "gateway" / "__main__.py").read_text()
    assert 'LOOPBACK_HOST = "127.0.0.1"' in app_source
    assert "host=LOOPBACK_HOST" in app_source
    assert "host=LOOPBACK_HOST" in main_source
    for source in (app_source, main_source):
        assert "0.0.0.0" not in source  # noqa: S104


def test_only_the_issuer_key_fetcher_makes_outbound_requests() -> None:
    """One outbound HTTP client in the core: the issuer's key set, at a URL fixed at start-up."""
    banned = ("import requests", "import urllib", "import socket", "os.system", "import aiohttp")
    http_users, process_users, egress_users = [], [], []
    for path in sorted(SRC.rglob("*.py")):
        source = path.read_text()
        name = path.relative_to(SRC).as_posix()
        if name == "sandbox/executor.py":
            # The test-only sandbox probe imports socket and subprocess to prove both fail inside
            # the sandbox. Those imports must stay inside _probe, which only --probe enables.
            probe = source[source.index("def _probe(") : source.index("\ndef _job(")]
            source = source.replace(probe, "")
            assert "--probe" in source
        if name == "sandbox/adapter_executor.py":
            # ADR-0029: the confined adapter step's own test-only probe (``--probe``) imports socket
            # and subprocess to prove every other way out fails inside the step. Only there.
            probe = source[source.index("def _probe(") : source.index("\ndef _load(")]
            source = source.replace(probe, "")
            assert "--probe" in source
        if name in ("sandbox/document_extract.py", "sandbox/speech_step.py",
                    "sandbox/video_step.py"):  # fmt: skip
            # F1 (ADR-0033) and A1 (ADR-0050): the confined step's own test-only probe
            # (``--probe``) imports socket to prove the step reaches nothing. Only there.
            probe = source[source.index("def _probe(") : source.index("\ndef main(")]
            source = source.replace(probe, "")
            assert "--probe" in source
        if name == "bridge/servers/synthetic.py":
            # D1 (ADR-0043): the synthetic test server tries the network on purpose, to prove the
            # bridge step refuses it. It runs only inside that step; only its one tool may.
            assert source.count("socket.create_connection(") == 1
            assert "def try_network(" in source
            source = source.replace("import socket\n", "", 1)
        if name == "egress/client.py":
            # E5b (ADR-0027): the one module that connects beyond loopback. It may import socket
            # only to resolve and to connect to the address it checked; asserted below.
            source = source.replace("import socket\n", "", 1)
            egress_users.append(name)
        for needle in banned:
            assert needle not in source, f"{needle!r} in {name}"
        if "import httpx" in source:
            http_users.append(name)
        if "import subprocess" in source:
            process_users.append(name)
    assert http_users == [
        "adapters/comfyui.py",
        "adapters/ollama.py",
        "adapters/trtllm.py",
        "adapters/vllm.py",
        "bench/vision.py",
        "identity/jwks.py",
        "inference/openai_compat.py",
        "loopback.py",  # makes the client the loopback adapters share; sends nothing itself
        "sandbox/api_step.py",  # ADR-0052: names its errors; the client is loopback's
        "sdk/kit.py",
        "vector/qdrant.py",
        "web/session.py",
    ]
    # loopback: the one client those modules use. No redirect, no proxy or other setting from the
    # environment, no certificate authority (tests/unit/test_loopback_client.py checks each).
    shared = (SRC / "loopback.py").read_text()
    assert "follow_redirects=False" in shared
    assert "trust_env=False" in shared
    # sdk/kit (D1, ADR-0040): the SDK's client for a new adapter, bound to one loopback port,
    # never following redirects.
    kit = (SRC / "sdk" / "kit.py").read_text()
    assert r"^http://127\.0\.0\.1:(\d{4,5})$" in kit
    assert "loopback.client(" in kit
    assert "httpx2.Client(" not in kit
    assert "base_url=loopback_url(base_url)" in kit
    # web/session: the OIDC token endpoint of MCP-PEL's own Keycloak (code exchange, refresh).
    web = (SRC / "web" / "session.py").read_text()
    assert "follow_redirects=False" in web
    # adapters/trtllm (F2): only the vLLM adapter's loopback client, for health; no client of
    # its own, so it reaches nothing the vLLM adapter cannot.
    trtllm = (SRC / "adapters" / "trtllm.py").read_text()
    assert "httpx2.Client" not in trtllm
    assert "self._get(" in trtllm
    comfy = (SRC / "adapters" / "comfyui.py").read_text()
    assert r"^http://127\.0\.0\.1:(\d{4,5})$" in comfy
    assert "loopback.client(" in comfy
    assert "httpx2.Client(" not in comfy
    qdrant = (SRC / "vector" / "qdrant.py").read_text()
    assert r"^http://127\.0\.0\.1:(\d{4,5})$" in qdrant
    assert "loopback.client(" in qdrant
    assert "httpx2.Client(" not in qdrant
    vllm = (SRC / "adapters" / "vllm.py").read_text()
    assert r"^http://127\.0\.0\.1:(\d{4,5})$" in vllm
    assert "loopback.client(" in vllm
    assert "httpx2.Client(" not in vllm
    ollama = (SRC / "adapters" / "ollama.py").read_text()
    assert r"^http://127\.0\.0\.1:(\d{4,5})$" in ollama
    assert "loopback.client(" in ollama
    assert "httpx2.Client(" not in ollama
    # bench/vision: an operator CLI that talks only to MCP-PEL's Ollama on 127.0.0.1.
    vision = (SRC / "bench" / "vision.py").read_text()
    assert 'parts.hostname != "127.0.0.1"' in vision
    assert "loopback.client(" in vision
    assert "httpx2.Client(" not in vision
    model_client = (SRC / "inference" / "openai_compat.py").read_text()
    assert r"^http://127\.0\.0\.1:(\d{2,5})/v1$" in model_client
    assert "loopback.client(" in model_client
    assert "httpx2.Client(" not in model_client
    # preflight: read-only inventory commands. sandbox/runner: starts our own executor module with
    # a fixed argument list, an empty environment and a new session.
    # adapters/ollama: runs its reviewed profile script with a fixed [profile, start|stop] argv.
    # agents/openshell: the pinned OpenShell CLI with fixed argument lists, a minimal environment,
    # no standard input, MCP-PEL's client certificate and the loopback gateway only (P7).
    # system/telemetry: read-only nvidia-smi queries and `docker ps`, absolute paths, fixed
    # argument lists, no shell (E1, ADR-0020).
    assert egress_users == ["egress/client.py"]
    egress = (SRC / "egress" / "client.py").read_text()
    assert "ssl.create_default_context()" in egress
    for unsafe in ("CERT_NONE", "check_hostname = False", "verify=False", "_create_unverified"):
        assert unsafe not in egress, unsafe
    # The address is checked before any connection, and the connection goes to that address.
    request = egress[egress.index("    def request(") :]
    assert request.index("public(a)") < request.index("self._fetch(")
    assert "socket.create_connection((self._address, 443)" in egress
    # Nothing else in the core imports the standard library's HTTP or TLS clients.
    for path in sorted(SRC.rglob("*.py")):
        other = path.relative_to(SRC).as_posix()
        if other != "egress/client.py":
            text = path.read_text()
            assert "import http.client" not in text, other
            if other == "loopback.py":
                # An empty context: no certificate authority, so https can only fail. Nothing else.
                assert text.count("ssl.") == 2  # both in the next line
                assert "verify=ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)" in text
                continue
            assert "import ssl" not in text, other
    # coding/git (E3, ADR-0023): /usr/bin/git plumbing with fixed argument lists, no hooks, an
    # empty global and system configuration, and never a command that reaches a remote.
    assert process_users == [
        "adapters/comfyui.py",
        "adapters/ollama.py",
        "adapters/vllm.py",
        "agents/openshell.py",
        "coding/git.py",
        "preflight.py",
        "sandbox/compute.py",
        "sandbox/document_extract.py",
        "sandbox/runner.py",
        "sandbox/scope.py",
        "sandbox/video_step.py",
        "system/telemetry.py",
    ]
    # sandbox/compute (E3, ADR-0022): starts our own module with a fixed argument list; the agent
    # code is executed only in that process, and only after confinement succeeded.
    compute = (SRC / "sandbox" / "compute.py").read_text()
    assert '"-I", "-m", "pel_core.sandbox.compute"' in compute
    assert "shell=True" not in compute
    body = compute[compute.index("def main(") :]
    assert body.index("confine(") < body.index("read_text()") < body.index("exec(compile(")
    assert compute.count("exec(compile(") == 1
    # sandbox/document_extract (F1, ADR-0033): runs only poppler's pdftotext at a fixed path,
    # only for a PDF, after confinement (Landlock lets it execute that one file and its loader).
    reader = (SRC / "sandbox" / "document_extract.py").read_text()
    assert 'PDFTOTEXT = Path("/usr/bin/pdftotext")' in reader
    assert "shell=True" not in reader
    body = reader[reader.index("def main(") :]
    assert body.index("confine(") < body.index("sys.stdin.buffer.read(")
    assert "executables=[PROGRAMS[args.format], LOADER] if args.format in PROGRAMS else []" in body
    assert 'PDFTOPPM = Path("/usr/bin/pdftoppm")' in reader  # ADR-0049: draws one page
    assert 'PROGRAMS = {"pdf": PDFTOTEXT, "pdf-page": PDFTOPPM, "jpeg": PDFTOPPM}' in reader
    # sandbox/video_step (ADR-0051): ffprobe and ffmpeg at fixed paths, after confinement, with no
    # network; they open one file as MP4 and may follow no protocol but files.
    videos = (SRC / "sandbox" / "video_step.py").read_text()
    assert 'FFMPEG, FFPROBE = Path("/usr/bin/ffmpeg"), Path("/usr/bin/ffprobe")' in videos
    assert "shell=True" not in videos
    assert "connect_ports" not in videos
    assert "executables=[FFMPEG, FFPROBE, LOADER]" in videos
    assert videos.count('"-protocol_whitelist", "file", "-f", "mov"') == 2
    body = videos[videos.index("def main(") :]
    assert body.index("confine(") < body.index("sys.stdin.buffer.read(")
    # sandbox/api_step (ADR-0052): one port on this computer, no program, confined before input.
    calls = (SRC / "sandbox" / "api_step.py").read_text()
    assert "connect_ports=[args.port]" in calls
    assert "executables" not in calls
    assert "loopback.client(" in calls
    body = calls[calls.index("def main(") :]
    assert body.index("confine(") < body.index("sys.stdin.buffer.read(")
    # sandbox/scope: systemd-run at a fixed path, to create a capped scope.
    scope = (SRC / "sandbox" / "scope.py").read_text()
    assert 'SYSTEMD_RUN = "/usr/bin/systemd-run"' in scope
    assert "shell=True" not in scope
    git = (SRC / "coding" / "git.py").read_text()
    assert 'GIT = "/usr/bin/git"' in git
    assert "shell=True" not in git
    assert git.count("self._run(") == 1
    for safety in ("core.hooksPath=/dev/null", "core.fsmonitor=false", "protocol.allow=never",
                   '"GIT_CONFIG_NOSYSTEM": "1"', '"GIT_CONFIG_GLOBAL": "/dev/null"'):  # fmt: skip
        assert safety in git, safety
    for remote in ('"push"', '"fetch"', '"pull"', '"clone"', '"remote"', '"checkout"', '"reset"'):
        assert remote not in git, remote
    # A branch is created only if it does not exist: the empty old value of update-ref.
    assert 'f"refs/heads/{branch}", commit, "")' in git
    telemetry = (SRC / "system" / "telemetry.py").read_text()
    assert 'NVIDIA_SMI = "/usr/bin/nvidia-smi"' in telemetry
    assert 'DOCKER = "/usr/bin/docker"' in telemetry
    assert "shell=True" not in telemetry
    assert telemetry.count("subprocess.run(") == 1
    openshell = (SRC / "agents" / "openshell.py").read_text()
    assert "shell=True" not in openshell
    assert "stdin=subprocess.DEVNULL" in openshell
    assert 'endpoint: str = "https://127.0.0.1:17670"' in openshell
    assert '"--policy", str(self._config.policy)' in openshell
    for adapter in ("comfyui.py", "ollama.py", "vllm.py"):
        assert "shell=True" not in (SRC / "adapters" / adapter).read_text()
    runner = (SRC / "sandbox" / "runner.py").read_text()
    # sandbox/runner starts only MCP-PEL's own confined modules (an allowlist it checks), with
    # ``python -I -m`` (final stabilization: the executor and the confined adapter step; F1:
    # the confined document reader).
    from pel_core.sandbox.runner import CONFINED_MODULES

    assert CONFINED_MODULES == ("pel_core.sandbox.executor", "pel_core.sandbox.adapter_executor",
                                "pel_core.sandbox.document_extract",
                                "pel_core.sandbox.speech_step",
                                "pel_core.sandbox.video_step",
                                "pel_core.sandbox.api_step",
                                "pel_core.sandbox.bridge_step")  # fmt: skip
    # A1 (ADR-0050): the speech step has no network and may run no program, and nothing else in
    # MCP-PEL loads the native speech library.
    speech = (SRC / "sandbox" / "speech_step.py").read_text()
    assert "connect_ports" not in speech
    assert "executables" not in speech
    loaders = [p.name for p in SRC.rglob("*.py") if "import sherpa_onnx" in p.read_text()]
    assert loaders == ["speech_step.py"]
    # D1 (ADR-0043): the bridge step has no network (no connect ports) and may run only the
    # Python interpreter and its loader, for MCP-PEL's own server modules only.
    bridge = (SRC / "sandbox" / "bridge_step.py").read_text()
    assert "connect_ports" not in bridge
    assert "executables=[Path(sys.executable).resolve(), LOADER]" in bridge
    assert r'MODULE = re.compile(r"^pel_core\.bridge\.servers\.' in bridge
    assert "env={}" in bridge
    assert "module[0] not in CONFINED_MODULES" in runner
    assert 'sys.executable, "-I", "-m", module[0]' in runner
    assert "shell=True" not in runner
    jwks = (SRC / "identity" / "jwks.py").read_text()
    assert "follow_redirects=False" in jwks
    assert '"/protocol/openid-connect/certs"' in jwks


def test_protected_data_is_read_only_by_the_registered_aggregate() -> None:
    """Only the two finance stores and the migrations that define the functions touch the data:
    the aggregate (0001) and the HR managed view's two functions (0022, ADR-0031)."""
    readers = sorted(
        path.relative_to(SRC).as_posix()
        for path in SRC.rglob("*.py")
        if any(
            marker in path.read_text()
            for marker in ("finance.employees", "FROM employees", "salary_cohort")
        )
    )
    assert readers == [
        "cli.py",  # operator command that loads the synthetic dataset, as pel_migrator only
        "db/migrations/versions/0001_initial.py",
        "db/migrations/versions/0022_hr_records.py",
        "runtime/aggregate.py",
        "runtime/postgres_finance.py",
    ]
    # The HR view reads only through its two functions, on its own role, from the viewer.
    hr = (SRC / "hr.py").read_text()
    assert set(re.findall(r"FROM (finance\.\w+)", hr)) == {"finance.hr_records",
                                                         "finance.hr_departments"}  # fmt: skip
    markers = ("finance.hr_records", "HrRecords(")
    users = sorted(p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")
                   if any(m in p.read_text() for m in markers))  # fmt: skip
    assert users == ["db/migrations/versions/0022_hr_records.py", "gateway/app.py", "hr.py"]


def test_the_gateway_never_imports_the_operator_cli() -> None:
    for path in sorted(SRC.rglob("*.py")):
        if path.name != "cli.py":
            assert "pel_core.cli" not in path.read_text(), path.relative_to(SRC)


def test_no_sql_is_built_from_strings_at_runtime() -> None:
    """Every SQL statement is a constant with bound parameters; none is formatted."""
    for path in sorted(SRC.rglob("*.py")):
        source = path.read_text()
        for needle in ('text(f"', "text(f'", 'execute(f"', "execute(f'", ".format(", "% ("):
            if needle in source and "migrations" not in path.parts:
                raise AssertionError(f"{needle!r} in {path.relative_to(SRC)}")


def test_the_sdk_resource_check_stays_on_in_real_mode() -> None:
    """Second audience check, after JwtVerifier's: the SDK refuses tokens for another resource."""
    source = (SRC / "gateway" / "app.py").read_text()
    assert "validate_token_resource=True" in source
    assert "validate_token_resource=False" not in source
    transport = (SRC / "identity" / "transport.py").read_text()
    assert "resource=self._resource" in transport


def test_tailnet_exposure_is_serve_only_and_path_limited() -> None:
    """P2.8: never Funnel (public internet); forward only the MCP, sign-in and viewer paths.
    The viewer (owner decision 2026-12-22, ADR-0024) and the workspace (owner decision 2026-12-24,
    ADR-0035) are the only browser pages on the tailnet; the operator console never is."""
    script = (SRC.parents[1] / "deploy" / "tailnet" / "serve.sh").read_text()
    commands = [line.strip() for line in script.splitlines() if line.strip().startswith('"$TS"')]
    assert "funnel" not in script.replace("never `tailscale funnel`", "")
    targets = sorted(
        line.split()[-1] for line in commands if " serve --bg " in line or line.endswith("\\")
    )
    forwarded = {
        line.split("--set-path=")[1].split()[0] for line in commands if "--set-path=" in line
    }
    assert forwarded == {
        "/mcp",
        "/.well-known/oauth-protected-resource",
        "/realms/mcp-pel",
        "/resources",
        "/viewer",
        "/workspace",
    }
    assert not any("8766" in line for line in commands)  # the console's port, never forwarded
    for line in commands:
        assert "0.0.0.0" not in line  # noqa: S104
    assert targets  # the enable branch exists


def test_keycloak_marks_sign_in_cookies_secure_on_the_tailnet() -> None:
    """W1 tailnet check (2026-12-24): behind tailscale serve Keycloak saw plain http and set its
    sign-in cookies without Secure. It trusts X-Forwarded-Proto now, while its advertised URLs
    stay the fixed hostname (KNOWN_ISSUES, 2026-12-21) and its port stays loopback-only."""
    compose = (SRC.parents[1] / "deploy" / "compose.yaml").read_text()
    keycloak = compose.split("container_name: mcp-pel-keycloak", 1)[1].split("healthcheck:", 1)[0]
    assert "- --proxy-headers=xforwarded" in keycloak
    assert "--hostname-backchannel-dynamic=${KC_HOSTNAME_BACKCHANNEL_DYNAMIC:-false}" in keycloak
    assert '"127.0.0.1:18080:8080"' in keycloak


def test_the_gateway_still_binds_loopback_only() -> None:
    app = (SRC / "gateway" / "app.py").read_text()
    assert 'LOOPBACK_HOST = "127.0.0.1"' in app
    assert "host=LOOPBACK_HOST" in app
