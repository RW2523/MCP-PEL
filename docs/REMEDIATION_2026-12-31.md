# Remediation of the code review of 2026-12-31

A full read of the code at `bd6dcab` found defects that the tests had not caught. Each one below was
first reproduced by a test that **fails on `bd6dcab`** and passes now. "Fixed" means that a test ran;
nothing here was closed by reading code alone. Nothing here ran on the GPU: see "Not verified".

New test files: `tests/unit/test_r3_*.py`, `tests/services/test_r3_*.py`,
`tests/unit/test_viewer_documents.py`, `tests/services/test_viewer_documents.py`, and the browser tests
named in the table (`console/tests/workspace.spec.ts`, `roles.spec.ts`).

## Security

| # | What was wrong | Why it mattered | Fix | Parts | Test |
|---|---|---|---|---|---|
| S1 | Repeating a call (same idempotency key) returned a finished result without asking whether the grant, role or permission still held | A revoked person could still fetch an earlier result | Every finished result leaves through one check (`JobTools._released`): live grant, owner still valid, tool still permitted | `gateway/job_tools.py`, `gateway/app.py` | `test_r3_security` (unit and services): repeated call after the grant ended |
| S2 | "Less than 50 words", "above 1.5 million", "over 30 days" could be read as a pay threshold | The wrong question was answered and entered in the release ledger | A number is a threshold only when nothing else is possible; otherwise the comparison is not made | `planner/pcad.py` | `test_a_number_is_a_threshold_only_when_it_can_be_nothing_else` |
| S3 | The Workspace stored every picture as L2, whatever label the person chose | An L3 picture could be shown to a model | The chosen label is sent for every kind of file | `workspace/knowledge.tsx` | browser: "a picture is stored under the label the person chose, L3 included" |
| S4 | A page that refreshes itself kept the session open for ever | The 15-minute idle sign-out never happened on an open tab | Automatic requests say so (`X-PEL-Background`) and do not count as activity | `web/session.py`, `web/signin.py`, both page clients | `test_automatic_requests_do_not_keep_an_idle_session_open`; browser: "what the page asks by itself says so" |
| S5 | "Signed out" was shown even when the Spark never answered | A person could leave a computer with a live session | The page clears at once and says "Sign-out not confirmed" until the Spark confirms it | the three pages | browser: "a sign-out the Spark did not confirm is said to be open" |
| S6 | The emergency stop waited for a model start, skipped jobs another transaction held, and its request could expire | Work went on after a stop | Its own thread; no expiry; it waits for the row locks; it stops an application that is still starting; it is repeated until every part succeeded | `system/commands.py`, `jobs/store.py`, `jobs/worker.py`, `adapters/lifecycle.py`, `emergency.py` | `test_the_stop_reaches_a_job_another_transaction_holds`, `test_a_stop_request_is_never_left_to_expire`, `test_the_stop_does_not_wait_for_housekeeping` |
| S7 | Private temporary folders of video, speech and private-application steps stayed on the disk after a crash, and a gateway without models never cleaned up | Private content stayed outside its store | Every work folder is on one list; the only running gateway cleans at start, with or without models | `sandbox/cleanup.py`, `gateway/app.py` | `test_every_scratch_root_in_the_code_is_cleaned_after_a_crash`, `test_a_gateway_without_models_also_removes_what_a_crash_left` |

## Reliability

