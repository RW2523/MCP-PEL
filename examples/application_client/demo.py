"""A guided tour of the application API with a real sign-in and synthetic data only.

    python examples/application_client/demo.py            # on the Spark, see README.md

Every step prints what it did; nothing prints a token. Steps that need a scope or a tool this
application or person does not have say so and are skipped: that is the API working as intended.
"""

from __future__ import annotations

import argparse
import secrets
import sys
import webbrowser

from pel_client import Client, Refused, Session, SignInRequired

NOTE = b"Synthetic note. The blue crate holds 12 lamps. The red crate holds 30 cables.\n"


def step(title: str) -> None:
    print(f"\n== {title}", flush=True)


def discovery(client: Client) -> set[str]:
    step("Capability discovery")
    tools = client.tools()
    groups = sorted({t["group"] for t in tools.values()})
    print(f"{len(tools)} tools in {len(groups)} groups: {', '.join(groups)}")
    step("Model discovery")
    for model in client.models():
        print(f"- {model['id']} on {model['application']} ({model['kind']})")
    return set(tools)


def conversation(client: Client) -> None:
    step("Conversation: start, ask, continue")
    chat = client.start_conversation("Synthetic sample-app conversation")
    try:
        for text in (
            "Synthetic question: how many lamps are in the blue crate?",
            "And in one word, which colour was it?",
        ):
            answer = client.say(chat, text)
            said = str(answer.get("result", {}).get("text", answer.get("error_code", "")))
            print(f"- asked: {text}\n  {answer['state']}: {len(said)} characters of answer")
        shown = client.request("GET", f"conversations/{chat}")
        print(
            f"The conversation holds {len(shown['messages'])} messages; the person's workspace "
            "shows the same one."
        )
    finally:
        client.request("DELETE", f"conversations/{chat}")
        print("Conversation deleted.")


def files(client: Client, tools: set[str], models: bool) -> None:
    step("Files and documents")
    artifact = client.upload(NOTE, "text/plain")
    try:
        mine = client.request("GET", "artifacts")["artifacts"]
        entry = next(a for a in mine if a["artifact_id"] == artifact)
        print(
            f"Stored a note ({entry['size_bytes']} bytes, label {entry['label']}). The API lists "
            "details only; contents open in the managed viewer."
        )
        if models and "index_document" in tools:
            job = client.call("index_document", {"artifact_id": artifact, "wait_seconds": 0})
            done = client.wait(lambda: client.job(job["job_id"]))
            print(f"Indexed it as a searchable document: {done['state']}")
            result = client.result(job["job_id"])["result"]
            print(f"{len(client.request('GET', 'documents')['documents'])} document(s) visible.")
            client.call("delete_document", {"document_id": result["document_id"]})
            print("Document deleted.")
    finally:
        client.request("DELETE", f"artifacts/{artifact}")
        print("Note deleted.")


def jobs(client: Client, tools: set[str], models: bool) -> None:
    step("Jobs: submit, repeat safely, follow, result, cancel")
    if "submit_mock_task" in tools:
        name, quick = "submit_mock_task", {"duration_ms": 200, "value": secrets.randbelow(10**6)}
        slow = {"duration_ms": 60000, "value": secrets.randbelow(10**6)}
    elif models and "generate_text" in tools:
        name, quick = "generate_text", {"prompt": "Synthetic: say hello.", "wait_seconds": 0}
        slow = {"prompt": "Synthetic: write a long story.", "max_tokens": 2048, "wait_seconds": 0}
    else:
        print("No job tool is available to this application.")
        return
    key = secrets.token_urlsafe(16)
    first = client.call(name, quick, key=key)
    again = client.call(name, quick, key=key)
    print(
        f"{name}: {first['job_id'][:12]}... sent twice with one key, "
        f"{'one job' if again['job_id'] == first['job_id'] else 'TWO JOBS'}"
    )
    done = client.wait(lambda: client.job(first["job_id"]))
    print(
        f"State {done['state']}; result fields: "
        f"{', '.join(sorted(client.result(first['job_id'])['result']))}"
    )
    stopped = client.call(name, slow)
    client.cancel(stopped["job_id"])
    print(f"Another one, canceled: {client.wait(lambda: client.job(stopped['job_id']))['state']}")


def feeds(client: Client, cursor: str) -> None:
    step("Events and notifications since the start")
    events, after = client.follow("events", cursor)
    for event in events[-5:]:
        print(f"- {event['at']} {event['kind']} {event.get('tool', '')}: {event['state']}")
    print(f"{len(events)} event(s); asking again gives {len(client.follow('events', after)[0])}.")
    notices, _ = client.follow("notifications", cursor)
    print(f"{len(notices)} notification(s)" + (f": {notices[-1]['text']!r}" if notices else ""))


def denied(client: Client) -> None:
    step("Permission denial")
    for what, method, path, body in (
        ("a tool outside this application's scopes", "POST", "tools/run_workflow", {}),
        ("someone else's (or no) job", "GET", "jobs/job-" + "0" * 32, None),
        ("a tool that does not exist", "POST", "tools/open_a_shell", {}),
    ):
        try:
            client.request(method, path, body)
            print(f"- {what}: ALLOWED (unexpected)")
        except Refused as refusal:
            print(f"- {what}: {refusal}")


def revoked(client: Client, client_id: str) -> None:
    step("Revoked access")
    print(
        f"The owner now runs: uv run pelctl revoke-app {client_id}\nPress Enter when done.",
        flush=True,
    )
    sys.stdin.readline()
    try:
        client.tools()
        print("Still allowed (the application was not revoked).")
    except SignInRequired as refusal:
        print(f"The very next request is refused: {refusal}")
        print(f"Signed in: {client.session.signed_in}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api", default="http://127.0.0.1:8765/api/v1")
    parser.add_argument("--issuer", required=True, help="the realm's public address")
    parser.add_argument(
        "--back-channel",
        default="http://127.0.0.1:18080/realms/mcp-pel",
        help="the realm's address for token requests (default: on the Spark)",
    )
    parser.add_argument("--client-id", default="pel-app-sample")
    parser.add_argument("--port", type=int, default=8912, help="the registered redirect port")
    parser.add_argument(
        "--print-url",
        action="store_true",
        help="print the sign-in address instead of opening a browser",
    )
    parser.add_argument(
        "--no-models",
        action="store_true",
        help="skip every step that runs a model (and so the GPU)",
    )
    parser.add_argument(
        "--revocation",
        action="store_true",
        help="end by waiting for the owner to revoke this application",
    )
    options = parser.parse_args()

    session = Session(options.issuer, options.client_id, options.port, options.back_channel)
    client = Client(options.api, session)
    step("Sign-in")

    def show(url: str) -> None:
        print(f"Open: {url}" if options.print_url else "Waiting for your browser...", flush=True)
        if not options.print_url:
            webbrowser.open(url)

    session.sign_in(show)
    print(f"Signed in through {options.client_id}. In memory only: {session!r}")
    try:
        _, cursor = client.follow("events")
        tools = discovery(client)
        if options.no_models:
            print("\n(Skipping the conversation: it runs a model.)")
        else:
            conversation(client)
        files(client, tools, not options.no_models)
        jobs(client, tools, not options.no_models)
        feeds(client, cursor)
        denied(client)
        if options.revocation:
            revoked(client, options.client_id)
    finally:
        session.sign_out()
        step("Signed out")
        try:
            client.tools()
        except SignInRequired as refusal:
            print(f"Without a session: {refusal}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
