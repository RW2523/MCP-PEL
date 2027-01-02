# Workspace user guide

The workspace is a private page on your own DGX Spark for chatting, asking your documents, making images
and running longer tasks. Everything runs on the Spark; no cloud model is used. To open it from a Mac or
a phone, see [CONNECTING.md](CONNECTING.md).

**Synthetic data only, for now.** Do not put real private information into it until the Spark's disk is
encrypted and an independent security review has been done.

You see only what your role and grants allow, so your screen may have fewer sections than this guide.

## Signing in

Press **Sign in** and use your MCP-PEL account. You are signed out after 15 minutes without use or 8 hours
at most, and when the gateway restarts. If your session ends, the page closes at once; your work is kept.

## Home

Whether the Spark is connected, how many of your jobs are running, how many tools you may use, and the
purpose of your current grant. A red notice means the owner has stopped all work (the emergency stop).

## Chat

1. **New conversation**, type, **Send**. A written answer appears while the model writes it. An answer from
   your organisation's data or documents appears when it is finished and checked.
2. **How to answer:**
   - *Assistant: picks one of your tools* (the normal choice). Type what you need, for example "show my files", "create a
     picture of a paper boat" or "what is the average salary in engineering?". See *Tools in the chat* below.
   - *Auto: MCP-PEL picks the tools.* For questions about data and documents. It sees only this message, not
     the earlier ones.
   - *Text model with this conversation.* For writing and discussing. It sees the conversation so far.
3. **Preview** says whether you may run it, whether it needs an approval and whether a model must start first.
   Nothing runs.
4. While it works you can cancel; afterwards you can retry.

The chat's model stays loaded, so answers start quickly. After a restart, a video or an *Auto* question it loads again,
which takes one to two minutes. You can close the
page: the job goes on, and the answer is there on any of your devices.

### Tools in the chat

The Assistant can use every tool that your role and grant allow, one for each message.

| What happens | When |
|---|---|
| It runs at once | the tool only reads, or makes something just for you, and the page knows all the inputs |
| A card waits for **Run** | the tool changes, deletes or starts something, or an input is missing. Nothing has run yet: check the inputs, change them, press *Run* or *Not now* |
| "Waits for the owner's approval" | the owner decides it with `pelctl` or in the console, never on this page |
| An ordinary answer in words | no tool fits |

The local model only suggests the tool, and it can be wrong: read the card before you press *Run*.

- **Tools** opens the list of all your tools. Pick one and fill in its form; no model takes part.
- **Attach a file** stores a file (L2: private) and names it in your message, so you can write "summarise this".
- **Execution** (right side, or under the chat on a small screen) shows the tool, its steps, sources and the receipt.
- Some answers are shown once and not stored. When you open the conversation later, *Run it again* asks for them anew.

Search, rename, delete and group conversations into **Projects**. Conversations are deleted after the number of
days shown under the list. If a grant or permission is withdrawn, answers that depended on it become
unavailable, also in old conversations.

**Saved notes** (Settings) are short facts about you, for example "I report in USD". They are used only if you
switch them on, and only for the text model.

## Studio

Make pictures, videos and sound files, and see your files. Each finished file shows on the page itself, and in the chat
inside the answer. To download it, open the managed viewer.

## Knowledge

The tabs show one part at a time; *All* shows everything on one page.

**Your files.** Upload text, PDF, Word, Excel, PowerPoint, PNG or JPEG (up to 4.4 MB) and pick a label. Files expire.
Their contents open in the managed viewer (a separate sign-in), never on this page.

**Read text** (a picture) and **Analyze** (a document) show what a file says. Scanned pages are read by a local
model, up to 10 per PDF, and marked so; pages left out are counted. A photo loses its place and device details
when it is stored.

**Make searchable** prepares a file for questions. **Ask your documents** then answers with numbered sources.
If a citation or a number cannot be traced to your documents, the answer is not shown; you see what was
found instead.

**Knowledge graph.** *Build graph* reads a document and keeps who-does-what facts. Each fact shows the
sentence that states it. Watch for these:

| You see | It means |
|---|---|
| *Possible contradictions* | Two texts disagree. Both sentences are shown; you decide |
| *Disputed* on an answer | Another of your documents contradicts a fact it uses |
| *Cut off* | There is more than shown. Look up one entity to narrow it down |
| *Outdated: rebuild to use it* | The graph is from before facts needed a sentence |
| *n proposed ... dropped* | Suggestions the text did not support. This is normal |

