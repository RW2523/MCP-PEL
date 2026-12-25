"""W3 video generation without the GPU (ADR-0038): the reviewed Wan 2.2 templates and their
pinned hashes, the frame and size arithmetic, the MP4 check, and the adapter's video path against
a fake ComfyUI (upload, prompt, history, view, cancellation, model identity)."""

from __future__ import annotations

import base64
import hashlib
import json
import struct
from pathlib import Path
from typing import Any

import httpx2
import pytest
from tests.pngtools import solid

from pel_core.adapters import AdapterCanceled, AdapterRefused, comfyui
from pel_core.adapters.comfyui import (
    VIDEO_FILES,
    VIDEO_TEMPLATES,
    ComfyUIAdapter,
    Img2Video,
    Txt2Video,
    fill,
    frames_for,
    load_template,
)
from pel_core.jobs.grants import SignedGrant
from pel_core.jobs.video import video_parameters
from pel_core.media import MediaRefused, check_mp4
from pel_core.registry.video import SIZES

REPO = Path(__file__).resolve().parents[2]
GRANT = SignedGrant(grant_id="xg-test", key_id="k", body_canonical="{}", signature="s")
CORE_NODES = {"UNETLoader", "CLIPLoader", "VAELoader", "ModelSamplingSD3", "CLIPTextEncode",
              "Wan22ImageToVideoLatent", "KSampler", "VAEDecode", "CreateVideo", "SaveVideo",
              "LoadImage"}  # fmt: skip


def box(kind: bytes, payload: bytes = b"") -> bytes:
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


MP4 = box(b"ftyp", b"isom\x00\x00\x02\x00isomiso2avc1mp41") + box(b"free") + box(
    b"mdat", b"\x00" * 64) + box(b"moov", box(b"mvhd", b"\x00" * 100))  # fmt: skip


# --- templates and arithmetic ------------------------------------------------------------------


@pytest.mark.parametrize("operation", sorted(VIDEO_TEMPLATES))
def test_each_template_is_pinned_uses_core_nodes_only_and_saves_an_mp4(operation: str) -> None:
    path, digest = VIDEO_TEMPLATES[operation]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
    graph = load_template(path, digest)
    assert {n["class_type"] for n in graph.values()} <= CORE_NODES
    saved = [n for n in graph.values() if n["class_type"] == "SaveVideo"]
    inputs = {"video": ["10", 0], "filename_prefix": "pel", "format": "mp4", "codec": "h264"}
    assert saved == [{"class_type": "SaveVideo", "inputs": inputs}]
    loaders = {n["class_type"]: n["inputs"] for n in graph.values() if "Loader" in n["class_type"]}
    assert loaders["UNETLoader"]["unet_name"] == VIDEO_FILES["diffusion_models"][0]
    assert loaders["VAELoader"]["vae_name"] == VIDEO_FILES["vae"][0]
    assert loaders["CLIPLoader"]["clip_name"] == VIDEO_FILES["text_encoders"][0]
    placeholders = {v for n in graph.values() for v in n["inputs"].values()
                    if isinstance(v, str) and v.startswith("$")}  # fmt: skip
    fields = {f"${k}" for k in Txt2Video.model_fields}
    expected = fields | {"$image_name"} if operation == "comfyui.img2video" else fields
    assert placeholders == expected  # every typed value is used, nothing else can be set


def test_a_changed_template_is_refused(tmp_path: Path) -> None:
    path, digest = VIDEO_TEMPLATES["comfyui.txt2video"]
    changed = tmp_path / "t.json"
    changed.write_bytes(path.read_bytes().replace(b'"pel"', b'"../../x"'))
    with pytest.raises(AdapterRefused, match="template_changed"):
        load_template(changed, digest)


def test_the_lock_and_the_adapter_name_the_same_files() -> None:
    lock = json.loads((REPO / "deploy/model-profiles/comfyui-models.lock.json").read_text())
    pinned = {name: (folder, size, sha) for folder, (name, size, sha) in VIDEO_FILES.items()}
    assert {n: (e["folder"], e["bytes"], e["sha256"]) for n, e in lock["video"].items()
            if isinstance(e, dict)} == pinned  # fmt: skip
    assert "Apache-2.0" in lock["video"]["license"]


