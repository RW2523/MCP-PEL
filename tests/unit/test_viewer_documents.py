"""PDF, Word and Excel files in the managed viewer: their text, read in the confined step, for the
owner only; the file itself leaves only as a download. The policies are the real ones."""

from __future__ import annotations

import platform
import shutil
from dataclasses import dataclass, field
from typing import Any

import httpx2
import pytest
from starlette.responses import Response
from starlette.testclient import TestClient
from tests.doctools import docx, docx_with, pdf, xlsx

from pel_core.audit.log import AuditEvent
from pel_core.jobs.worker import Canceled, HandlerFailed
from pel_core.media import DOCX, PDF, PPTX, XLSX
from pel_core.policy import CedarPolicyEngine
from pel_core.policy.documents import PolicySet
from pel_core.sandbox.confine import landlock_abi
from pel_core.sandbox.scope import user_scopes_available
from pel_core.schemas import RecipientProfile, TrustedContext
from pel_core.viewer import app as viewer_app
from pel_core.viewer.app import MAX_READS, TEXT_LIMIT, Viewer

ART = "art-" + "1" * 32
OWNER = "user-analyst-1"
confined = pytest.mark.skipif(
    platform.machine() != "aarch64" or landlock_abi() < 6 or not user_scopes_available(),
    reason="confined steps run on Linux aarch64 with Landlock and user scopes only",
)
needs_poppler = pytest.mark.skipif(
    shutil.which("pdftotext") is None, reason="poppler's pdftotext is not installed"
)


@dataclass
class Record:
    media_type: str
    label: str = "L2"


@dataclass
class OneFile:
    """A store with one file, which only its owner can see."""

    media_type: str
    data: bytes

    def describe(self, ctx: TrustedContext, artifact_id: str) -> Record | None:
        mine = ctx.user_id == OWNER and artifact_id == ART
        return Record(self.media_type) if mine else None

    def read(self, ctx: TrustedContext, artifact_id: str) -> bytes | None:
        return self.data if self.describe(ctx, artifact_id) is not None else None


@dataclass
class Audit:
    events: list[AuditEvent] = field(default_factory=list)

    def record(self, event: AuditEvent) -> None:
        self.events.append(event)

    def seen(self) -> list[tuple[str | None, str, str | None]]:
        return [(e.user_id, e.outcome, e.reason and e.reason.value) for e in self.events]


@dataclass
class SignedIn:
    ctx: TrustedContext | None

    def identify(self, request: Any) -> tuple[Any, TrustedContext] | None:
        return None if self.ctx is None else (None, self.ctx)

    def guarded(self, *_: Any, **__: Any) -> Any:
        return lambda handler: handler

    async def login(self, request: Any) -> Response:
        return Response()

    callback = logout = login


class Shown:
    def __init__(self, viewer: Viewer, audit: Audit) -> None:
        self.viewer, self.audit = viewer, audit
        self.http = TestClient(viewer.app(["testserver"]))

    def get(self, query: str = "", artifact: str = ART) -> httpx2.Response:
        return self.http.get(f"/api/artifacts/{artifact}/content{query}")


@pytest.fixture
def shown(clock: Any, policies: PolicySet, context_fields: dict[str, Any]) -> Any:
    def make(media_type: str, data: bytes, *, signed_in: bool = True, **who: Any) -> Shown:
        ctx = TrustedContext(**{
            **context_fields, "recipient_profile": RecipientProfile.MANAGED_VIEWER, **who,
        })  # fmt: skip
        audit = Audit()
        viewer = Viewer(
            signin=SignedIn(ctx if signed_in else None),  # type: ignore[arg-type]
            policy=CedarPolicyEngine(policies, clock=clock),
            artifacts=OneFile(media_type, data),  # type: ignore[arg-type]
            audit=audit, clock=clock,
        )  # fmt: skip
        return Shown(viewer, audit)

    return make


def as_plain_text(response: httpx2.Response) -> None:
    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["content-security-policy"] == "default-src 'none'; sandbox"
    assert response.headers["cache-control"] == "no-store"


@confined
@needs_poppler
def test_a_pdf_is_shown_page_by_page(shown: Any) -> None:
    page = shown(PDF, pdf(["Travel policy", "", "Hotel limit 180 USD"]))
    answer = page.get()
    as_plain_text(answer)
    assert answer.text.splitlines() == [
        "PDF document, 3 pages", "",
        "--- Page 1 ---", "Travel policy", "",
        "--- Page 2 ---", "(No text on this page. It may be a scan or a picture.)", "",
        "--- Page 3 ---", "Hotel limit 180 USD",
    ]  # fmt: skip
    assert page.audit.seen() == [(OWNER, "allowed", None)]


@confined
def test_a_word_file_and_a_workbook_are_shown_as_text(shown: Any) -> None:
    hostile = "<script>alert(1)</script>"
    word = shown(DOCX, docx([("Travel policy", "Heading1"), (hostile, None)])).get()
    as_plain_text(word)
    assert word.text == f"Word document\n\nTravel policy\n{hostile}"  # as text, never run
    book = shown(XLSX, xlsx({"Budget": [["Hotel", "180"]], "Notes": [["Approved"]]})).get()
    as_plain_text(book)
    assert book.text.startswith("Excel workbook, 2 sheets\n\n# Budget\n")
    assert "Hotel\t180" in book.text
    assert book.text.index("# Budget") < book.text.index("# Notes") < book.text.index("Approved")


