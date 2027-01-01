"""The workspace's conversation, project and memory store (W2, ADR-0036).

Everything here belongs to one person: every read and write takes the owner (tenant and user) and
matches it in SQL, so one person's handle never finds another's row (it looks like none).

What is stored is only what the person typed: titles, project names, the text of their own
messages and memory items they saved. An assistant message stores **no content**, only the job
that answers it; ``ConversationManager`` fetches that content through the gateway each time. A
tool run from the chat (ADR-0060) also keeps the inputs the person confirmed, never its result.
"""

from __future__ import annotations

import json
import re
import threading
import uuid
from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any, Literal, Protocol

from sqlalchemy import Engine, text

from pel_core.clock import Clock, utc_now

Role = Literal["user", "assistant"]
Mode = Literal["auto", "text", "assistant"]
Tool = str
MAX_PROJECTS = 50
MAX_CONVERSATIONS = 500
MAX_MESSAGES = 400
"""Per conversation; a longer one is refused (start a new conversation)."""
MAX_MEMORY = 20
JOB_ID = re.compile(r"job-[0-9a-f]{32}")


@dataclass(frozen=True)
class Owner:
    tenant_id: str
    user_id: str


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Conversation:
    id: str
    title: str
    project_id: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True)
class Message:
    id: str
    conversation_id: str
    seq: int
    role: Role
    mode: Mode
    body: str | None
    job_id: str | None
    tool: Tool | None
    reply_to: str | None
    created_at: datetime
    arguments: dict[str, Any] | None = None
    """The inputs of a tool run from the chat; None for every other message."""


@dataclass(frozen=True)
class MemoryItem:
    id: str
    body: str
    created_at: datetime


class Full(Exception):
    """A per-person or per-conversation cap was reached."""


class ConversationStore(Protocol):
    def projects(self, owner: Owner) -> list[Project]: ...
    def create_project(self, owner: Owner, name: str) -> Project: ...
    def rename_project(self, owner: Owner, project_id: str, name: str) -> bool: ...
    def delete_project(self, owner: Owner, project_id: str) -> bool: ...

    def conversations(
        self, owner: Owner, *, project_id: str | None = None, search: str | None = None,
        limit: int = 100,
    ) -> list[Conversation]: ...  # fmt: skip
    def create_conversation(
        self, owner: Owner, title: str, project_id: str | None
    ) -> Conversation | None: ...
    def conversation(self, owner: Owner, conversation_id: str) -> Conversation | None: ...
    def update_conversation(
        self, owner: Owner, conversation_id: str, *, title: str | None = None,
        project_id: str | None = None, clear_project: bool = False,
    ) -> bool: ...  # fmt: skip
    def delete_conversation(self, owner: Owner, conversation_id: str) -> bool: ...
    def purge(self, owner: Owner, before: datetime) -> int: ...

    def messages(self, owner: Owner, conversation_id: str) -> list[Message]: ...
    def message(self, owner: Owner, message_id: str) -> Message | None: ...
    def add_user_message(
        self, owner: Owner, conversation_id: str, body: str, mode: Mode, client_key: str | None
    ) -> tuple[Message, bool] | None: ...
    def add_assistant_message(
        self, owner: Owner, conversation_id: str, reply_to: str, job_id: str, tool: Tool,
        mode: Mode,
    ) -> Message | None: ...  # fmt: skip
    def answer_to(self, owner: Owner, message_id: str) -> Message | None: ...
    def claim_run(
        self, owner: Owner, conversation_id: str, reply_to: str, tool: Tool,
        arguments: dict[str, Any], key: str | None,
    ) -> tuple[Message, bool] | None: ...  # fmt: skip
    def set_run_job(self, owner: Owner, message_id: str, job_id: str) -> bool: ...
    def remove_message(self, owner: Owner, message_id: str) -> bool: ...

    def memory(self, owner: Owner) -> list[MemoryItem]: ...
    def add_memory(self, owner: Owner, body: str) -> MemoryItem: ...
    def delete_memory(self, owner: Owner, memory_id: str) -> bool: ...