@pytest.mark.parametrize("seconds", [1, 2, 3, 4, 5])
@pytest.mark.parametrize("fps", [16, 24])
def test_frame_counts_are_four_k_plus_one_and_close_to_the_duration(seconds: int, fps: int) -> None:
    frames = frames_for(seconds, fps)
    assert (frames - 1) % 4 == 0
    assert 5 <= frames <= 121
    assert abs(frames - seconds * fps) <= 4


def test_every_size_is_a_multiple_of_32_and_the_defaults_are_480p_landscape() -> None:
    assert all(w % 32 == 0 and h % 32 == 0 for w, h in SIZES.values())
    chosen = video_parameters({"prompt": "a synthetic boat"})
    assert (chosen["width"], chosen["height"], chosen["fps"]) == (832, 480, 24)
    assert chosen["length"] == frames_for(3, 24)
    assert "image_png_base64" not in chosen
    assert Txt2Video.model_validate(chosen, strict=False).length == chosen["length"]


# --- the MP4 check -------------------------------------------------------------------------------


def test_a_well_formed_mp4_passes() -> None:
    info = check_mp4(MP4)
    assert info.brand == "isom"
    assert info.boxes == ("ftyp", "free", "mdat", "moov")


@pytest.mark.parametrize(("data", "why"), [
    (b"\x00\x00\x00\x18ftypqt  " + b"\x00" * 12 + box(b"moov") + box(b"mdat"), "unknown_brand"),
    (MP4[:-10], "truncated"),
    (MP4 + box(b"meta", b"prompt: a synthetic boat"), "unexpected_box"),  # metadata riding along
    (MP4 + box(b"udta", b"x"), "unexpected_box"),
    (box(b"ftyp", b"isom\x00\x00\x02\x00") + box(b"mdat"), "not_mp4"),  # no moov
    (MP4 + box(b"moov"), "not_mp4"),  # two moov
    (b"<html>not a video</html>xxxxxxxxxx", "not_mp4"),
    (box(b"ftyp", b"isom") + b"\x00" * (16 * 1024 * 1024), "too_large"),
])  # fmt: skip
def test_anything_else_is_refused(data: bytes, why: str) -> None:
    with pytest.raises(MediaRefused, match=why):
        check_mp4(data)


# --- the adapter's video path --------------------------------------------------------------------


class FakeComfy:
    def __init__(self) -> None:
        self.graphs: list[dict[str, Any]] = []
        self.uploads: list[tuple[str, bytes]] = []
        self.posts: list[tuple[str, Any]] = []
        self.done = True
        self.filename = "pel_00001_.mp4"
        self.video = MP4
        self.listed: dict[str, list[str]] = {f: [n] for f, (n, _, _) in VIDEO_FILES.items()}
        self.running: list[str] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/system_stats":
            return httpx2.Response(200, json={})
        if path == "/models/checkpoints":
            return httpx2.Response(200, json=["DreamShaper_8_pruned.safetensors"])
        if path.startswith("/models/"):
            return httpx2.Response(200, json=self.listed.get(path.split("/")[-1], []))
        if path == "/upload/image":
            body = request.content
            name = body.split(b'filename="', 1)[1].split(b'"', 1)[0].decode()
            self.uploads.append((name, body))
            return httpx2.Response(200, json={"name": name, "subfolder": "", "type": "input"})
        if path == "/prompt":
            self.graphs.append(json.loads(request.content)["prompt"])
            return httpx2.Response(200, json={"prompt_id": "p-mine"})
        if path.startswith("/history/"):
            if not self.done:
                return httpx2.Response(200, json={})
            saved = {"filename": self.filename, "subfolder": "", "type": "output"}
            outputs = {"11": {"images": [saved], "animated": [True]}}
            done = {"status": {"status_str": "success"}, "outputs": outputs}
            return httpx2.Response(200, json={"p-mine": done})
        if path == "/queue" and request.method == "GET":
            return httpx2.Response(200, json={"queue_running": [[0, p] for p in self.running],
                                              "queue_pending": []})  # fmt: skip
        if path in ("/queue", "/interrupt"):
            self.posts.append((path, json.loads(request.content)))
            return httpx2.Response(200, json={})
        if path == "/view":
            return httpx2.Response(200, content=self.video)
        return httpx2.Response(404)