@confined
@pytest.mark.parametrize(
    ("media_type", "data"),
    [
        (DOCX, b"PK not a zip"),
        (XLSX, b"PK not a zip"),
        (PDF, b"MZ not a pdf"),
        (DOCX, docx_with('<!DOCTYPE d [<!ENTITY a "b">]><d>&a;</d>')),
    ],
)
def test_a_broken_file_is_said_to_be_unreadable_but_can_be_saved(
    shown: Any, media_type: str, data: bytes
) -> None:
    page = shown(media_type, data)
    answer = page.get()
    assert (answer.status_code, answer.json()) == (422, {"error": "unreadable"})
    assert page.audit.seen() == [(OWNER, "denied", "invalid_input")]
    assert page.get("?download=1").content == data


@pytest.mark.parametrize(
    ("media_type", "ending"), [(PDF, "pdf"), (DOCX, "docx"), (XLSX, "xlsx")]
)  # fmt: skip
def test_the_file_itself_leaves_only_as_an_attachment(
    shown: Any, media_type: str, ending: str
) -> None:
    page = shown(media_type, b"the original")
    page.viewer.documents = lambda _type, _data: "its text"
    assert page.get().text == "its text"
    saved = page.get("?download=1")
    assert saved.content == b"the original"
    assert saved.headers["content-type"] == media_type
    assert saved.headers["content-disposition"] == f'attachment; filename="{ART}.{ending}"'
    assert saved.headers["x-content-type-options"] == "nosniff"
    assert page.audit.seen() == [(OWNER, "allowed", None)] * 2


@pytest.mark.parametrize("query", ["", "?download=1"])
@pytest.mark.parametrize("media_type", [PDF, DOCX, XLSX])
def test_another_person_gets_the_same_answer_as_for_no_file(
    shown: Any, media_type: str, query: str
) -> None:
    page = shown(media_type, b"x", user_id="user-colleague")
    page.viewer.documents = lambda _type, _data: pytest.fail("someone else's file was read")
    theirs, nobodys = page.get(query), page.get(query, "art-" + "0" * 32)
    assert theirs.status_code == nobodys.status_code == 404
    assert theirs.json() == nobodys.json()
    assert page.audit.seen() == [("user-colleague", "denied", "explicit_deny")] * 2


def test_an_mcp_host_an_operator_and_a_signed_out_browser_get_nothing(shown: Any) -> None:
    host = shown(PDF, b"x", recipient_profile=RecipientProfile.EXTERNAL_SAFE)
    operator = shown(PDF, b"x", roles=frozenset({"pel_operator"}))
    nobody = shown(PDF, b"x", signed_in=False)
    for query in ("", "?download=1"):
        assert host.get(query).status_code == 403
        assert operator.get(query).status_code == 403
        assert nobody.get(query).status_code == 401


def test_one_more_reading_than_allowed_is_told_to_wait(shown: Any) -> None:
    page = shown(PDF, b"x")
    page.viewer.documents = lambda _type, _data: "text"
    for _ in range(MAX_READS):
        page.viewer.reads.acquire()
    assert (page.get().status_code, page.get().json()) == (503, {"error": "busy"})
    page.viewer.reads.release()
    assert page.get().status_code == 200
    assert page.get().status_code == 200  # each reading gives its place back


# --- what the reader is told when something is missing ------------------------------------------


def read_as(monkeypatch: pytest.MonkeyPatch, answers: list[Any]) -> list[int]:
    limits: list[int] = []

    def extract(media_type: str, data: bytes, *, max_chars: int, **_: Any) -> dict[str, Any]:
        limits.append(max_chars)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    monkeypatch.setattr(viewer_app, "extract_document", extract)
    return limits


def test_a_cut_is_named_with_the_pages_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    read_as(monkeypatch, [{"units": 4, "truncated": True, "textless": [2],
                           "pages": ["One", "", "Thr", ""]}])  # fmt: skip
    text = viewer_app.document_text(PDF, b"x")
    assert text is not None
    assert "Cut off: only the first 200,000 characters are shown." in text
    assert "--- Page 2 ---\n(No text on this page." in text
    assert text.endswith("--- Page 3 ---\nThr\n\nPages 4 to 4 are not shown.")


def test_a_cut_text_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    limits = read_as(monkeypatch, [{"text": "Zażółć", "truncated": True}])
    text = viewer_app.document_text(DOCX, b"x")
    assert limits == [TEXT_LIMIT]
    assert text is not None
    assert "only the first 200,000 characters" in text


@pytest.mark.parametrize("problem", [HandlerFailed("isolation_unavailable"), Canceled()])
def test_no_confined_step_means_no_text(
    monkeypatch: pytest.MonkeyPatch, problem: Exception
) -> None:
    limits = read_as(monkeypatch, [problem])
    assert viewer_app.document_text(PDF, b"x") is None
    assert len(limits) == 1


@confined
def test_a_text_in_another_script_still_fits(shown: Any) -> None:
    data = docx([("好" * 190_000, None)])
    answer = shown(DOCX, data).get()
    as_plain_text(answer)
    assert answer.text.count("好") == 190_000


def test_a_presentation_keeps_its_own_reader() -> None:
    assert PPTX not in viewer_app.DOCUMENTS
