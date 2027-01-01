// A first message handed from another screen to the chat, in this page's memory only.

import { api } from "./api";

let waiting = "";

/** Jobs that end in the conversation itself: their answer is shown and read there, not announced. */
export const IN_THE_CHAT = new Set(["ask", "generate_text", "generate_structured_output", "start_voice_session"]);

export function takeDraft(): string {
  const draft = waiting;
  waiting = "";
  return draft;
}

/** Start a conversation and open it, with ``draft`` ready in the message box. */
export async function openChat(draft = ""): Promise<void> {
  const made = await api.post<{ id: string }>("conversations", {});
  waiting = draft;
  window.location.hash = `#/chat/${made.id}`;
}
