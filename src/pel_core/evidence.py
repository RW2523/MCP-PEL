"""Does a sentence state this relation? (ADR-0046)

The local model proposes triples. Two names occurring in the same text say nothing about how they
are related, so a proposal is kept only with *evidence*: one sentence of the text in which the
subject, the relation's own words and the object stand together in a form that states it. The
checks are deterministic, read the text only, and prefer dropping a true fact to keeping one the
text does not state:

* both names occur as whole words, and the relation's words stand between them (or, in a passive
  sentence, ``object ... by ... subject``);
* nobody else is named between the subject and the relation ("Maria works for Acme and Bob leads
  Bluefin" does not say that Maria leads Bluefin), and nothing but a list stands between the
  relation and the object when others are named there;
* the sentence asserts it: a condition, a question or a "may" states nothing;
* a denial ("does not", "no longer") is kept apart as a *denied* relation. It is never a fact; it
  is only used to point out a contradiction.

The word lists are English. In another language the relation's words must still be the text's own,
but a denial or a condition is not recognised (``docs/LIMITATIONS.md``).
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

MAX_EVIDENCE = 300
_TOKEN = re.compile(r"['\u2019]s\b|\w+(?:(?!['\u2019]s\b)[-'\u2019.,&/]\w+)*|[^\w\s]")
_PARAGRAPH = re.compile(r"\n\s*\n")
_SPACE = re.compile(r"\s+")
_TITLES = frozenset({"mr", "mrs", "ms", "dr", "prof", "st", "no", "vs", "e.g", "i.e"})
_NEGATIONS = frozenset({
    "not", "no", "never", "neither", "nor", "without", "cannot", "denied", "denies", "deny",
    "former", "formerly", "previously", "ex",
})  # fmt: skip
_UNCERTAIN = frozenset({
    "if", "whether", "may", "might", "could", "would", "should", "perhaps", "possibly",
    "allegedly", "reportedly", "rumoured", "rumored", "unless", "hypothetically", "proposed",
    "proposes", "plans", "planned", "hopes", "wants", "considers", "considering",
})  # fmt: skip
_CLAUSE = frozenset({
    ";", ":", "while", "but", "whereas", "although", "though", "because", "however", "who",
    "which", "whose", "where", "when", "before", "after", "since", "until",
})  # fmt: skip
_LIST = frozenset({",", "and", "or", "the", "a", "an", "&", "both", "'s", "\u2019s"})
_SMALL = frozenset({
    "a", "an", "and", "as", "at", "be", "by", "for", "from", "has", "have", "in", "is", "of",
    "on", "the", "to", "with",
})  # fmt: skip
"""Words too common to be evidence on their own."""
_IRREGULAR = {
    "led": "lead", "paid": "pay", "made": "make", "held": "hold", "bought": "buy", "sold": "sell",
    "ran": "run", "running": "run", "built": "build", "wrote": "write", "written": "write",
    "is": "be", "are": "be", "was": "be", "were": "be", "has": "have", "had": "have",
    "taught": "teach", "won": "win", "gave": "give", "given": "give", "took": "take",
    "taken": "take", "began": "begin", "begun": "begin", "founded": "found", "met": "meet",
    "left": "leave", "sent": "send", "spent": "spend", "owes": "owe", "goes": "go",
}  # fmt: skip
_MAX_GAP = 8
"""Tokens allowed between a name and the relation's words."""


@dataclass(frozen=True)
class Evidence:
    sentence: str
    denied: bool


@dataclass(frozen=True)
class _Sentence:
    text: str
    tokens: tuple[str, ...]
    folded: tuple[str, ...]


def stem(word: str) -> str:
    """A crude English stem: enough to match "works", "worked" and "working"."""
    w = word.casefold()
    if w in _IRREGULAR:
        return _IRREGULAR[w]
    for ending in ("ing", "ied", "ies", "ed", "es", "s"):
        if w.endswith(ending) and len(w) - len(ending) >= 3 and not w.endswith("ss"):
            base = w[: -len(ending)]
            if ending in ("ied", "ies"):
                return base + "y"
            if len(base) > 3 and base[-1] == base[-2] and base[-1] not in "ls":
                base = base[:-1]
            return base.removesuffix("e")
    return w.removesuffix("e") if len(w) > 4 else w


def _tokens(text: str) -> tuple[str, ...]:
    return tuple(_TOKEN.findall(text))


def sentences(chunk: str) -> Iterator[_Sentence]:
    """The chunk's sentences. A full stop ends one unless it follows a title or a single letter,
    or the text goes on in lower case ("Acme Corp. is located")."""
    for paragraph in _PARAGRAPH.split(unicodedata.normalize("NFKC", chunk)):
        flat = _SPACE.sub(" ", paragraph).strip()
        start = 0
        for match in re.finditer(r"[.!?]+(?=\s|$)", flat):
            before = re.search(r"([\w.]+)$", flat[start : match.start()])
            word = before[1].casefold() if before else ""
            after = flat[match.end() :].lstrip()
            goes_on = bool(after) and after[0].islower()
            if match[0] == "." and (word in _TITLES or len(word) == 1 or goes_on):
                continue
            yield _sentence(flat[start : match.end()])
            start = match.end()
        if flat[start:].strip():
            yield _sentence(flat[start:])


