"""AP2 (ADR-0045): every resource route of /api/v1 reaches a catalog tool with arguments that tool
declares, so a route can never invent a capability or an argument."""

from __future__ import annotations

from pel_core.api.routes import ROUTES
from pel_core.catalog import all_groups


def test_every_route_maps_onto_declared_tools_and_arguments() -> None:
    groups, _, _ = all_groups()
    tools = {c.name: c for _, _, defined in groups for c in defined}
    for route in ROUTES:
        names = (
            {route.tool}
            if isinstance(route.tool, str)
            else {route.tool({}), route.tool({"artifact_id": "x"})}
        )
        for name in names:
            assert name in tools, (route.path, name)
            properties = tools[name].input_schema.get("properties")
            declared = set(properties) if isinstance(properties, dict) else set()
            assert set(route.path_args.values()) <= declared, (route.path, name)
            assert set(route.query_args) <= declared, (route.path, name)
    video = next(r for r in ROUTES if r.path == "video-jobs")
    assert not isinstance(video.tool, str)
    assert video.tool({"prompt": "x"}) == "generate_video"
    assert video.tool({"prompt": "x", "artifact_id": "a"}) == "generate_video_from_image"
    assert len({(r.method, r.path) for r in ROUTES}) == len(ROUTES)
