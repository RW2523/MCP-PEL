"""The routes of the application API v1 (ADR-0045), as data.

One table, read by the server (``pel_core.api.app``) and by the documentation generator
(``pel_core.api.openapi``, ``tools/api_reference.py``), so what is served and what is documented
cannot drift apart.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from pel_core.schemas import Contract
from pel_core.workspace.chat import (
    ConversationChange,
    NewConversation,
    NewMessage,
    NewProject,
    Retry,
)


@dataclass(frozen=True)
class ToolRoute:
    """One resource route onto one tool: which path parameters and query parameters become
    which arguments, and whether the body is taken."""

    path: str
    method: str
    tool: str | Callable[[dict[str, Any]], str]
    path_args: Mapping[str, str] = field(default_factory=dict)
    query_args: tuple[str, ...] = ()
    body: bool = False
    tag: str = "Tools"
    tools: tuple[str, ...] = ()
    """Every tool a computed ``tool`` can choose (documentation)."""

    @property
    def reachable(self) -> tuple[str, ...]:
        return self.tools or ((self.tool,) if isinstance(self.tool, str) else ())


ROUTES = (
    ToolRoute("models", "GET", "list_models", tag="Models"),
    ToolRoute("inference-backends", "GET", "list_inference_backends", tag="Models"),
    ToolRoute("artifacts", "GET", "list_artifacts", tag="Private files"),
    ToolRoute("artifacts", "POST", "store_artifact", body=True, tag="Private files"),
    ToolRoute("artifacts/{artifact_id:str}", "DELETE", "delete_artifact",
              {"artifact_id": "artifact_id"}, tag="Private files"),
    ToolRoute("documents", "GET", "list_documents", tag="Knowledge"),
    ToolRoute("collections", "GET", "list_collections", tag="Knowledge"),
    ToolRoute("collections", "POST", "create_collection", body=True, tag="Knowledge"),
    ToolRoute("collections/{collection_id:str}", "PATCH", "update_collection",
              {"collection_id": "collection_id"}, body=True, tag="Knowledge"),
    ToolRoute("collections/{collection_id:str}", "DELETE", "delete_collection",
              {"collection_id": "collection_id"}, tag="Knowledge"),
    ToolRoute("summaries", "POST", "summarize_documents", body=True, tag="Knowledge"),
    ToolRoute("comparisons", "POST", "compare_documents", body=True, tag="Knowledge"),
    ToolRoute("jobs", "GET", "list_my_jobs", query_args=("state",), tag="Jobs"),
    ToolRoute("jobs/{job_id:str}", "GET", "get_job_status", {"job_id": "job_id"}, tag="Jobs"),
    ToolRoute("jobs/{job_id:str}/result", "GET", "get_job_result", {"job_id": "job_id"},
              tag="Jobs"),
    ToolRoute("jobs/{job_id:str}/cancel", "POST", "cancel_job", {"job_id": "job_id"}, tag="Jobs"),
    ToolRoute("graphs", "POST", "build_knowledge_graph", body=True, tag="Knowledge"),
    ToolRoute("graphs/query", "POST", "query_knowledge_graph", body=True, tag="Knowledge"),
    ToolRoute("graphs/answer", "POST", "answer_from_graph", body=True, tag="Knowledge"),
    ToolRoute("graphs/{document_id:str}", "DELETE", "delete_knowledge_graph",
              {"document_id": "document_id"}, tag="Knowledge"),
    ToolRoute("graphs/export", "POST", "export_knowledge_graph", body=True, tag="Knowledge"),
    ToolRoute("video-workflows", "GET", "list_video_workflows", tag="Video"),
    ToolRoute("video-jobs", "POST",
              lambda a: "generate_video_from_image" if "artifact_id" in a else "generate_video",
              body=True, tag="Video", tools=("generate_video", "generate_video_from_image")),
    ToolRoute("video-analyses", "POST", "analyze_video", body=True, tag="Video"),
    ToolRoute("video-parts", "POST", "process_video", body=True, tag="Video"),
    ToolRoute("private-apis", "GET", "list_private_apis", tag="Private applications"),
    ToolRoute("private-api-calls", "POST", "invoke_private_api", body=True,
              tag="Private applications"),
    ToolRoute("transcriptions", "POST", "transcribe_audio", body=True, tag="Speech"),
    ToolRoute("speech", "POST", "generate_audio", body=True, tag="Speech"),
    ToolRoute("approvals", "GET", "list_my_approvals", tag="Approvals and access"),
    ToolRoute("access-requests", "GET", "get_access_status", tag="Approvals and access"),
    ToolRoute("access-requests", "POST", "request_access", body=True, tag="Approvals and access"),
)  # fmt: skip
"""The resource routes of v1 (ADR-0045); ``POST tools/{name}`` reaches any other tool."""


READ, WRITE = "conversations:read", "conversations:write"


@dataclass(frozen=True)
class ChatRoute:
    """One conversation route: a handler of the workspace's ``ChatApi`` behind a scope."""

    path: str
    method: str
    scope: str
    handler: str
    summary: str
    answers: str
    """The response schema's name in the OpenAPI document."""
    status: int = 200
    request: type[Contract] | None = None
    query_args: tuple[str, ...] = ()
    idempotent_key: bool = False
    """``Idempotency-Key`` is taken as the message's ``client_key``; refused everywhere else."""