def _uuid(value: str) -> str | None:
    """A canonical UUID string, or None for anything else (so a bad id is simply not found)."""
    try:
        return str(uuid.UUID(value))
    except (ValueError, AttributeError, TypeError):
        return None


def _job(value: str) -> str | None:
    return value if JOB_ID.fullmatch(value or "") else None


def _like(search: str) -> str:
    escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# --- PostgreSQL ------------------------------------------------------------------------------


_LIST = text(
    """
    SELECT c.id, c.title, c.project_id, c.created_at, c.updated_at
    FROM pel.workspace_conversations c
    WHERE c.tenant_id = :t AND c.user_id = :u
      AND (CAST(:pid AS uuid) IS NULL OR c.project_id = CAST(:pid AS uuid))
      AND (CAST(:q AS text) IS NULL OR c.title ILIKE :q OR EXISTS (
            SELECT 1 FROM pel.workspace_messages m
            WHERE m.conversation_id = c.id AND m.role = 'user' AND m.body ILIKE :q))
    ORDER BY c.updated_at DESC, c.id
    LIMIT :limit
    """
)
_UPDATE = text(
    """
    UPDATE pel.workspace_conversations SET
        updated_at = :at,
        title = COALESCE(CAST(:title AS text), title),
        project_id = CASE WHEN CAST(:pid AS uuid) IS NOT NULL THEN CAST(:pid AS uuid)
                          WHEN :clear THEN NULL ELSE project_id END
    WHERE id = :id AND tenant_id = :t AND user_id = :u
    """
)
"""The two statements with optional parts, written out whole (no SQL is assembled at run time)."""


