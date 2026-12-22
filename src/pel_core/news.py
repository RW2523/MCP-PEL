"""``read_news_feeds`` (E5b, ADR-0027): the approved RSS and Atom feeds, read through the egress
gateway and parsed only in the confined sandbox.

The gateway fetches each approved feed (``pel_core.egress``). The XML is parsed only inside the
confined sandbox by ``PARSER``:
- a DOCTYPE or ENTITY declaration refuses that feed;
- it returns titles, links, short plain-text summaries and dates, as bounded JSON.

The gateway re-types that answer field by field. Feed text is public (L0) and untrusted: it is
data for the digest, never an instruction, and its links are never fetched.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any

from pydantic import Field, JsonValue

from pel_core.agents.openshell import SandboxCanceled, SandboxError
from pel_core.coding.testrun import WorkspaceSandbox
from pel_core.egress import EgressClient, EgressRefused
from pel_core.errors import PelError
from pel_core.guard import parse_arguments
from pel_core.schemas import Contract, ErrorCode, ReasonCode, TrustedContext

READ_NEWS_FEEDS = "read_news_feeds"
MAX_ITEMS = 30

PARSER = r"""
import html, json, re
import xml.etree.ElementTree as ET
ATOM = "{http://www.w3.org/2005/Atom}"
RDF = "{http://purl.org/rss/1.0/}"
DC = "{http://purl.org/dc/elements/1.1/}"
TAG = re.compile(r"<[^>]{0,2000}>")

def clean(text, width):
    text = html.unescape(TAG.sub(" ", text or ""))
    return " ".join(text.split())[:width]

def first(node, *names):
    for name in names:
        found = node.find(name)
        if found is not None and (found.text or found.get("href")):
            return found.text or found.get("href") or ""
    return ""

feeds = {}
for source in inputs["sources"]:
    try:
        data = open(source + ".xml", "rb").read()
        lowered = data.lower()
        if b"<!doctype" in lowered or b"<!entity" in lowered:
            raise ValueError("dtd")
        root = ET.fromstring(data)
        nodes = list(root.iter("item")) or list(root.iter(RDF + "item"))
        nodes = nodes or list(root.iter(ATOM + "entry"))
        items = []
        for node in nodes[: inputs["per_feed"]]:
            link = first(node, "link", RDF + "link")
            if not link:
                for candidate in node.findall(ATOM + "link"):
                    if candidate.get("rel", "alternate") == "alternate":
                        link = candidate.get("href") or ""
                        break
            items.append({
                "title": clean(first(node, "title", RDF + "title", ATOM + "title"), 200),
                "link": link.strip()[:300],
                "summary": clean(first(node, "description", RDF + "description",
                                       ATOM + "summary", ATOM + "content"), 300),
                "published": clean(first(node, "pubDate", DC + "date", ATOM + "published",
                                         ATOM + "updated"), 40),
            })
        feeds[source] = {"items": items, "error": None}
    except Exception as error:
        feeds[source] = {"items": [], "error": "unreadable" if str(error) != "dtd" else "dtd"}
# The answer must stay under the sandbox's output limit: shorten summaries, then drop the last
# items of the longest feeds, until it fits.
width = 300
while len(json.dumps(feeds)) > 14000 and width > 0:
    width -= 60
    for feed in feeds.values():
        for item in feed["items"]:
            item["summary"] = item["summary"][:width]
while len(json.dumps(feeds)) > 14000:
    longest = max(feeds.values(), key=lambda feed: len(feed["items"]))
    if not longest["items"]:
        break
    longest["items"].pop()
result = {"feeds": feeds}
"""


class FeedsRequest(Contract):
    sources: Annotated[list[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{2,40}$")]] | None,
                       Field(max_length=10)] = None  # fmt: skip
    max_items: Annotated[int, Field(ge=1, le=MAX_ITEMS)] = 15


def _text(value: object, width: int) -> str:
    return value[:width] if isinstance(value, str) else ""


class NewsTools:
    def __init__(
        self, egress: EgressClient, feeds: Mapping[str, str], sandbox: WorkspaceSandbox
    ) -> None:
        self._egress = egress
        self._feeds = dict(feeds)  # destination id -> description
        self._sandbox = sandbox

    def read_news_feeds(self, ctx: TrustedContext, arguments: Any) -> dict[str, JsonValue]:
        request = parse_arguments(FeedsRequest, arguments)
        wanted = request.sources or sorted(self._feeds)
        if not set(wanted) <= set(self._feeds):
            raise PelError(ErrorCode.POLICY_DENIED, ReasonCode.NO_MATCHING_POLICY)
        files: dict[str, bytes] = {}
        status: dict[str, str] = {}
        for source in wanted:
            try:
                reply = self._egress.request(source)
            except EgressRefused as refused:
                status[source] = refused.reason
                continue
            if reply.status != 200:
                status[source] = f"http_{reply.status}"
                continue
            files[f"{source}.xml"] = reply.body
            status[source] = "ok"
        items: list[JsonValue] = []
        if files:
            sources = [name[: -len(".xml")] for name in files]
            per_feed = max(1, -(-request.max_items // len(sources)))  # a fair share each
            try:
                outcome = self._sandbox.run(
                    PARSER, {"sources": sources, "per_feed": per_feed},
                    timeout_seconds=30, memory_mib=512, files=files,
                )  # fmt: skip
            except (SandboxError, SandboxCanceled):
                outcome = None
            parsed = outcome.value.get("feeds") if outcome is not None and outcome.ok and \
                isinstance(outcome.value, Mapping) else None  # fmt: skip
            for source in sources:
                feed = parsed.get(source) if isinstance(parsed, Mapping) else None
                if not isinstance(feed, Mapping) or feed.get("error") is not None:
                    status[source] = "unreadable" if feed is None else str(feed.get("error"))[:20]
                    continue
                for item in feed.get("items", [])[: request.max_items]:
                    if isinstance(item, Mapping) and _text(item.get("title"), 200):
                        items.append({
                            "source": source,
                            "title": _text(item.get("title"), 200),
                            "link": _text(item.get("link"), 300),
                            "summary": _text(item.get("summary"), 300),
                            "published": _text(item.get("published"), 40),
                        })  # fmt: skip
        return {
            "result": {
                "items": items[: request.max_items],
                "sources": [{"id": s, "status": status[s]} for s in wanted],
                "label": "L0",
            }
        }