CHAT_ROUTES = (
    ChatRoute("conversations", "GET", READ, "list_conversations",
              "The person's conversations and projects, newest first.", "ConversationList",
              query_args=("q", "project")),
    ChatRoute("conversations", "POST", WRITE, "create_conversation", "Start a conversation.",
              "ConversationMade", 201, NewConversation),
    ChatRoute("conversations/{cid:str}", "GET", READ, "show_conversation",
              "One conversation with its newest messages; answers are fetched again under the "
              "live grant. `before` pages back by message number.", "Conversation",
              query_args=("before",)),
    ChatRoute("conversations/{cid:str}", "PATCH", WRITE, "change_conversation",
              "Rename a conversation or move it to a project.", "Changed", 200,
              ConversationChange),
    ChatRoute("conversations/{cid:str}", "DELETE", WRITE, "delete_conversation",
              "Delete a conversation and its messages.", "Deleted"),
    ChatRoute("conversations/{cid:str}/messages", "POST", WRITE, "send",
              "Send a message. It starts one job; poll `GET answers/{id}` for the answer.",
              "Sent", 201, NewMessage, idempotent_key=True),
    ChatRoute("answers/{mid:str}", "GET", READ, "answer",
              "One answer: its state and, once finished, its released result.", "Answer"),
    ChatRoute("answers/{mid:str}/cancel", "POST", WRITE, "cancel",
              "Stop the job behind an answer.", "Answer"),
    ChatRoute("messages/{mid:str}/retry", "POST", WRITE, "retry",
              "A new attempt at a message whose answer finished, failed or was canceled.",
              "Sent", 201, Retry),
    ChatRoute("projects", "GET", READ, "list_projects", "The person's projects.", "ProjectList"),
    ChatRoute("projects", "POST", WRITE, "create_project", "Create a project.", "Project", 201,
              NewProject),
    ChatRoute("projects/{pid:str}", "PATCH", WRITE, "rename_project", "Rename a project.",
              "Changed", 200, NewProject),
    ChatRoute("projects/{pid:str}", "DELETE", WRITE, "delete_project",
              "Delete a project; its conversations stay.", "Deleted"),
)  # fmt: skip


@dataclass(frozen=True)
class OwnRoute:
    """A route the API answers itself."""

    path: str
    method: str
    handler: str
    summary: str
    answers: str
    needs: str
    query_args: tuple[str, ...] = ()


OWN_ROUTES = (
    OwnRoute("capabilities", "GET", "capabilities",
             "The tools this person may use through this application, with their schemas.",
             "Capabilities", "none: the list itself is narrowed by the scopes"),
    OwnRoute("tools/{name:str}", "POST", "any_tool",
             "Call any visible tool by name; the body is its arguments, the answer its output "
             "(see `GET capabilities` for both schemas).", "ToolOutput",
             "the tool's own scope"),
    OwnRoute("events", "GET", "events",
             "Changes of the person's own jobs, approvals and access requests; content-free. "
             "Poll with the returned `next`.", "Events",
             "`self_service:read` for jobs and approvals, `access_requests:read` for access "
             "requests; a list outside the scopes gives no events", ("after",)),
    OwnRoute("notifications", "GET", "notifications",
             "Finished jobs, each with one fixed text. Poll with the returned `next`.",
             "Notifications", "`self_service:read`", ("after",)),
    OwnRoute("devices", "GET", "devices",
             "This application as registered, and the person's workspace sessions.", "Devices",
             "`self_service:read`"),
)  # fmt: skip