class PostgresConversations:
    def __init__(self, engine: Engine, clock: Clock = utc_now) -> None:
        self._engine = engine
        self._clock = clock

    @staticmethod
    def _p(owner: Owner, **extra: object) -> dict[str, object]:
        return {"t": owner.tenant_id, "u": owner.user_id, **extra}

    # projects

    def projects(self, owner: Owner) -> list[Project]:
        with self._engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, name, created_at, updated_at FROM pel.workspace_projects WHERE "
                "tenant_id = :t AND user_id = :u "
                "ORDER BY lower(name), id"), self._p(owner)).all()  # fmt: skip
        return [Project(str(r.id), r.name, r.created_at, r.updated_at) for r in rows]

    def create_project(self, owner: Owner, name: str) -> Project:
        now = self._clock()
        new = Project(str(uuid.uuid4()), name, now, now)
        with self._engine.begin() as db:
            count = db.execute(text(
                "SELECT count(*) FROM pel.workspace_projects WHERE tenant_id = :t AND user_id "
                "= :u"), self._p(owner)
            ).scalar_one()  # fmt: skip
            if count >= MAX_PROJECTS:
                raise Full
            db.execute(text(
                "INSERT INTO pel.workspace_projects (id, tenant_id, user_id, name, created_at, "
                "updated_at) VALUES (:id, :t, :u, :name, :at, :at)"),
                self._p(owner, id=new.id, name=name, at=now))  # fmt: skip
        return new

    def rename_project(self, owner: Owner, project_id: str, name: str) -> bool:
        pid = _uuid(project_id)
        if pid is None:
            return False
        with self._engine.begin() as db:
            done = db.execute(text(
                "UPDATE pel.workspace_projects SET name = :name, updated_at = :at "
                "WHERE id = :id AND tenant_id = :t AND user_id = :u"),
                self._p(owner, id=pid, name=name, at=self._clock()))  # fmt: skip
        return done.rowcount == 1

    def delete_project(self, owner: Owner, project_id: str) -> bool:
        """The project goes; its conversations stay, outside any project."""
        pid = _uuid(project_id)
        if pid is None:
            return False
        with self._engine.begin() as db:
            done = db.execute(text(
                "DELETE FROM pel.workspace_projects WHERE id = :id AND tenant_id = :t AND "
                "user_id = :u"),
                self._p(owner, id=pid))  # fmt: skip
        return done.rowcount == 1

    # conversations

    def conversations(
        self, owner: Owner, *, project_id: str | None = None, search: str | None = None,
        limit: int = 100,
    ) -> list[Conversation]:  # fmt: skip
        pid = None
        if project_id is not None:
            pid = _uuid(project_id)
            if pid is None:
                return []
        params = self._p(owner, limit=max(1, min(limit, 200)), pid=pid,
                         q=_like(search) if search else None)  # fmt: skip
        with self._engine.connect() as db:
            rows = db.execute(_LIST, params).all()
        return [_conversation(r) for r in rows]

    def create_conversation(
        self, owner: Owner, title: str, project_id: str | None
    ) -> Conversation | None:
        pid = None
        if project_id is not None:
            pid = _uuid(project_id)
            if pid is None:
                return None
        now = self._clock()
        new = Conversation(str(uuid.uuid4()), title, pid, now, now)
        with self._engine.begin() as db:
            if pid is not None and db.execute(text(
                "SELECT 1 FROM pel.workspace_projects WHERE id = :id AND tenant_id = :t AND "
                "user_id = :u"),
                self._p(owner, id=pid)).first() is None:  # fmt: skip
                return None
            count = db.execute(text(
                "SELECT count(*) FROM pel.workspace_conversations WHERE tenant_id = :t AND "
                "user_id = :u"), self._p(owner)
            ).scalar_one()  # fmt: skip
            if count >= MAX_CONVERSATIONS:
                raise Full
            db.execute(text(
                "INSERT INTO pel.workspace_conversations (id, tenant_id, user_id, project_id, "
                "title, created_at, updated_at) VALUES (:id, :t, :u, :pid, :title, :at, :at)"),
                self._p(owner, id=new.id, pid=pid, title=title, at=now))  # fmt: skip
        return new

    def conversation(self, owner: Owner, conversation_id: str) -> Conversation | None:
        cid = _uuid(conversation_id)
        if cid is None:
            return None
        with self._engine.connect() as db:
            row = db.execute(text(
                "SELECT id, title, project_id, created_at, updated_at "
                "FROM pel.workspace_conversations WHERE id = :id AND tenant_id = :t AND "
                "user_id = :u"),
                self._p(owner, id=cid)).first()  # fmt: skip
        return None if row is None else _conversation(row)

    def update_conversation(
        self, owner: Owner, conversation_id: str, *, title: str | None = None,
        project_id: str | None = None, clear_project: bool = False,
    ) -> bool:  # fmt: skip
        cid = _uuid(conversation_id)
        if cid is None:
            return False
        params = self._p(owner, id=cid, at=self._clock(), title=title, pid=None,
                         clear=clear_project)  # fmt: skip
        with self._engine.begin() as db:
            if project_id is not None:
                pid = _uuid(project_id)
                if pid is None or db.execute(text(
                    "SELECT 1 FROM pel.workspace_projects WHERE id = :pid AND tenant_id = :t "
                    "AND user_id = :u"), self._p(owner, pid=pid)).first() is None:  # fmt: skip
                    return False
                params["pid"] = pid
            done = db.execute(_UPDATE, params)
        return done.rowcount == 1

    def delete_conversation(self, owner: Owner, conversation_id: str) -> bool:
        cid = _uuid(conversation_id)
        if cid is None:
            return False
        with self._engine.begin() as db:
            done = db.execute(text(
                "DELETE FROM pel.workspace_conversations WHERE id = :id AND tenant_id = :t AND "
                "user_id = :u"),
                self._p(owner, id=cid))  # fmt: skip
        return done.rowcount == 1

    def purge(self, owner: Owner, before: datetime) -> int:
        with self._engine.begin() as db:
            done = db.execute(text(
                "DELETE FROM pel.workspace_conversations WHERE tenant_id = :t AND user_id = :u "
                "AND updated_at < :before"),
                self._p(owner, before=before))  # fmt: skip
        return int(done.rowcount or 0)

    # messages

    def messages(self, owner: Owner, conversation_id: str) -> list[Message]:
        cid = _uuid(conversation_id)
        if cid is None:
            return []
        with self._engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, conversation_id, seq, role, mode, body, job_id, tool, reply_to, "
                "created_at, arguments FROM pel.workspace_messages WHERE conversation_id = :c AND "
                "tenant_id = :t AND user_id = :u "
                "ORDER BY seq"), self._p(owner, c=cid)).all()  # fmt: skip
        return [_message(r) for r in rows]

    def message(self, owner: Owner, message_id: str) -> Message | None:
        mid = _uuid(message_id)
        if mid is None:
            return None
        with self._engine.connect() as db:
            row = db.execute(text(
                "SELECT id, conversation_id, seq, role, mode, body, job_id, tool, reply_to, "
                "created_at, arguments FROM pel.workspace_messages WHERE id = :id AND "
                "tenant_id = :t AND user_id = :u"),
                self._p(owner, id=mid)).first()  # fmt: skip
        return None if row is None else _message(row)

    def _next_seq(self, db: object, owner: Owner, cid: str) -> int | None:
        locked = db.execute(text(  # type: ignore[attr-defined]
            "SELECT 1 FROM pel.workspace_conversations WHERE id = :c AND tenant_id = :t AND "
            "user_id = :u FOR UPDATE"),
            self._p(owner, c=cid)).first()  # fmt: skip
        if locked is None:
            return None
        count = db.execute(text(  # type: ignore[attr-defined]
            "SELECT count(*) FROM pel.workspace_messages WHERE conversation_id = :c"), {"c": cid}
        ).scalar_one()  # fmt: skip
        if count >= MAX_MESSAGES:
            raise Full
        return int(db.execute(text(  # type: ignore[attr-defined]
            "SELECT COALESCE(max(seq) + 1, 0) FROM pel.workspace_messages "
            "WHERE conversation_id = :c"), {"c": cid}).scalar_one())  # fmt: skip

    def add_user_message(
        self, owner: Owner, conversation_id: str, body: str, mode: Mode, client_key: str | None
    ) -> tuple[Message, bool] | None:
        cid = _uuid(conversation_id)
        if cid is None:
            return None
        now = self._clock()
        with self._engine.begin() as db:
            if client_key is not None:
                row = db.execute(text(
                    "SELECT id, conversation_id, seq, role, mode, body, job_id, tool, reply_to, "
                    "created_at, arguments FROM pel.workspace_messages "
                    "WHERE conversation_id = :c AND client_key = :k AND tenant_id = :t AND "
                    "user_id = :u"),
                    self._p(owner, c=cid, k=client_key)).first()  # fmt: skip
                if row is not None:
                    return _message(row), False
            seq = self._next_seq(db, owner, cid)
            if seq is None:
                return None
            new = Message(str(uuid.uuid4()), cid, seq, "user", mode, body, None, None, None, now)
            db.execute(text(
                "INSERT INTO pel.workspace_messages (id, conversation_id, tenant_id, user_id, seq, "
                "role, mode, body, client_key, created_at) VALUES (:id, :c, :t, :u, :seq, 'user', "
                ":mode, :body, :k, :at)"),
                self._p(owner, id=new.id, c=cid, seq=seq, mode=mode, body=body, k=client_key,
                        at=now))  # fmt: skip
            db.execute(text(
                "UPDATE pel.workspace_conversations SET updated_at = :at WHERE id = :c AND "
                "tenant_id = :t AND user_id = :u"),
                self._p(owner, c=cid, at=now))  # fmt: skip
        return new, True

    def add_assistant_message(
        self, owner: Owner, conversation_id: str, reply_to: str, job_id: str, tool: Tool,
        mode: Mode,
    ) -> Message | None:  # fmt: skip
        cid, rid, jid = _uuid(conversation_id), _uuid(reply_to), _job(job_id)
        if cid is None or rid is None or jid is None:
            return None
        now = self._clock()
        with self._engine.begin() as db:
            if db.execute(text(
                "SELECT 1 FROM pel.workspace_messages WHERE id = :r AND conversation_id = :c "
                "AND role = 'user' AND tenant_id = :t AND user_id = :u"),
                self._p(owner, r=rid, c=cid)).first() is None:  # fmt: skip
                return None
            seq = self._next_seq(db, owner, cid)
            if seq is None:
                return None
            new = Message(str(uuid.uuid4()), cid, seq, "assistant", mode, None, jid, tool, rid,
                          now)  # fmt: skip
            db.execute(text(
                "INSERT INTO pel.workspace_messages (id, conversation_id, tenant_id, user_id, seq, "
                "role, mode, job_id, tool, reply_to, created_at) VALUES (:id, :c, :t, :u, :seq, "
                "'assistant', :mode, :j, :tool, :r, :at)"),
                self._p(owner, id=new.id, c=cid, seq=seq, mode=mode, j=jid, tool=tool, r=rid,
                        at=now))  # fmt: skip
        return new

    def answer_to(self, owner: Owner, message_id: str) -> Message | None:
        """The newest assistant message answering this person's message, if any."""
        mid = _uuid(message_id)
        if mid is None:
            return None
        with self._engine.connect() as db:
            row = db.execute(text(
                "SELECT id, conversation_id, seq, role, mode, body, job_id, tool, reply_to, "
                "created_at, arguments FROM pel.workspace_messages WHERE reply_to = :m AND "
                "tenant_id = :t AND user_id = :u "
                "ORDER BY seq DESC LIMIT 1"), self._p(owner, m=mid)).first()  # fmt: skip
        return None if row is None else _message(row)

    def claim_run(
        self, owner: Owner, conversation_id: str, reply_to: str, tool: Tool,
        arguments: dict[str, Any], key: str | None,
    ) -> tuple[Message, bool] | None:  # fmt: skip
        """The row of a tool run, written before the tool is called. With a ``key`` a second
        claim gives back the first row (False), so one proposal never runs twice."""
        cid, rid = _uuid(conversation_id), _uuid(reply_to)
        if cid is None or rid is None:
            return None
        now = self._clock()
        with self._engine.begin() as db:
            seq = self._next_seq(db, owner, cid)  # locks the conversation: claims queue up
            if seq is None or db.execute(text(
                "SELECT 1 FROM pel.workspace_messages WHERE id = :r AND conversation_id = :c "
                "AND role = 'user' AND tenant_id = :t AND user_id = :u"),
                self._p(owner, r=rid, c=cid)).first() is None:  # fmt: skip
                return None
            if key is not None:
                row = db.execute(text(
                    "SELECT id, conversation_id, seq, role, mode, body, job_id, tool, reply_to, "
                    "created_at, arguments FROM pel.workspace_messages "
                    "WHERE conversation_id = :c AND client_key = :k AND tenant_id = :t AND "
                    "user_id = :u"),
                    self._p(owner, c=cid, k=key)).first()  # fmt: skip
                if row is not None:
                    return _message(row), False
            new = Message(str(uuid.uuid4()), cid, seq, "assistant", "assistant", None, None, tool,
                          rid, now, arguments)  # fmt: skip
            db.execute(text(
                "INSERT INTO pel.workspace_messages (id, conversation_id, tenant_id, user_id, seq, "
                "role, mode, tool, arguments, reply_to, client_key, created_at) VALUES (:id, :c, "
                ":t, :u, :seq, 'assistant', 'assistant', :tool, CAST(:args AS jsonb), :r, :k, "
                ":at)"),
                self._p(owner, id=new.id, c=cid, seq=seq, tool=tool, args=json.dumps(arguments),
                        r=rid, k=key, at=now))  # fmt: skip
        return new, True

    def set_run_job(self, owner: Owner, message_id: str, job_id: str) -> bool:
        mid, jid = _uuid(message_id), _job(job_id)
        if mid is None or jid is None:
            return False
        with self._engine.begin() as db:
            done = db.execute(text(
                "UPDATE pel.workspace_messages SET job_id = :j WHERE id = :id AND tenant_id = :t "
                "AND user_id = :u AND role = 'assistant' AND job_id IS NULL"),
                self._p(owner, id=mid, j=jid))  # fmt: skip
        return done.rowcount == 1

    def remove_message(self, owner: Owner, message_id: str) -> bool:
        """Take back a message whose run was refused (and the rows that answer it)."""
        mid = _uuid(message_id)
        if mid is None:
            return False
        with self._engine.begin() as db:
            done = db.execute(text(
                "DELETE FROM pel.workspace_messages WHERE id = :id AND tenant_id = :t AND "
                "user_id = :u"),
                self._p(owner, id=mid))  # fmt: skip
        return done.rowcount == 1

    # memory

    def memory(self, owner: Owner) -> list[MemoryItem]:
        with self._engine.connect() as db:
            rows = db.execute(text(
                "SELECT id, body, created_at FROM pel.workspace_memory WHERE tenant_id = :t "
                "AND user_id = :u "
                "ORDER BY created_at, id"), self._p(owner)).all()  # fmt: skip
        return [MemoryItem(str(r.id), r.body, r.created_at) for r in rows]

    def add_memory(self, owner: Owner, body: str) -> MemoryItem:
        new = MemoryItem(str(uuid.uuid4()), body, self._clock())
        with self._engine.begin() as db:
            count = db.execute(text(
                "SELECT count(*) FROM pel.workspace_memory WHERE tenant_id = :t AND user_id = "
                ":u"), self._p(owner)
            ).scalar_one()  # fmt: skip
            if count >= MAX_MEMORY:
                raise Full
            db.execute(text(
                "INSERT INTO pel.workspace_memory (id, tenant_id, user_id, body, created_at) "
                "VALUES (:id, :t, :u, :body, :at)"),
                self._p(owner, id=new.id, body=body, at=new.created_at))  # fmt: skip
        return new

    def delete_memory(self, owner: Owner, memory_id: str) -> bool:
        mid = _uuid(memory_id)
        if mid is None:
            return False
        with self._engine.begin() as db:
            done = db.execute(text(
                "DELETE FROM pel.workspace_memory WHERE id = :id AND tenant_id = :t AND "
                "user_id = :u"),
                self._p(owner, id=mid))  # fmt: skip
        return done.rowcount == 1