@pytest.fixture
def small_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Stand-in model files with their own sizes and hashes (the real ones are 18 GB)."""
    models = tmp_path / "models"
    pinned = {}
    for folder, (name, _, _) in VIDEO_FILES.items():
        (models / folder).mkdir(parents=True)
        data = f"synthetic {folder}".encode()
        (models / folder / name).write_bytes(data)
        pinned[folder] = (name, len(data), hashlib.sha256(data).hexdigest())
    (models / "checkpoints").mkdir()
    monkeypatch.setattr(comfyui, "VIDEO_FILES", pinned)
    return models


def make(fake: FakeComfy, models: Path, tmp_path: Path) -> ComfyUIAdapter:
    profile = tmp_path / "comfyui.sh"
    profile.write_text("")
    return ComfyUIAdapter(transport=httpx2.MockTransport(fake), profile=profile,
                          checkpoints=models / "checkpoints", poll=0.0)  # fmt: skip


def test_text_to_video_returns_the_mp4_and_fills_only_placeholders(
    small_files: Path, tmp_path: Path
) -> None:
    fake = FakeComfy()
    a = make(fake, small_files, tmp_path)
    hostile = 'x"}, "13": {"class_type": "SaveImage", "inputs": {"filename_prefix": "../../x'
    chosen = {"prompt": hostile, "width": 832, "height": 480, "length": 17, "fps": 16,
              "steps": 8, "seed": 3}  # fmt: skip
    out = a.execute("comfyui.txt2video", chosen, GRANT).output
    assert base64.b64decode(out["mp4_base64"]) == MP4
    assert (out["width"], out["height"], out["frames"], out["fps"]) == (832, 480, 17, 16)
    graph = fake.graphs[0]
    path, digest = VIDEO_TEMPLATES["comfyui.txt2video"]
    assert set(graph) == set(load_template(path, digest))  # no node added
    assert graph["5"]["inputs"]["text"] == hostile  # the prompt is a value, not structure


def test_image_to_video_uploads_the_start_image_under_a_fixed_name(
    small_files: Path, tmp_path: Path
) -> None:
    fake = FakeComfy()
    png = solid(16, 16, (10, 20, 30))
    a = make(fake, small_files, tmp_path)
    start = base64.b64encode(png).decode()
    chosen = {"prompt": "the cube turns", "width": 640, "height": 640, "length": 17, "fps": 16,
              "image_png_base64": start}  # fmt: skip
    a.execute("comfyui.img2video", chosen, GRANT)
    ((name, body),) = fake.uploads
    assert name.startswith("pel-in-")
    assert name.endswith(".png")
    assert png in body
    assert fake.graphs[0]["12"]["inputs"]["image"] == name
    with pytest.raises(AdapterRefused, match="invalid_parameters"):  # not a PNG
        a.execute("comfyui.img2video", {"prompt": "x", "image_png_base64":
                  base64.b64encode(b"GIF89a-not-png").decode()}, GRANT)  # fmt: skip


@pytest.mark.parametrize("change", [
    {"filename": "../../etc/passwd"}, {"filename": "pel_00001_.png"},
    {"filename": "other_00001_.mp4"},
])  # fmt: skip
def test_an_unexpected_output_is_refused(change: dict[str, str], small_files: Path,
                                         tmp_path: Path) -> None:  # fmt: skip
    fake = FakeComfy()
    fake.filename = change["filename"]
    with pytest.raises(AdapterRefused, match="unexpected_output"):
        make(fake, small_files, tmp_path).execute("comfyui.txt2video", {"prompt": "x"}, GRANT)


def test_a_video_over_the_limit_is_refused(small_files: Path, tmp_path: Path) -> None:
    fake = FakeComfy()
    fake.video = b"\x00" * (comfyui.MAX_VIDEO_BYTES + 1)
    with pytest.raises(AdapterRefused, match="video_too_large"):
        make(fake, small_files, tmp_path).execute("comfyui.txt2video", {"prompt": "x"}, GRANT)


def test_typed_values_out_of_range_are_refused(small_files: Path, tmp_path: Path) -> None:
    a = make(FakeComfy(), small_files, tmp_path)
    for bad in ({"length": 18}, {"length": 200}, {"width": 1000}, {"fps": 30}, {"steps": 99}):
        with pytest.raises(AdapterRefused, match="invalid_parameters"):
            a.execute("comfyui.txt2video", {"prompt": "x", **bad}, GRANT)


def test_cancel_removes_only_our_running_prompt(small_files: Path, tmp_path: Path) -> None:
    fake = FakeComfy()
    fake.done = False
    fake.running = ["p-mine"]
    with pytest.raises(AdapterCanceled):
        make(fake, small_files, tmp_path).execute(
            "comfyui.txt2video", {"prompt": "x"}, GRANT, should_cancel=lambda: True
        )
    assert ("/interrupt", {"prompt_id": "p-mine"}) in fake.posts


def test_health_needs_exactly_the_reviewed_video_files_and_a_changed_one_fails_closed(
    small_files: Path, tmp_path: Path
) -> None:
    fake = FakeComfy()
    a = make(fake, small_files, tmp_path)
    assert a.video_installed()
    assert a.video_available()
    assert a.health().healthy
    fake.listed["diffusion_models"].append("extra.safetensors")
    assert a.health().detail == "model_identity_mismatch"
    name = comfyui.VIDEO_FILES["vae"][0]
    (small_files / "vae" / name).write_bytes(b"synthetic vaf")  # same size, different bytes
    assert "video_model_changed" in a.check_compatibility().reasons


def test_without_the_files_there_is_no_video_and_images_are_unaffected(tmp_path: Path) -> None:
    models = tmp_path / "models"
    (models / "checkpoints").mkdir(parents=True)
    fake = FakeComfy()
    fake.listed = {}
    a = make(fake, models, tmp_path)
    assert not a.video_installed()
    assert a.health().healthy  # the image checkpoint check alone
    assert "video_model_changed" not in a.check_compatibility().reasons


def test_fill_refuses_a_missing_or_an_extra_value() -> None:
    path, digest = VIDEO_TEMPLATES["comfyui.txt2video"]
    values = Txt2Video(prompt="x").model_dump()
    fill(load_template(path, digest), values)
    with pytest.raises(AdapterRefused):
        fill(load_template(path, digest), {k: v for k, v in values.items() if k != "seed"})
    with pytest.raises(AdapterRefused):
        fill(load_template(path, digest), {**values, "unet_name": "other.safetensors"})
    assert Img2Video.model_fields.keys() - Txt2Video.model_fields.keys() == {"image_png_base64"}


# --- 720p stays off until the owner turns it on (two freezes on 2026-12-24) ------------------


def test_720p_is_refused_and_not_listed_unless_turned_on() -> None:
    from pel_core.errors import PelError
    from pel_core.gateway.job_tools import JobTools
    from pel_core.registry.video import video_listing
    from pel_core.schemas import ErrorCode

    tools = JobTools(store=object())  # type: ignore[arg-type]  # refused before the store is used
    assert tools.video_resolutions == ("480p",)
    for name in ("generate_video", "generate_video_from_image"):
        arguments: dict[str, Any] = {"prompt": "a synthetic boat", "resolution": "720p"}
        if name == "generate_video_from_image":
            arguments["artifact_id"] = "art-" + "0" * 32
        with pytest.raises(PelError) as refused:
            getattr(tools, name)(None, arguments)
        assert refused.value.code is ErrorCode.INCOMPATIBLE
    assert video_listing()["resolutions"] == ["480p"]
    assert video_listing(("480p", "720p"))["resolutions"] == ["480p", "720p"]
    assert video_parameters({"prompt": "x"})["height"] == 480  # the default is 480p now