A graph can miss facts that a document says over several sentences or with "he" and "it".
*Save graph as file* makes a private file of your own graph. *Delete graph* removes only the graph: the document stays and
you can build the graph again.

**Collections.** Your own named groups of documents. Only you see them, and they share nothing. Use one to search,
summarise or compare a group together. Deleting a collection keeps its documents.

**Way of searching.** Normally leave it on *Choose the way of searching for me*. The answer says how it searched and why.

| Choice | Good for |
|---|---|
| By words | an invoice number, a code, an exact phrase |
| By meaning | a question in other words than the document uses |
| By the knowledge graph | who works for whom, which company owns what |
| All of them together | everything else |

**Summarise or compare.** Choose 1 to 8 documents for a summary, or 2 to 4 to compare. Each point shows the numbers of the
passages it comes from. Points that the passages do not support are left out, and the screen says how many. It also says
when only a part of a long document was read. Whether two documents *agree* is the model's opinion: read the passages.

## Structured output

Paste a text, name the fields you want (for example *vendor*, *total*, *paid*), and press **Fill the fields**. Look at the
answer as a form, a table or JSON. The Spark checks the shape of the answer, not whether the values are right: compare
them with your text. *Write the shape as JSON Schema* is for people who know that format.

**Create an image** and **Create a video** (480p) run for a while and store the result as a private file, which
opens in the viewer.

## Automation

- **Agents** work toward a goal in several steps, each within your permissions. The coding agent proposes a
  change; it is applied only after the owner approves exactly that change, as a local branch, never pushed.
- **Workflows** are reviewed step-by-step tasks. Some wait for an approval.
- **Browser tasks** run on a target the owner registered. The owner approves the start, and then every submission.
  You see each step and can stop it. Today the only target is **simulated**: no real computer is controlled.
- **Schedules** repeat a task. They stop when your grant ends.
- **Job history** shows your jobs from every device.
- **Approvals and access**: what is waiting for the owner, and *Ask for access* with a reason. Approvals are
  shown here but decided only by the owner, on the Spark.

## Live

Choose how often a picture is taken and for how long (at most 10 minutes), **Start session**, then **Open
camera**. The camera opens in the viewer, only when you press *Start camera* there. Pictures are used and
forgotten, never saved. A red mark with the time left shows on every page; it has a stop button. The camera
turns off when you leave the page. A camera session never uses the
microphone.

## Talking in a conversation

If the owner has switched voice on, a conversation has **Start voice** under the message box.

1. Choose how long the session may last (1 to 10 minutes) and a voice for the answers. Press **Start voice**.
2. Press **Talk**, speak, press **Done talking**. The microphone is on only between the two, at most 55 seconds.
3. Your words appear and are sent like a typed message. Untick **Send my words right away** to correct them first.
4. The answer is shown and read aloud. **Talk** interrupts it.

**Show my words while I talk** shows a first reading as you speak; it can still change, and your answer starts up to about
2 seconds later. **Say when a job finishes** speaks one fixed sentence when other work of yours is done.

The red **Voice** sign with the time left is on every screen; **Stop** there ends the session. It also ends after two
quiet minutes. The sound is never stored. The Spark can mishear names and numbers: read your words. Answers are
spoken in English.

Under **Knowledge** you can upload a recording (up to about 2 minutes 15 seconds) and press **Write down**, or let a text
be read into a private sound file, which plays in the managed viewer.

## Settings and Sessions

Theme, less motion, quality or speed for text, your notes, notifications and installing the page as an app.
A notification says only "A job finished", and only while a workspace page is open.

**Sessions** lists where you are signed in. Sign out any browser you do not recognise and tell the owner.

## When something is refused

| Message | What to do |
|---|---|
| You are not allowed to do that | Ask for access under Automation, or ask the owner |
| This needs the owner's approval first | Wait; it is listed under Approvals and access |
| Too many requests | Wait a few seconds |
| The server refused the request (resource_queued) | You have 8 unfinished jobs, or the queue is full. Wait or cancel one |
| The server refused the request (quota_exceeded) | Your file space is full. Delete some files |
| `overheated` on a job | The Spark was too hot and stopped the job to protect itself. Try later; tell the owner |
| The Spark cannot be reached | Check Tailscale on your device, then whether the gateway is running |

## Good to know

- Answers can be wrong. Citations show where a statement comes from; open them for anything that matters.
- Text read from scans and pictures is marked as read by a model and may contain mistakes.
- What an MCP host such as Claude Code receives can go to that host's own cloud model. The workspace sends
  nothing to one.