def _sentence(text: str) -> _Sentence:
    text = text.strip()
    tokens = _tokens(text)
    return _Sentence(text, tokens, tuple(t.casefold() for t in tokens))


def _occurrences(folded: Sequence[str], name: Sequence[str]) -> list[tuple[int, int]]:
    size = len(name)
    return [(i, i + size) for i in range(len(folded) - size + 1)
            if tuple(folded[i : i + size]) == tuple(name)]  # fmt: skip


def _is_name(token: str) -> bool:
    return token[:1].isupper() or token[:1].isdigit()


def _between(s: _Sentence, start: int, end: int, stems: Sequence[str],
             small_ok: bool) -> tuple[int, int] | None:  # fmt: skip
    """Where the relation's words stand, in order, between two names (first and last token)."""
    first, last, at = -1, -1, start
    for wanted in stems:
        found = next((i for i in range(at, end) if stem(s.folded[i]) == wanted), None)
        if found is None:
            return None
        first = found if first < 0 else first
        last, at = found, found + 1
    if last - first > len(stems) + 3 and not small_ok:
        return None  # the words are scattered, not one phrase
    return first, last


def _names(tokens: Sequence[str]) -> bool:
    return any(_is_name(t) for t in tokens)


def _fits(s: _Sentence, left: tuple[int, int], right: tuple[int, int],
          place: tuple[int, int]) -> bool:  # fmt: skip
    before, after = s.tokens[left[1] : place[0]], s.tokens[place[1] + 1 : right[0]]
    if len(before) > _MAX_GAP or len(after) > _MAX_GAP or _names(before):
        return False
    folded = [t.casefold() for t in (*before, *after)]
    if any(t in _CLAUSE for t in folded):
        return False
    if _names(after):  # others are named: only a list may stand in between
        return all(_is_name(t) or t.casefold() in _LIST for t in after)
    return True


def _asserted(s: _Sentence, left: tuple[int, int], right: tuple[int, int],
              predicate: Sequence[str]) -> bool | None:  # fmt: skip
    """True: stated. False: denied. None: neither (a condition, a question, a possibility)."""
    if s.text.rstrip().endswith("?"):
        return None
    own = set(predicate)
    opening = [t for t in s.folded[: left[0]] if t not in own]
    inside = [t for t in s.folded[left[1] : right[0]] if t not in own]
    if any(t in _UNCERTAIN for t in inside) or any(
        t in ("if", "whether", "unless", "perhaps", "possibly", "allegedly", "reportedly")
        for t in opening
    ):
        return None
    lead = opening[-4:]
    return not any(t in _NEGATIONS or t.endswith(("n't", "n\u2019t")) for t in (*inside, *lead))


def find_evidence(chunk: str, subject: str, predicate: str, obj: str) -> Evidence | None:
    """The first sentence of ``chunk`` that states (or, failing that, denies) the relation."""
    s_name = tuple(t.casefold() for t in _tokens(unicodedata.normalize("NFKC", subject)))
    o_name = tuple(t.casefold() for t in _tokens(unicodedata.normalize("NFKC", obj)))
    words = predicate.split()
    telling = [w for w in words if w not in _SMALL]
    stems = [stem(w) for w in (telling or words)]
    if not s_name or not o_name or not stems:
        return None
    denied: Evidence | None = None
    for s in sentences(chunk):
        subjects, objects = _occurrences(s.folded, s_name), _occurrences(s.folded, o_name)
        for a in subjects:
            for b in objects:
                verdict = _stated(s, a, b, stems, telling, words)
                if verdict is None:
                    continue
                quote = Evidence(s.text[:MAX_EVIDENCE], denied=not verdict)
                if verdict:
                    return quote
                denied = denied or quote
    return denied


def _stated(s: _Sentence, subject: tuple[int, int], obj: tuple[int, int], stems: Sequence[str],
            telling: Sequence[str], words: Sequence[str]) -> bool | None:  # fmt: skip
    if subject[1] <= obj[0]:
        left, right = subject, obj
    elif obj[1] <= subject[0]:
        left, right = obj, subject  # only a passive sentence states it this way round
    else:
        return None
    place = _between(s, left[1], right[0], stems, small_ok=not telling)
    if place is None or not _fits(s, left, right, place):
        return None
    passive = "by" in s.folded[place[1] + 1 : right[0]] and "by" not in words
    if passive is (left == subject):
        return None  # "Acme is led by Maria" does not say that Acme leads Maria
    return _asserted(s, left, right, words)