def _conversation(r: object) -> Conversation:
    return Conversation(
        str(r.id), r.title, None if r.project_id is None else str(r.project_id),  # type: ignore[attr-defined]
        r.created_at, r.updated_at,  # type: ignore[attr-defined]
    )  # fmt: skip


def _message(r: object) -> Message:
    return Message(
        str(r.id), str(r.conversation_id), r.seq, r.role, r.mode, r.body,  # type: ignore[attr-defined]
        r.job_id, r.tool,  # type: ignore[attr-defined]
        None if r.reply_to is None else str(r.reply_to), r.created_at,  # type: ignore[attr-defined]
        r.arguments,  # type: ignore[attr-defined]
    )  # fmt: skip


# --- in memory (unit tests) --------------------------------------------------------------------


@dataclass
class MemoryConversations:
    """The same contract in memory, for unit tests."""

    clock: Clock = utc_now
    _projects: dict[str, tuple[Owner, Project]] = field(default_factory=dict)
    _conversations: dict[str, tuple[Owner, Conversation]] = field(default_factory=dict)
    _messages: dict[str, tuple[Owner, Message, str | None]] = field(default_factory=dict)
    _memory: dict[str, tuple[Owner, MemoryItem]] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def projects(self, owner: Owner) -> list[Project]:
        return sorted((p for o, p in self._projects.values() if o == owner),
                      key=lambda p: (p.name.lower(), p.id))  # fmt: skip

    def create_project(self, owner: Owner, name: str) -> Project:
        with self._lock:
            if len(self.projects(owner)) >= MAX_PROJECTS:
                raise Full
            now = self.clock()
            new = Project(str(uuid.uuid4()), name, now, now)
            self._projects[new.id] = (owner, new)
            return new

    def rename_project(self, owner: Owner, project_id: str, name: str) -> bool:
        found = self._projects.get(_uuid(project_id) or "")
        if found is None or found[0] != owner:
            return False
        self._projects[found[1].id] = (owner, replace(found[1], name=name, updated_at=self.clock()))
        return True

    def delete_project(self, owner: Owner, project_id: str) -> bool:
        found = self._projects.get(_uuid(project_id) or "")
        if found is None or found[0] != owner:
            return False
        del self._projects[found[1].id]
        for cid, (o, c) in list(self._conversations.items()):
            if c.project_id == found[1].id:
                self._conversations[cid] = (o, replace(c, project_id=None))
        return True

    def conversations(
        self, owner: Owner, *, project_id: str | None = None, search: str | None = None,
        limit: int = 100,
    ) -> list[Conversation]:  # fmt: skip
        found = [c for o, c in self._conversations.values() if o == owner]
        if project_id is not None:
            found = [c for c in found if c.project_id == _uuid(project_id)]
        if search:
            q = search.lower()
            said = {m.conversation_id for o, m, _ in self._messages.values()
                    if o == owner and m.role == "user" and q in (m.body or "").lower()}  # fmt: skip
            found = [c for c in found if q in c.title.lower() or c.id in said]
        found.sort(key=lambda c: (c.updated_at, c.id), reverse=True)
        return found[: max(1, min(limit, 200))]

    def create_conversation(
        self, owner: Owner, title: str, project_id: str | None
    ) -> Conversation | None:
        with self._lock:
            pid = None
            if project_id is not None:
                pid = _uuid(project_id)
                found = self._projects.get(pid or "")
                if found is None or found[0] != owner:
                    return None
            if sum(1 for o, _ in self._conversations.values() if o == owner) >= MAX_CONVERSATIONS:
                raise Full
            now = self.clock()
            new = Conversation(str(uuid.uuid4()), title, pid, now, now)
            self._conversations[new.id] = (owner, new)
            return new

    def conversation(self, owner: Owner, conversation_id: str) -> Conversation | None:
        found = self._conversations.get(_uuid(conversation_id) or "")
        return found[1] if found is not None and found[0] == owner else None

    def update_conversation(
        self, owner: Owner, conversation_id: str, *, title: str | None = None,
        project_id: str | None = None, clear_project: bool = False,
    ) -> bool:  # fmt: skip
        current = self.conversation(owner, conversation_id)
        if current is None:
            return False
        changed = replace(current, updated_at=self.clock())
        if title is not None:
            changed = replace(changed, title=title)
        if project_id is not None:
            found = self._projects.get(_uuid(project_id) or "")
            if found is None or found[0] != owner:
                return False
            changed = replace(changed, project_id=found[1].id)
        elif clear_project:
            changed = replace(changed, project_id=None)
        self._conversations[current.id] = (owner, changed)
        return True

    def delete_conversation(self, owner: Owner, conversation_id: str) -> bool:
        current = self.conversation(owner, conversation_id)
        if current is None:
            return False
        del self._conversations[current.id]
        for mid, (_, m, _) in list(self._messages.items()):
            if m.conversation_id == current.id:
                del self._messages[mid]
        return True

    def purge(self, owner: Owner, before: datetime) -> int:
        old = [
            c.id for o, c in self._conversations.values() if o == owner and c.updated_at < before
        ]
        for cid in old:
            self.delete_conversation(owner, cid)
        return len(old)

    def messages(self, owner: Owner, conversation_id: str) -> list[Message]:
        if self.conversation(owner, conversation_id) is None:
            return []
        cid = _uuid(conversation_id)
        mine = [m for o, m, _ in self._messages.values() if o == owner and m.conversation_id == cid]
        return sorted(mine, key=lambda m: m.seq)

    def message(self, owner: Owner, message_id: str) -> Message | None:
        found = self._messages.get(_uuid(message_id) or "")
        return found[1] if found is not None and found[0] == owner else None

    def _seq(self, owner: Owner, cid: str) -> int:
        existing = self.messages(owner, cid)
        if len(existing) >= MAX_MESSAGES:
            raise Full
        return existing[-1].seq + 1 if existing else 0

    def _touch(self, owner: Owner, cid: str) -> None:
        current = self.conversation(owner, cid)
        if current is not None:
            self._conversations[cid] = (owner, replace(current, updated_at=self.clock()))

    def add_user_message(
        self, owner: Owner, conversation_id: str, body: str, mode: Mode, client_key: str | None
    ) -> tuple[Message, bool] | None:
        with self._lock:
            current = self.conversation(owner, conversation_id)
            if current is None:
                return None
            if client_key is not None:
                for o, m, k in self._messages.values():
                    if o == owner and m.conversation_id == current.id and k == client_key:
                        return m, False
            new = Message(str(uuid.uuid4()), current.id, self._seq(owner, current.id), "user", mode,
                          body, None, None, None, self.clock())  # fmt: skip
            self._messages[new.id] = (owner, new, client_key)
            self._touch(owner, current.id)
            return new, True

    def add_assistant_message(
        self, owner: Owner, conversation_id: str, reply_to: str, job_id: str, tool: Tool,
        mode: Mode,
    ) -> Message | None:  # fmt: skip
        with self._lock:
            current = self.conversation(owner, conversation_id)
            asked = self.message(owner, reply_to)
            jid = _job(job_id)
            if (
                current is None
                or asked is None
                or asked.role != "user"
                or jid is None
                or (asked.conversation_id != current.id)
            ):
                return None
            new = Message(str(uuid.uuid4()), current.id, self._seq(owner, current.id),
                          "assistant", mode, None, jid, tool, asked.id, self.clock())  # fmt: skip
            self._messages[new.id] = (owner, new, None)
            return new

    def answer_to(self, owner: Owner, message_id: str) -> Message | None:
        mid = _uuid(message_id)
        answers = [m for o, m, _ in self._messages.values() if o == owner and m.reply_to == mid]
        return max(answers, key=lambda m: m.seq) if answers else None

    def claim_run(
        self, owner: Owner, conversation_id: str, reply_to: str, tool: Tool,
        arguments: dict[str, Any], key: str | None,
    ) -> tuple[Message, bool] | None:  # fmt: skip
        with self._lock:
            current, asked = (
                self.conversation(owner, conversation_id),
                self.message(owner, reply_to),
            )
            if current is None or asked is None or asked.role != "user":
                return None
            if asked.conversation_id != current.id:
                return None
            if key is not None:
                for o, m, k in self._messages.values():
                    if o == owner and m.conversation_id == current.id and k == key:
                        return m, False
            new = Message(str(uuid.uuid4()), current.id, self._seq(owner, current.id),
                          "assistant", "assistant", None, None, tool, asked.id, self.clock(),
                          dict(arguments))  # fmt: skip
            self._messages[new.id] = (owner, new, key)
            return new, True

    def set_run_job(self, owner: Owner, message_id: str, job_id: str) -> bool:
        found = self.message(owner, message_id)
        if found is None or found.job_id is not None or _job(job_id) is None:
            return False
        key = self._messages[found.id][2]
        self._messages[found.id] = (owner, replace(found, job_id=job_id), key)
        return True

    def remove_message(self, owner: Owner, message_id: str) -> bool:
        found = self.message(owner, message_id)
        if found is None:
            return False
        for mid, (_, m, _) in list(self._messages.items()):
            if mid == found.id or m.reply_to == found.id:
                del self._messages[mid]
        return True

    def memory(self, owner: Owner) -> list[MemoryItem]:
        return sorted((i for o, i in self._memory.values() if o == owner),
                      key=lambda i: (i.created_at, i.id))  # fmt: skip

    def add_memory(self, owner: Owner, body: str) -> MemoryItem:
        with self._lock:
            if len(self.memory(owner)) >= MAX_MEMORY:
                raise Full
            new = MemoryItem(str(uuid.uuid4()), body, self.clock())
            self._memory[new.id] = (owner, new)
            return new

    def delete_memory(self, owner: Owner, memory_id: str) -> bool:
        found = self._memory.get(_uuid(memory_id) or "")
        if found is None or found[0] != owner:
            return False
        del self._memory[found[1].id]
        return True
