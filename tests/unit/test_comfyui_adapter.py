"""The ComfyUI adapter against a fake ComfyUI (no container)."""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from tests.pngtools import solid

from pel_core.adapters import AdapterCanceled, AdapterRefused
from pel_core.adapters.comfyui import TEMPLATE, ComfyUIAdapter, Txt2Img, fill, load_template
from pel_core.jobs.grants import SignedGrant

GRANT = SignedGrant(grant_id="xg-test", key_id="k", body_canonical="{}", signature="s")


class FakeComfy:
    def __init__(self) -> None:
        self.graphs: list[dict[str, Any]] = []
        self.posts: list[tuple[str, Any]] = []
        self.models: list[str] = ["DreamShaper_8_pruned.safetensors"]
        self.done = True
        self.running: list[str] = []
        self.pending: list[str] = []
        self.filename = "pel_00001_.png"
        self.status = "success"

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        path = request.url.path
        if path == "/system_stats":
            return httpx2.Response(200, json={"system": {}})
        if path == "/models/checkpoints":
            return httpx2.Response(200, json=self.models)
        if path == "/prompt":
            body = json.loads(request.content)
            self.graphs.append(body["prompt"])
            return httpx2.Response(200, json={"prompt_id": "p-mine", "number": 1})
        if path.startswith("/history/"):
            if not self.done:
                return httpx2.Response(200, json={})
            image = {"filename": self.filename, "subfolder": "", "type": "output"}
            return httpx2.Response(
                200,
                json={
                    "p-mine": {
                        "status": {"status_str": self.status},
                        "outputs": {"9": {"images": [image]}},
                    }
                },
            )
        if path == "/queue" and request.method == "GET":
            return httpx2.Response(
                200,
                json={
                    "queue_running": [[0, p] for p in self.running],
                    "queue_pending": [[1, p] for p in self.pending],
                },
            )
        if path in ("/queue", "/interrupt"):
            self.posts.append((path, json.loads(request.content)))
            return httpx2.Response(200, json={})
        if path == "/view":
            return httpx2.Response(200, content=solid(8, 8, (1, 2, 3)))
        return httpx2.Response(404)


def adapter(fake: FakeComfy, tmp_path: Path) -> ComfyUIAdapter:
    profile = tmp_path / "comfyui.sh"
    profile.write_text("")
    checkpoints = tmp_path / "checkpoints"
    checkpoints.mkdir(exist_ok=True)
    return ComfyUIAdapter(
        transport=httpx2.MockTransport(fake), profile=profile, checkpoints=checkpoints, poll=0.0
    )


def run(a: ComfyUIAdapter, **params: Any) -> dict[str, Any]:
    return a.execute("comfyui.txt2img", {"prompt": "a lighthouse", **params}, GRANT).output


def test_a_generation_fills_only_the_template_placeholders(tmp_path: Path) -> None:
    fake = FakeComfy()
    hostile = 'x"}, "10": {"class_type": "LoadImage", "inputs": {"image": "../../etc/passwd'
    out = run(adapter(fake, tmp_path), prompt=hostile, seed=42, width=640)
    graph = fake.graphs[0]
    assert set(graph) == set(load_template())  # no node added
    assert graph["6"]["inputs"]["text"] == hostile  # just a string
    assert graph["3"]["inputs"]["seed"] == 42
    assert graph["5"]["inputs"]["width"] == 640
    assert graph["4"]["inputs"]["ckpt_name"] == "DreamShaper_8_pruned.safetensors"
    assert base64.b64decode(out["png_base64"]).startswith(b"\x89PNG")


@pytest.mark.parametrize(
    "params",
    [
        {"width": 1000},
        {"steps": 100},
        {"seed": -1},
        {"prompt": ""},
        {"prompt": "x" * 501},
        {"ckpt_name": "other.safetensors"},
        {"graph": {"1": {}}},
    ],
)
def test_out_of_range_or_unknown_parameters_are_refused(
    tmp_path: Path, params: dict[str, Any]
) -> None:
    fake = FakeComfy()
    with pytest.raises(AdapterRefused, match="invalid_parameters"):
        run(adapter(fake, tmp_path), **params)
    assert fake.graphs == []


def test_an_edited_template_is_refused(tmp_path: Path) -> None:
    changed = tmp_path / "template.json"
    changed.write_text(TEMPLATE.read_text().replace("euler", "dpmpp_2m"))
    with pytest.raises(AdapterRefused, match="template_changed"):
        load_template(changed)
    with pytest.raises(AdapterRefused, match="template_changed"):
        fill({"1": {"class_type": "X", "inputs": {"a": "$unknown"}}}, Txt2Img(prompt="p"))


def test_identity_and_output_checks(tmp_path: Path) -> None:
    fake = FakeComfy()
    assert adapter(fake, tmp_path).health().healthy
    fake.models = ["DreamShaper_8_pruned.safetensors", "extra.safetensors"]
    assert adapter(fake, tmp_path).health().detail == "model_identity_mismatch"
    fake.models = ["DreamShaper_8_pruned.safetensors"]
    for name in ("../../etc/passwd", "other.png", "pel_1.png"):
        fake.filename = name
        with pytest.raises(AdapterRefused, match="unexpected_output"):
            run(adapter(fake, tmp_path))
    fake.filename, fake.status = "pel_00001_.png", "error"
    with pytest.raises(AdapterRefused, match="generation_failed"):
        run(adapter(fake, tmp_path))
    with pytest.raises(AdapterRefused, match="no_grant"):
        adapter(fake, tmp_path).execute("comfyui.txt2img", {"prompt": "p"}, None)


@pytest.mark.parametrize(
    ("running", "pending", "expected"),
    [
        ([], ["p-other", "p-mine"], [("/queue", {"delete": ["p-mine"]})]),
        (["p-mine"], ["p-other"], [("/interrupt", {"prompt_id": "p-mine"})]),
        (["p-other"], [], []),  # someone else's job is never interrupted
    ],
)
def test_cancelling_touches_only_this_jobs_prompt(
    tmp_path: Path, running: list[str], pending: list[str], expected: list[Any]
) -> None:
    fake = FakeComfy()
    fake.done, fake.running, fake.pending = False, running, pending
    with pytest.raises(AdapterCanceled):
        adapter(fake, tmp_path).execute(
            "comfyui.txt2img", {"prompt": "p"}, GRANT, should_cancel=lambda: True
        )
    assert fake.posts == expected


def test_loopback_only() -> None:
    with pytest.raises(ValueError, match="loopback"):
        ComfyUIAdapter(base_url="http://0.0.0.0:8188")


def test_a_template_must_use_every_typed_parameter() -> None:
    """A template that hard-codes a value the caller's typed parameters should set (here the
    seed) is a changed template, not a valid one."""
    template = load_template()
    template["3"]["inputs"]["seed"] = 1234
    with pytest.raises(AdapterRefused, match="template_changed"):
        fill(template, Txt2Img(prompt="p"))
