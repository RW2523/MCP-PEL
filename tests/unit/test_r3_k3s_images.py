"""Images work in K3s mode, where only the image checkpoint is mounted; videos are not offered.

With the video files on this computer's disk, the adapter wanted ComfyUI to list them too. The K3s
pod has the checkpoint alone, so it never became healthy and every image job failed.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Any

import httpx2
import pytest
import yaml  # type: ignore[import-untyped]  # PyYAML: installed with detect-secrets (dev)
from tests.unit.test_w3_video import GRANT, FakeComfy, small_files

from pel_core.adapters import AdapterRefused, comfyui
from pel_core.adapters.comfyui import ComfyUIAdapter
from pel_core.orchestration import app_profile
from pel_core.system.heat import HeatGuard

__all__ = ["small_files"]  # the fixture: the three video files, small and pinned
REPO = Path(__file__).resolve().parents[2]


def k3s_adapter(fake: FakeComfy, models: Path, **more: Any) -> ComfyUIAdapter:
    return ComfyUIAdapter(transport=httpx2.MockTransport(fake), checkpoints=models / "checkpoints",
                          profile=app_profile("comfyui", "k3s"), poll=0.0, **more)  # fmt: skip


def pod() -> FakeComfy:
    """ComfyUI as the K3s pod runs it: its video folders are there and empty."""
    fake = FakeComfy()
    fake.listed = {}
    return fake


def test_with_images_only_the_pod_is_healthy_and_no_video_is_offered(small_files: Path) -> None:
    both = k3s_adapter(pod(), small_files)
    assert both.video_installed()  # the files are on this computer's disk
    assert both.health().detail == "model_identity_mismatch"  # so image jobs failed here
    adapter = k3s_adapter(pod(), small_files, video=False)
    assert adapter.health().healthy
    assert not adapter.video_installed()  # the gateway registers the video tools on this
    assert not adapter.video_available()
    with pytest.raises(AdapterRefused, match="unknown_operation"):
        adapter.execute("comfyui.txt2video", {"prompt": "x"}, GRANT)


def test_a_changed_video_file_does_not_stop_a_pod_that_never_sees_it(small_files: Path) -> None:
    name = comfyui.VIDEO_FILES["vae"][0]
    (small_files / "vae" / name).write_bytes(b"synthetic vaf")
    both = k3s_adapter(pod(), small_files).check_compatibility().reasons
    images = k3s_adapter(pod(), small_files, video=False).check_compatibility().reasons
    assert "video_model_changed" in both
    assert images == ("checkpoint_missing",)  # this test has no checkpoint file


def test_the_image_checkpoint_is_checked_as_strictly_as_before(
    small_files: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import hashlib

    data = b"reviewed checkpoint"
    monkeypatch.setattr(comfyui, "CHECKPOINT_BYTES", len(data))
    monkeypatch.setattr(comfyui, "CHECKPOINT_SHA256", hashlib.sha256(data).hexdigest())
    path = small_files / "checkpoints" / comfyui.CHECKPOINT
    path.write_bytes(data)
    adapter = k3s_adapter(pod(), small_files, video=False)
    assert adapter.check_compatibility().compatible
    path.write_bytes(data[::-1])  # the same size
    assert adapter.check_compatibility().reasons == ("checkpoint_missing",)


def test_the_k3s_pod_matches_the_docker_profile_for_images() -> None:
    text = (REPO / "deploy/k3s/apps/comfyui.yaml").read_text()
    pod_spec = yaml.safe_load(text.replace("@UID@", "1000").replace("@GID@", "1000"))["spec"][
        "template"]["spec"]  # fmt: skip
    (container,) = pod_spec["containers"]
    models = [m["mountPath"] for m in container["volumeMounts"] if "/models/" in m["mountPath"]]
    assert models == ["/opt/comfyui/models/checkpoints"]  # video=False says the same
    environment = {e["name"]: e["value"] for e in container["env"]}
    docker = (REPO / "deploy/model-profiles/comfyui.sh").read_text()
    assert "-e CUDA_LAUNCH_BLOCKING=1" in docker
    assert environment["CUDA_LAUNCH_BLOCKING"] == "1"


def test_work_goes_on_where_nothing_can_be_paused(small_files: Path, tmp_path: Path) -> None:
    """The K3s profile has no pause: it says so with an error, and the job still finishes."""
    profile = app_profile("comfyui", "k3s")
    config = tmp_path / "apps.kubeconfig"
    config.write_text("")
    done = subprocess.run(  # noqa: S603 - the reviewed profile, a verb it does not know
        [str(profile), "pause"], check=False, capture_output=True, timeout=15,
        env={"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "PEL_K3S_KUBECONFIG": str(config)},
    )  # fmt: skip
    assert done.returncode == 2
    adapter = k3s_adapter(pod(), small_files, video=False)
    adapter._profile = Path("/bin/false")
    asked = threading.Event()

    def pause() -> bool:
        asked.set()
        return adapter.pause()

    guard = HeatGuard(read_gpu=lambda: 75.0, read_zones=lambda: 75.0)
    with guard.pacing(pause, adapter.resume, tick=0.001):
        assert asked.wait(5)
        time.sleep(0.01)
        finished = True
    assert finished
    assert adapter.pause() is False