| # | What was wrong | Fix | Parts | Test |
|---|---|---|---|---|
| L1 | Cancelling a job during a heat pause left ComfyUI rendering for nobody, without heat pauses | The program runs again at once so that it can be told to stop, and it is stopped if it still works for an ended job | `system/heat.py`, `jobs/video.py`, `jobs/images.py`, `adapters/comfyui.py`, `adapters/lifecycle.py` | `test_cancelling_during_a_heat_pause_…`, `test_a_program_still_working_for_an_ended_job_is_stopped` |
| L2 | One failed `docker pause` ended heat pacing for the rest of a video | A failed pause is undone and tried again, up to five times in a row | `system/heat.py` | `test_one_failed_pause_does_not_end_pacing` |
| L3 | Stopping a live session while its model loaded kept the model leased and the session open | Everything is undone however the session ends | `vision/live.py` | `test_a_session_that_ends_while_its_model_loads_…` |
| L4 | One failed database write left an application in a state it could not leave | Nothing starts unless its start is stored; later writes are kept and repeated in order | `adapters/lifecycle.py` | `test_nothing_starts_unless_…`, `test_a_missed_write_never_keeps_…`, `test_memory_that_could_not_be_released_…` |
| A1 | An approved action whose job died before it began could never run | A new job takes the place of one that never bound the approval; the action still happens at most once | `gateway/job_tools.py` and the four tools with approvals | `test_an_approved_action_whose_job_never_began_can_still_run_once` |
| A2 | Repeating a workflow with a standing approval was an internal error, and two callers could cancel each other's run | Binding an approval to the same job again is allowed and uses nothing | `approvals.py` | `test_binding_an_approval_to_the_same_job_again_is_not_another_use` |
| C1 | A reused result kept itself fresh for ever | Only a result that was computed inside the window is reused | `jobs/store.py` | `test_reusing_a_result_does_not_keep_it_fresh` |
| K1 | In K3s, images stopped working once the video files were installed | The K3s pod is images only, and no video is offered there | `adapters/comfyui.py`, `gateway/app.py`, `deploy/k3s/apps/comfyui.yaml` | `test_r3_k3s_images` |
| X1 | Excel sheets got the wrong names from ten sheets on, or after reordering | Names follow the workbook's own relations; a sheet that cannot be read is named as not read | `sandbox/document_extract.py` | `test_r3_workbook_sheets` |
| X2 | A long document in a non-Latin script could not be read at all (found while fixing the viewer) | The step's answer may be as large as the reviewed text limit needs | `jobs/analysis.py` | `test_r3_long_documents` |
| M1 | The calendar reader ignored event lengths, miscounted every-second-week repeats, dropped old daily events, ignored unknown time zones and cut its list silently: a meeting could be offered over another one | Lengths, weeks, old repeats and zones are followed; what cannot be followed is held as busy or makes the answer `calendar_complete: false` | `meetings.py`, `registry/egress_tools.py` | `test_r3_calendar` |
| P1 | The OpenAPI importer merged or renamed parameters without saying so | The application's own names are kept; a collision is refused by name | `sdk/openapi.py` | `test_r3_openapi_names` |
| Q1–Q3 | A used approval was listed as approved; a preview said that a private application's change needs no approval; an odd response made `verify_receipt` an internal error | Each now says what is true | `gateway/self_service_tools.py`, `gateway/preview_tools.py`, `receipts/signing.py` | `test_r3_reliability` |

## Screens

| # | What was wrong | Fix | Browser test |
|---|---|---|---|
| U1 | The workflow preview showed empty steps | Each step shows its tool, permission, approval and what stands in for it | "a workflow preview names each step…" |
| U2 | One lost answer took a running job off the screen | One shared follower tries again with pauses; a start is never repeated | "a job survives lost, busy and failing answers…" |
| U3 | Lists did not follow an upload, a deletion or a new file | Every list follows; a deleted start picture is deselected | "a new picture can start a video at once…" |
| U4 | Older messages of a conversation could not be reached | "Show older messages" | "older messages load above what is on the screen…" |
| U5 | The viewer listed PDF, Word and Excel files but could not open them | Shown as plain text read in a confined step; the original leaves only as a download | "a Word file is shown as text…" |

## Found by the full test run

| # | What was wrong | Fix | Test |
|---|---|---|---|
| T1 | A closed gateway went on with the rest of its housekeeping list and left a database connection open | Closing starts no further housekeeping, and waits up to 5 seconds for connections in use before closing them | `test_the_stop_does_not_wait_for_housekeeping`, `test_a_closing_gateway_waits_for_connections_still_in_use` |
| T2 | A document search planned by Auto without a number of results ended the whole question with an internal error | The argument is optional, as the tool says | `test_a_planned_search_without_a_number_of_results_still_answers` |
| T3 | With every feature on, the list of model backends was longer than its own schema allowed, so the gateway withheld it and the Models screen stayed empty | Room for 32 tools per backend, and a test that counts them | `test_the_list_of_backends_has_room_for_every_tool_that_uses_one` |
| T4 | A document deleted while its knowledge graph was being built still got a graph, so facts from it stayed in the database | The write locks the document's row and writes nothing when it is gone | `test_a_document_deleted_while_its_graph_is_built_gets_no_graph` |
| T5 | Before it was released: the new cards made the Knowledge screen ask for the same lists up to three times, so a few quick deletions met the request limit | Cards that ask for the same list at the same moment share one call; the limit is unchanged | "the Knowledge screen asks for each list once…" |
| T6 | Before it was released: a question with an unknown code was answered from passages that shared only its ordinary words, and the search by meaning was skipped | The word search counts only when the code or quotation is really in a passage; otherwise every way is used | `tests/unit/test_r3_retrieval.py` |

## Found on 2027-01-01, when the gateway was started again

| # | What was wrong | Fix | Test |
|---|---|---|---|
| V1 | The policy version was calculated from sets in the order Python held them, so every start of the gateway gave receipts and the audit record a new version although no rule had changed. No decision was affected; approvals bind to other digests | Sets are put in one fixed order before the digest (`contract_json`). Versions recorded before this keep their old names: the same rules appear under many | `test_stable_policy_version.py` (starts Python four times) |

## Not verified

- **No GPU was used** (the owner's cooling rule). L1, L2 and L3 were proved with stand-ins that behave
  like the programs, not with ComfyUI or the vision model. K1 was not run on a K3s cluster.
- A calendar repeat by month or year is still followed once only; the answer then says it is incomplete.
