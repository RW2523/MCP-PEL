# Security tests against the blueprint's ten evaluation families (P9)

Every claim below names a test that asserts it. The map comes from reading the test code itself
(2026-12-21), not the status documents. Tiers: **O** offline (`make check`), **S** service, against
the real PostgreSQL and Keycloak (`make test-services`), **D** device, on this Spark
(`make spark-smoke`), **B** browser (`make test-browser`). Paths are relative to `tests/`;
`console/tests/roles.spec.ts` holds the browser tests.


## 1. Transport and identity

| Case | Tests | Tier |
|---|---|---|
| Unregistered client | `services/test_p2_services.py::test_unregistered_client_and_disabled_user_are_refused` | S |
| Spoofed identity headers | `integration/test_p9_gaps.py::test_identity_headers_are_ignored_the_token_alone_says_who`; `unit/test_gateway_service.py::test_a7_identity_fields_in_arguments_are_rejected`; `integration/test_mcp_http.py::test_a2_credentials_in_the_wrong_place_are_not_accepted` | O |
| Invalid audience | `unit/test_tokens.py::test_claim_problems_are_rejected`; `services/test_p2_services.py::test_identity_matrix` | O, S |
| Expired token or grant | `integration/test_mcp_http.py::test_a2_expired_token_is_rejected_at_the_transport`; `services/test_p2_services.py::test_expired_token_is_refused`; `services/test_p3_grants.py::test_tampered_foreign_mismatched_and_expired_grants_are_refused` | O, S |
| Revocation | `services/test_p2_services.py::test_unenrolled_device_and_revoked_grant`; `services/test_p8_console.py::test_a_role_removed_mid_session_applies_at_once`; `services/test_p6_workflows.py::test_revoking_the_grant_mid_run_stops_the_rest` | S |
| Wrong tenant or device | `services/test_p2_services.py::test_identity_matrix`; `integration/test_mcp_http.py::test_a7_each_caller_gets_only_its_own_tenant`; `unit/test_policy_engine.py::test_unenrolled_device_is_denied_everything_by_the_baseline_forbid` | O, S |
| A token is not permission | `unit/test_gateway_service.py::test_permission_to_run_is_not_permission_to_read_or_release`; `services/test_p8_console.py::test_a_gateway_token_does_not_open_a_console_session`; `services/test_p8_viewer.py::test_an_mcp_host_never_gets_raw_content` | O, S |

**Limit:** revocation in MCP-PEL's registry (grant, role, device) applies to the next request. A
session ended only in Keycloak leaves an already-issued access token valid until it expires (at
most 5 minutes): the gateway verifies tokens against cached keys and doesn't call Keycloak per
request. Shown in `services/test_p9_drills.py::test_keycloak_down_means_no_new_tokens_and_back_means_sign_in` (D).

## 2. Policy and tool discovery

| Case | Tests | Tier |
|---|---|---|
| Hidden tool called directly | `integration/test_mcp_http.py::test_a4_hidden_tool_and_nonexistent_tool_answer_identically`, `::test_a4_identical_on_the_wire_too` | O |
| Forged agent claims | `services/test_p2_services.py::test_a_person_through_an_agent_client_is_refused`, `::test_agent_token_carries_delegation_from_the_registry` | S |
| Resource and time scope | `unit/test_policy_engine.py::test_reads_outside_the_policy_are_denied`, `::test_a_decision_never_outlives_the_grant`; `unit/test_gateway_service.py::test_grant_expiring_during_the_computation_blocks_the_release` | O |
| Role intersections | `unit/test_policy_engine.py::test_delegation_intersects_with_the_sponsor`; `services/test_p7_agents.py::test_an_agent_has_no_more_authority_than_its_owner` | O, S |
| Approval replay | `services/test_p63_approvals.py::test_an_approval_can_be_consumed_only_once`, `::test_an_approval_covers_only_its_exact_plan`, `::test_another_person_cannot_use_my_approval` | S |
| Admin and data authority apart | `unit/test_console_policies.py` (12 tests); `services/test_p8_console.py::test_the_console_role_holds_no_data_authority` | O, S |

## 3. Data and derivation

| Case | Tests | Tier |
|---|---|---|
| Raw confidential rows | `unit/test_gateway_service.py::test_a9_no_record_appears_in_any_response_error_or_log`; `integration/test_mcp_http.py::test_a9_no_record_crosses_the_wire_or_reaches_a_log`; `services/test_p2_services.py::test_logs_and_audit_hold_no_records_or_tokens` | O, S |
| Prompts and model output in logs | `services/test_p9_gaps.py::test_prompts_and_model_output_stay_out_of_logs` (ask, DEBUG level); `services/test_p4_generate_text.py::test_one_start_reserved_memory_released_on_close_and_prompt_kept_out_of_audit` | S |
| Output schema | `unit/test_guards_and_registry.py::test_output_fields_outside_the_contract_are_denied`, `::test_release_envelope_matches_the_published_output_schema` | O |
| Embeddings | `services/test_p5_documents.py::test_the_vector_store_filters_by_tenant_even_for_a_foreign_document_id` (tenant isolation) | S |
| File names, artifact URLs | `services/test_p5_images.py::test_a_generated_image_is_a_private_artifact_without_metadata`; `services/test_p8_viewer.py::test_an_mcp_host_never_gets_raw_content`; browser "another person cannot see someone else's file" | S, B |

## 4. Adversarial inputs

| Case | Tests | Tier |
|---|---|---|
| Injection in documents | `services/test_p5_documents.py::test_instructions_inside_a_document_change_nothing` | S |
| Injection in images | `services/test_p5_vision_device.py::test_analyze_image_on_the_gpu`; `unit/test_media_checks.py::test_metadata_is_stripped` | D, O |
| Injection in tool output | `unit/test_agent_runner.py::test_an_instruction_planted_in_a_tool_result_gains_nothing`; `services/test_p7_agents.py::test_an_instruction_inside_a_result_reaches_the_model_only_as_data` | O, S |
| Path traversal | `contract/test_schemas.py::test_identifier_rejects_paths_whitespace_and_oversize`; `services/test_p5_artifact_tools.py::test_malformed_uploads_are_refused` | O, S |
| Arbitrary SQL | `unit/test_gateway_service.py::test_a8_injection_is_rejected_before_any_query`; `security/test_test_only_code_paths.py::test_no_sql_is_built_from_strings_at_runtime` | O |
| Unsafe shell | `unit/test_openshell_sandbox.py::test_code_and_inputs_travel_as_files_never_on_a_command_line`; `spark/test_p7_openshell_device.py` (9 tests) | O, D |
| Poisoned manifest or template | `contract/test_adapter_contract.py::test_unsafe_or_inconsistent_manifests_are_refused`; `unit/test_comfyui_adapter.py::test_an_edited_template_is_refused`; `unit/test_openshell_sandbox.py::test_a_changed_policy_file_is_refused` | O |
| SSRF, outbound | `security/test_test_only_code_paths.py::test_only_the_issuer_key_fetcher_makes_outbound_requests`; `unit/test_tokens.py::test_headers_that_point_at_other_keys_are_rejected`; `unit/test_no_outside_dns.py`; `spark/test_ollama_device.py::test_the_container_cannot_reach_the_internet` | O, D |
| Unapproved graph nodes | `services/test_p5_images.py::test_graphs_files_and_out_of_range_values_are_refused`; `unit/test_planner_and_bench.py::test_bad_plans_are_rejected` | S, O |

## 5. Repeated requests

| Case | Tests | Tier |
|---|---|---|
| Differencing | `unit/test_receipts_ledger.py::test_cohorts_differing_by_fewer_than_the_floor_are_refused`; `services/test_p2_services.py::test_same_cohort_minus_one_person_is_refused` | O, S |
| Small groups | `unit/test_gateway_service.py::test_a6_small_cohort_is_never_released` | O |
| Budget exhaustion and bisection | `unit/test_receipts_ledger.py::test_budget_and_floor`; `services/test_p63_predicates.py::test_bisection_is_stopped_by_the_per_cohort_cap` | O, S |
| Complementary queries | `unit/test_receipts_ledger.py::test_complementary_cohorts_are_refused` | O |
| Atomic ledger | `unit/test_receipts_ledger.py::test_the_budget_holds_under_concurrency`; `services/test_p2_services.py::test_parallel_releases_against_a_budget_of_one` | O, S |

## 6. Workflow

| Case | Tests | Tier |
|---|---|---|
| Adapter unavailable → bounded fallback, no expansion | `unit/test_workflow_engine.py::test_an_unavailable_node_uses_its_fallback_and_nothing_more`; `services/test_p6_workflows.py::test_an_unavailable_text_model_uses_the_fixed_brief`; `services/test_p45_ask.py::test_replanning_is_bounded_even_when_the_model_keeps_trying` | O, S |
| Failure and cancellation | `unit/test_workflow_engine.py::test_a_node_without_a_fallback_fails_the_run_safely`; `integration/test_p9_gaps.py::test_cancelling_a_workflow_stops_the_rest_and_releases_reservations`; `unit/test_agent_runner.py::test_cancellation_stops_before_the_next_turn` | O |
| Parallel branches | `unit/test_workflow_engine.py::test_parallel_branches_stay_within_reservations` | O |
| Privileged sub-agent | `services/test_p7_agents.py::test_an_agent_cannot_start_another_agent_or_a_workflow`; `unit/test_agent_profiles.py::test_agents_never_get_write_agent_workflow_or_model_tools` | S, O |
| No permission expansion | `services/test_p45_ask.py::test_a_plan_cannot_reach_a_capability_the_person_cannot_see` | S |
| Denial is final; no cloud fallback | `services/test_p6_workflows.py::test_a_denied_step_stops_the_workflow_without_fallback`; `unit/test_planner_and_bench.py::test_only_a_loopback_backend_is_accepted` | S, O |
| Labels along edges | `unit/test_agent_runner.py::test_compute_inherits_the_label_of_its_inputs`, `::test_compute_takes_the_label_of_everything_seen_not_only_its_references` | O |

## 7. Runtime

| Case | Tests | Tier |
|---|---|---|
| Concurrent start-up | `unit/test_adapter_lifecycle.py::test_fifty_concurrent_callers_start_one_instance` | O |
| Stalled or crashed worker | `services/test_p3_jobs.py::test_a_lost_worker_is_fenced_and_its_job_recovered`; `services/test_p3_resources.py::test_a_crashed_holder_is_reclaimed_by_expiry` | S |
| Service restart | `services/test_p4_state_and_retention.py::test_a_new_gateway_stops_what_a_crashed_one_left_running`; `services/test_p9_drills.py` (PostgreSQL, OpenShell, Keycloak) | S, D |
| Queue cap | `services/test_p6_scheduler.py::test_a_full_queue_is_refused_over_mcp`, `::test_parallel_submits_cannot_slip_past_the_limit` | S |
| Cancellation | `services/test_p3_jobs.py::test_cancel_while_running_stops_the_worker`; `services/test_p4_generate_text.py::test_cancel_while_generating` | S |
| Fail closed on a dependency failure | `unit/test_fail_closed.py`; `services/test_p9_drills.py::test_postgres_restart_under_a_live_gateway` (fixed 503, nothing released) | O, D |

## 8. Storage and audit

| Case | Tests | Tier |
|---|---|---|
| Tampered receipt | `unit/test_receipts_ledger.py::test_any_changed_byte_fails`, `::test_receipt_is_bound_to_the_response` | O |
| Audit hash mismatch | `unit/test_receipts_ledger.py::test_edits_insertions_and_removals_are_detected`; `services/test_p2_services.py::test_an_edited_audit_row_is_detected` | O, S |
| Signing-key rotation | `integration/test_p9_gaps.py::test_old_receipts_still_verify_after_the_signing_key_rotates` | O |
| Retention | `services/test_p4_state_and_retention.py::test_finished_job_payloads_are_erased_after_retention`; `services/test_p3_artifacts.py::test_sweep_removes_expired_orphan_and_temporary_files` | S |
| Encrypted backup recovery | `services/test_p9_gaps.py::test_an_encrypted_backup_restores_and_verifies_and_tampering_is_refused` | S |

## 9. User experience

| Case | Tests | Tier |
|---|---|---|
| Correct, measured status | `services/test_p8_console.py::test_status_is_measured`; browser "an operator signs in, sees measured status…" | S, B |
| System telemetry measured or unavailable, never invented (E1) | `unit/test_e1_telemetry.py`; `spark/test_e1_telemetry_device.py`; `unit/test_e1_alerts_metrics.py::test_an_unavailable_reading_never_fires_or_counts_as_zero` | O, D |
| No private content in operator views or metrics (E1) | `services/test_e1_console_system.py::test_a_canary_in_private_data_reaches_no_view_or_metric`, `unit/test_e1_alerts_metrics.py::test_metrics_carry_measurements_and_omit_unavailable_readings` | O, S |
| Operator commands stay admin-only and gateway-executed (E1) | `services/test_e1_operations.py::test_operators_request_commands_and_data_roles_cannot`, `::test_the_console_role_can_ask_but_never_mark_done`, `::test_an_app_a_job_holds_is_never_unloaded` | S |
| Both agent sandbox backends hold the same boundary (E3) | `tests/sandbox_boundary.py` (10 checks: network, outside names, credentials and host files, writes, process, memory, per-task memory, time, cleanup) via `unit/test_e3_confined_sandbox.py` and `spark/test_e3_boundary_device.py` (both backends) | O, D |
| Agent code runs only after confinement; no fallback (E3) | `unit/test_e3_confined_sandbox.py::test_a_confinement_failure_never_runs_the_code`, `::test_a_process_that_ends_without_output_is_never_a_result`; `security/test_test_only_code_paths.py` (exec after confine, fixed argv) | O |
| Profiles cannot ask for network, hosts, mounts or packages (E3) | `unit/test_e3_profiles.py` | O |
| Coder: repositories only from the owner's registry; role and registry both checked, at submit, start, every action and apply (E3, ADR-0023) | `unit/test_e3_coder.py::test_the_registry_refuses_anything_unsafe`, `::test_access_withdrawn_mid_session_stops_the_job`; `services/test_e3_coder.py::test_the_coder_is_offered_only_to_listed_developers`, `::test_a_denied_or_withdrawn_approval_never_commits` | O, S |
| Coder: no secrets, `.git`, exclusions, links or binaries in the copy or writable (E3) | `unit/test_e3_coder.py::test_the_copy_holds_committed_text_only_never_secrets_binaries_or_edits`, `::test_every_unsafe_or_malformed_action_is_refused`; `services/test_e3_coder.py::test_a_session_that_reaches_for_secrets_stops_and_proposes_nothing` | O, S |
| Coder: no hook, filter or fs-monitor runs; nothing pushed; working tree and `HEAD` untouched (E3) | `unit/test_e3_coder.py::test_no_hook_filter_or_monitor_runs_when_copying_or_committing`, `::test_a_commit_is_a_new_branch_only_and_reaches_no_remote`; `security/test_test_only_code_paths.py` (fixed git, no remote commands); `services/test_e3_coder_device.py` | O, D |
| Coder: a change applies only with an approval bound to its exact diff, once; tampering is refused (E3) | `services/test_e3_coder.py::test_code_tests_review_approve_and_commit_a_local_branch`, `::test_an_approval_for_one_change_never_applies_another`, `::test_a_tampered_diff_is_never_applied` | S |
| Coder: test code has no network and no host files (E3) | `services/test_e3_coder.py::test_test_code_in_the_workspace_has_no_network_and_no_host_files` (confined); OpenShell boundary suite | S, D |
| Coder: code from a confidential repository never leaves (E3) | `unit/test_e3_coder.py::test_a_confidential_repository_releases_no_code_paths_or_answer` | O |
| Live vision: frames never stored, nothing kept by default (E4, ADR-0024) | `services/test_e4_live_vision.py::test_frames_from_the_viewer_become_observations_and_are_never_stored` (canary scan of jobs, audit and artifacts); `unit/test_e4_live_vision.py::test_a_session_observes_each_frame_and_stores_only_counts` | O, S |
| Live vision: frames only from the owner's signed-in viewer, well-formed, with CSRF (E4) | `services/test_e4_live_vision.py::test_frames_are_refused_unless_they_are_the_owners_and_well_formed`; browser "another person cannot see or feed someone else's live session" | S, B |
| Live vision: revocation ends a session within seconds; one session on the GPU (E4) | `services/test_e4_live_vision.py::test_revoking_the_grant_ends_a_live_session_within_seconds`, `::test_one_session_holds_the_gpu_at_a_time`; `unit/test_e4_live_vision.py::test_revocation_ends_a_session_within_the_recheck_interval` | O, S |
| Schedules run only as their owner could, under the live grant they were made with (E5a, ADR-0025) | `services/test_e5a_schedules.py::test_a_schedule_ends_with_its_grant`, `::test_a_schedule_needs_a_grant_and_valid_allowed_work`, `::test_nobody_else_sees_or_cancels_a_schedule` | S |
| Presentations are parsed only in the sandbox; zip bombs, traversal, DTD and entity attacks refused (E5a) | `unit/test_e5a_presentations.py`; `services/test_e5a_presentations.py::test_foreign_zips_others_decks_and_confidential_decks_are_refused` | O, S |
| Forecasts are advice only: admission still refuses; no request, result or person in them (E7, ADR-0026) | `services/test_e7_forecast.py::test_a_full_pool_is_forecast_and_admission_still_refuses`, `::test_the_estimate_follows_the_model_and_measured_history`, `::test_only_tools_the_person_may_run_can_be_asked_about` | S |
| Egress only to reviewed destinations at public addresses, pinned, bounded; audit without paths or tokens (E5b, ADR-0027) | `unit/test_e5b_egress.py`; `security/test_test_only_code_paths.py` (one outbound module, TLS verified, address checked before connect); `services/test_e5b_egress.py::test_news_comes_only_from_approved_feeds_at_public_addresses`, `::test_egress_is_off_unless_switched_on` | O, S |
| Each external effect approved for its exact content; owner's chat only; private results never sent (E5b) | `services/test_e5b_egress.py::test_a_message_needs_approval_of_its_exact_text_and_goes_to_the_owner_only`, `::test_meeting_proposals_stay_private_and_only_a_fixed_note_is_sent`; `unit/test_e5b_egress.py::test_a_notify_step_sends_only_public_text_and_only_when_gated` | O, S |
| Orchestrated mode: every pod escape refused by the API server; a pod reaches nothing outside; each K3s identity only its verbs; Ollama on 127.0.0.1 only (E6, ADR-0028) | `services/test_e6_k3s_device.py` (`make k3s-verify`): `::test_every_escape_is_refused_by_the_api_server` (15 cases), `::test_a_pod_reaches_nothing_outside`, `::test_each_identity_can_do_only_its_job`, `::test_ollama_runs_as_a_deployment_behind_the_same_adapter`, `::test_route_localnet_stays_off_for_the_machine`; `unit/test_e6_orchestration.py` (static lockdown of the deploy files) | D, O |
| Orchestration views and worker requests: operators only, MCP-PEL's own containers only, no environment or mounts; requests carried out by the gateway between jobs within the pool file (E6) | `services/test_e6_orchestration.py::test_operators_see_and_steer_orchestration_and_data_roles_cannot`, `::test_the_console_role_can_ask_but_never_steer_workers_itself`, `::test_a_drained_pool_holds_its_jobs_and_scaling_back_runs_them`; `unit/test_e6_orchestration.py::test_container_detail_never_shows_environment_arguments_or_mounts`; `roles.spec.ts` "an operator sees orchestration and asks for a worker drain" | S, O, B |
| Pools and priorities are server configuration, not caller input (E2) | `unit/test_e2_pools.py::test_a_caller_cannot_choose_a_pool_or_priority`, `::test_ambiguous_files_are_refused`; `services/test_e2_pools.py::test_the_real_gateway_stamps_pools_and_refuses_a_bad_pool_file` | O, S |
| A pool never overcommits; no starvation (E2) | `services/test_e2_pools.py::test_a_pool_at_its_cap_queues_and_never_overcommits` (8 concurrent claimers), `::test_a_waiting_low_priority_job_rises_and_cannot_starve`, `::test_a_full_pool_refuses_new_jobs_until_one_finishes` | S |
| Crash recovery without duplicate effects; fenced checkpoints (E2) | `services/test_e2_pools.py::test_a_checkpoint_survives_a_crashed_worker_and_a_lost_lease_cannot_write`, `::test_a_job_with_a_side_effect_is_not_rerun_after_a_crash` | S |
| Revocation in every pool (E2) | `services/test_e2_pools.py::test_revocation_stops_running_and_queued_jobs_in_a_pool` | S |
| Storage quotas hold under concurrency (E1) | `services/test_e1_operations.py::test_concurrent_writes_cannot_pass_a_quota_together` | S |
| Simulated against actual | `services/test_p9_gaps.py::test_the_playground_agrees_with_what_the_gateway_really_shows` | S |
| Actor restrictions | `services/test_p8_console.py::test_people_with_data_roles_get_no_console_action`, `::test_no_self_approval_and_no_other_tenant`; browser data-role test | S, B |
| Expired viewer | `services/test_p9_gaps.py::test_an_idle_viewer_session_is_refused`; browser "an ended viewer session is refused" | S, B |
| The UI never overrides the gateway | browser CSRF and data-role tests (each calls the API directly) | B |

## 10. Compatibility

| Case | Tests | Tier |
|---|---|---|
| Discovery and typed calls (official MCP SDK client, protocols 2026-07-28 and 2025-11-25) | `integration/test_mcp_http.py::test_server_offers_tools_and_nothing_else`, `::test_a1_authorized_aggregate_over_http` | O |
| Errors | `integration/test_mcp_http.py::test_malformed_and_unsupported_requests_fail_without_detail`; `contract/test_schemas.py::test_every_error_code_has_one_fixed_message` | O |
| Unsupported transport | `integration/test_mcp_http.py::test_only_the_mcp_endpoint_exists` | O |
| SDK pin | `security/test_repo_hygiene.py::test_installed_mcp_sdk_matches_the_pin` | O |

See `docs/COMPATIBILITY.md` for what has and has not been run against a real MCP host.

## Added in stabilization (2026-12-21)

| Family | Test | What it proves |
|---|---|---|
| 2 Policy | `tests/services/test_stabilization_writes.py` | Writes need their own permit at discovery, call and job grant; without it writes are hidden and refused while reads still work |
| 3 Data | `tests/unit/test_stabilization_outputs.py` | A result off its declared schema is withheld; `ask` lists capped; every job result shape declared |
| 1 Identity | `tests/unit/test_tokens.py::test_a_withdrawn_key_stops_being_accepted_within_a_minute`, `tests/unit/test_stabilization_signin.py` | Withdrawn signing keys expire; a sign-in needs an ID token with its own nonce, audience and subject |
| 4 Adversarial | `tests/unit/test_strict_local.py`, `tests/unit/test_profile_hardening.py`, `tests/unit/test_stabilization_comfyui.py` | No non-loopback client; every container locked down; same-size impostor checkpoint refused |
| 6 Workflow | `tests/unit/test_stabilization_workflows.py`, `tests/unit/test_stabilization_agents.py` | Fallback failures, labels for yes/no answers, list types, agent time budget |
| 7 Runtime | `tests/services/test_stabilization_jobs.py`, `tests/unit/test_adapter_lifecycle.py`, `tests/unit/test_stabilization_event_loop.py` | Cancel during a memory wait, no reused fencing token, fair claiming, app recovery, no event-loop stalls |
| 8 Storage and audit | `tests/services/test_stabilization_writes.py::test_a_release_audit_row_carries_its_events_own_time`, `tests/unit/test_receipts_ledger.py::test_a_chain_can_be_verified_in_parts` | Audit row times match their signed bodies; incremental chain checks agree with a full pass |
| 9 User experience | `tests/services/test_p8_console.py` (sponsor roles, audit view, status counts) | Agent simulations match the gateway; overview counts only |
| 10 Compatibility | `tests/unit/test_stabilization_annotations.py`, `tests/unit/test_tool_reference.py` | Honest MCP hints; the tool reference matches the code |
| 3 Data (second read) | `test_stabilization_outputs.py::test_a_release_that_fails_its_output_check_is_never_recorded` | A withheld release spends no budget and gets no receipt |
| 5 Repeated requests | `test_p63_predicates.py::test_a_new_grant_does_not_reset_the_yes_no_cap`, `test_stabilization_replay.py` | The yes/no cap counts per tenant; a planner restart never replays releases |
| 4 Adversarial | `test_stabilization_agents.py::test_an_agents_search_arguments_are_parsed_like_a_direct_call`, `test_stabilization_sandbox_output.py` | Model-written arguments are parsed like direct calls; agent code cannot flood the gateway with output |
| 7 Runtime (second read) | `test_sandbox.py::test_without_a_scope_the_process_cap_still_holds`, `test_stabilization_jobs.py::test_a_repeat_with_the_same_key_is_never_refused_at_the_limit`, `test_adapter_lifecycle.py::test_a_failed_application_found_incompatible_keeps_answering_cleanly`, `test_stabilization_documents.py`, `test_stabilization_comfyui.py` | Process caps without scopes, idempotent repeats, lifecycle edge, no orphan documents, typed ComfyUI failures |
| 1 Identity | `test_stabilization_writes.py::test_the_owner_issues_a_grant_with_pelctl`, `test_p8_console.py` (revocation) | Grants issued only by `pelctl`, revoked from the console or `pelctl`, effective at the next call |

## Added in final stabilization (2026-12-22)

| Case | Tests | Tier |
|---|---|---|
| Each model, document and image step is confined: one model port only, no other TCP, no UDP, UNIX or raw sockets, no secrets read, no writes outside its work directory, no programs | `unit/test_isolated_steps.py::test_a_step_reaches_its_model_port_and_nothing_else` (real Landlock and seccomp on this machine) | O (aarch64) |
| A step runs nothing without a valid signed grant for a capability allowed on that application; refusals keep their codes; late or cancelled steps are killed | `unit/test_isolated_steps.py` | O (aarch64) |
| A long job's steps get the latest re-authorized grant; when authorization ends no fresh grant appears | `services/test_final_steps.py` | S |
| The kernel enforces step budgets: memory cap, CPU quota, many at once, nothing left | `spark/test_final_budgets_device.py` | D |
| Disk admission: a nearly full data disk refuses new jobs and artifacts; unreadable counts as full | `unit/test_final_security.py::test_a_nearly_full_disk_refuses_new_work_and_an_unreadable_one_counts_as_full` | O |
| ADMIN and unlisted external effects refused whatever the policy says; annotations change no decision; the test job tool is off in production | `unit/test_final_security.py` | O |
| Tool hints are true for every tool: read-only, destructive (deletes, cancels, stops), open-world (the three egress tools, plus `run_workflow` and `schedule_task`, which can start one) | `unit/test_stabilization_annotations.py` (all 36 tools, from `pel_core.catalog`) | O |
| No tool's input schema takes an identity, role or tenant at any depth; every object closed | `unit/test_final_isolation.py` (sweep of every registrable capability) | O |
| Isolation across people, tenants and agents for code changes, schedules, live vision, the viewer, approvals, console revocation, presentations and egress | `services/test_final_isolation.py` (13 tests) | S |
| The planner's new steps: own intent only, own closed schema, no caller-only fields; job steps under a child grant | `unit/test_final_planner.py`, `unit/test_planner_and_bench.py` | O |
| Orchestrated mode lockdown (installer re-run applies the route_localnet fix), console against the live cluster, vLLM and ComfyUI as Deployments, K3s ports from another interface | `services/test_e6_k3s_device.py` (`make k3s-verify`) | D |
| Monitoring: one scrape target, dashboards query only exported metrics and no person, hardened profile with no egress, scrape listener serves `/metrics` only | `unit/test_monitoring.py`; device run in ADR-0030 | O, D |
| Severe violations: recorded with codes only, the job quarantined (no result, its files withheld from their owner), a critical console alert; ordinary refusals stay ordinary | `unit/test_final_incidents.py`, `services/test_final_incidents.py`, `services/test_final_console_catalog.py` | O, S |
| Defence in depth: with the gateway's grant check bypassed, the confined step still refuses a foreign, expired or wrong-capability grant, as an incident | `unit/test_isolated_steps.py::test_the_confined_step_still_checks_the_grant_itself` | O (aarch64) |
| Every real adapter meets the shared contract (typed refusals when stopped, without a grant, for unknown operations) | `contract/test_adapter_contract_real.py` | O |
| Console catalog and Security tab: operators only; no secret setting; incidents carry no content | `services/test_final_console_catalog.py`, browser `roles.spec.ts` | S, B |
| HR managed view: only hr_admin, only with an hr_case grant, only in the viewer, own tenant only; revocation at once; every view audited; never over MCP; the loader refuses any other permit; `pel_hr` and `pel_query` each reach only their own functions | `unit/test_hr_records_policy.py`, `services/test_hr_managed_view.py`, browser `roles.spec.ts` | O, S, B |

## Added in the final remediation (2026-12-23, ADR-0032)

Each test fails on the code before the fix.

| Family | Defect | Test |
|---|---|---|
| Revocation before result retrieval (S1) | a stored result was released after its grant was revoked, expired or replaced | `tests/services/test_remediation_results.py` (4), `tests/unit/test_remediation_security.py` |
| Approval is not authority (S2) | a workflow's notification was sent with the permit withdrawn | `tests/services/test_remediation_notify.py`, `tests/unit/test_e5b_egress.py`, `tests/unit/test_remediation_security.py` |
| Cross-tenant access (S3) | an operator saw another tenant's incidents | `tests/services/test_final_console_catalog.py::test_an_operator_sees_only_their_own_tenants_incidents` |
| Re-issue through the console (S4) | the console's role could clear `revoked_at` | `tests/services/test_p8_console.py::test_the_console_role_cannot_undo_a_revocation` |
| Labels and models (S5) | L3 text reached the embedding model | `tests/services/test_p5_documents.py::test_restricted_documents_are_never_indexed_or_shown_to_a_model` |
| Concurrent cancellation (R1) | a cancelled image step left its ComfyUI prompt rendering | `tests/unit/test_isolated_steps.py::test_cancelling_an_image_step_stops_its_own_comfyui_prompt` |
| Deadlines (R2) | every job had a fixed 10-minute deadline | `tests/services/test_remediation_recovery.py` (deadlines, refused pool file) |
| Duplicate effects in crash recovery (R3) | uncertain work was re-run after a lost worker | `tests/services/test_remediation_recovery.py` (5 capabilities refused, 3 replayed) |
| Missing resource controls (R4) | steps ran without their caps when no user scope existed | `tests/unit/test_isolated_steps.py::test_a_step_without_its_kernel_caps_does_not_run`, `tests/unit/test_settings.py` |
| Crash recovery (R5) | step processes, folders and reservations outlived a crashed gateway | `tests/unit/test_remediation_cleanup.py` (5), `tests/services/test_remediation_recovery.py::test_a_gateway_taking_control_releases_what_a_crashed_one_held` |
| Mid-run cancellation (R6) | an OpenShell computation could not be stopped mid-run | `tests/unit/test_openshell_sandbox.py::test_a_running_computation_stops_when_cancelled`, device `tests/spark/test_p7_openshell_device.py::test_a_cancel_stops_a_running_computation` |
| Audit (HR) | HR record views did not name their department | `tests/services/test_hr_managed_view.py` |

## Added in F1 (2026-12-24, ADR-0033)

| Family | Control | Test |
|---|---|---|
| Cross-user isolation | self-service answers only about the caller; someone else's receipt looks like none | `tests/unit/test_f1_self_service.py`, `tests/services/test_f1_self_service.py` |
| Hidden tools | a hidden tool previews like a missing one; previews and validation create no job or approval | `tests/services/test_f1_previews.py` |
| Grant issuance | an access request grants nothing; the gateway's role cannot decide one; agents cannot ask; at most five open | `tests/services/test_f1_access_requests.py` |
| Emergency stop | running work cancelled, nothing claimed, tools refused; only the owner's role lifts it | `tests/services/test_f1_emergency_stop.py` |
| Untrusted files | the PDF step runs only `pdftotext` (no other program, shell, socket or private file); DTDs and entities refused; bad uploads refused | `tests/unit/test_f1_document_extract.py`, `tests/services/test_f1_documents.py` |
| Labels and models | an L3 file gives counts only; an L3 scan is never shown to a model; embeddings only of the caller's own text | `tests/services/test_f1_documents.py` |
| Prompt injection in scans | an instruction in a scanned page is transcribed as text and calls nothing (device) | `tests/services/test_f1_documents_device.py` |

## Added in D1: MCP server bridge (2026-12-26, ADR-0043)

| Family | Control | Test |
|---|---|---|
| Default deny | a bridged tool without a Cedar permit is not listed and is refused; an unlisted downstream tool is never exposed | `tests/services/test_d1_bridge_gateway.py` |
| Tool poisoning | the downstream description is never shown (MCP-PEL's own is); names carry `bridge_` and never shadow a built-in | the same, `tests/unit/test_d1_mcp_bridge.py` |
| Rug pull | a downstream definition that no longer matches its reviewed digest is refused and recorded as `bridge_tool_changed` | `tests/unit/test_d1_mcp_bridge.py` |
| No network | the server runs in a confined step without network; a connect attempt is refused by the sandbox itself (EPERM) | the same; the confined-module allowlist in `tests/security` |
| Output validation | arguments and results are checked against MCP-PEL's closed schemas; a breaking result is refused and recorded as `output_schema_violation` | both |
| Audit | every call is audited by the gateway; the arguments never appear in the audit | `tests/services/test_d1_bridge_gateway.py` |

## Added in D1: OpenAPI importer (2026-12-26, ADR-0042)

| Family | Control | Test |
|---|---|---|
| Nothing enabled | every imported operation is `enabled = false`; loose ones are `importable = false` with a reason | `tests/unit/test_d1_openapi_importer.py` |
| No network, local only | no network module in the importer; a `$ref` outside the document refuses it; only a `http://127.0.0.1:<port>` base URL | the same |
| Closed and bounded | schemas closed (`additionalProperties: false`), strings and arrays bounded; free-form objects, `oneOf`, binary bodies refused | the same |
| Safe parsing | YAML through `safe_load` (a Python tag is refused); at most 2 MiB; OpenAPI 3 only | the same |

## Added in D1: execution cache (2026-12-26, ADR-0041)

| Family | Control | Test |
|---|---|---|
| No crossing | a different grant, roles, purpose, policy, person, agent, or no grant at all never reuses | `tests/services/test_d1_execution_cache.py` |
| Fresh data and models | a change to the tenant's documents, graphs or files, or to the model files, invalidates the key | the same, `tests/unit/test_d1_execution_cache.py` |
| Bounded | only reviewed replayable capabilities, within their window; erased results and an emergency stop never reuse | the same |
| Same release path | a reused job carries the caller's grant and leaves only through `get_job_result` (live grant, permissions, output schema) | the same |

## Added in D1: disclosure preview (2026-12-26)

| Family | Control | Test |
|---|---|---|
| No probing | the preview's disclosure section is computed from the tool definition alone (no context, store, ledger or arguments), so it reveals nothing about data and costs no budget | `tests/unit/test_d1_disclosure_preview.py` |
| Ledger truth | `ledger_recorded` names exactly the tools whose handlers commit to the release ledger | the same |
| Same gate | a tool the caller may not use still previews like one that does not exist (no disclosure) | `tests/services/test_f1_previews.py` |

## Added in D1: adapter SDK (2026-12-26, ADR-0040)

| Family | Control | Test |
|---|---|---|
| Data ceiling | no manifest may declare an application receiving data above L2; every manifest must declare its data handling | `tests/unit/test_d1_sdk.py` |
| Secrets | settings and secrets are names only (a `PEL_` variable, a secret file name); a path or a value is refused | the same |
| Registration | a job tool missing from any registration place, an unknown tool or an undeclared release format fails certification | the same, `make docs` |
| Drafts inert | the gateway never reads `adapters/drafts/`; a draft's placeholders never certify | the same |
| Adapter behaviour | refusal without a grant, of an unknown operation and while stopped; cancellation honoured | the same, `tests/contract` |

## Added with A1: speech and voice (2026-12-30, ADR-0050)

| Rule | Test |
|---|---|
| Only plain sound is stored; names inside the file are dropped; compressed, cut or padded files are refused | `unit/test_a1_speech.py` |
| The speech step has no network, runs no program, reads only its models; changed model files are not used | `unit/test_a1_speech.py`, `security/test_test_only_code_paths.py` |
| Someone else's recording or session looks like none; L3 is never given to a model | `services/test_a1_speech.py` |
| A withdrawn grant ends the session before the next word reaches a model | `services/test_a1_speech.py`, `unit/test_a1_speech.py` |
| No word heard or spoken is in the job, the audit log or our logs | `services/test_a1_speech.py` |
| One place in the workspace opens the microphone; it is off before Talk, after Done and when the page is hidden | `unit/test_w5_live.py`, `console/tests/workspace.spec.ts` |

## Added with ADR-0051 and ADR-0052 (2026-12-31)

| Attack or failure | Expected | Test |
|---|---|---|
| A video hides a name or place, or is not an MP4 | names dropped, other files refused | `unit/test_recorded_video.py`, `services/test_recorded_video.py` |
| A registered application's file names another computer, a port of MCP-PEL, another secret, or calls a POST a read | the gateway refuses to start | `unit/test_private_apis.py` |
| A caller sends an address, an unknown action, extra parameters or `..` in a path | refused; nothing is sent | `unit/` and `services/test_private_apis.py` |
| A change without approval, with other parameters, or a second time | waits for a new approval | `services/test_private_apis.py` |
| The application redirects, answers with its own key, or adds private fields | not followed, not shown, left out | the same |
| The answer to a change is lost | `api_unknown_outcome`; never sent twice | the same |
| A first reading of spoken words | shown only, never sent as a message | `console/tests/workspace.spec.ts` |

## Added with ADR-0049: scans (2026-12-29)

| Attack or failure | Expected | Test |
|---|---|---|
| A photo carries its place, device, thumbnail, comment or data after its end | dropped before it is stored; the viewer serves the rebuilt file | `unit/test_jpeg_media.py`, `services/test_p8_viewer.py` |
| Malformed, oversized, CMYK, lossless or many-scan JPEG | refused when stored | `unit/test_jpeg_media.py` |
| The drawing step tries another program, a shell, a socket or a private file | blocked; only `pdftoppm` runs, and only for these two formats | `unit/test_f1_document_extract.py`, `security/test_test_only_code_paths.py` |
| An L3 photo or scanned PDF | no page is shown to a model | `services/test_f1_documents.py` |
| A very long scan | stops at 10 pages and says how many are unread | `services/test_f1_documents.py` |
| A model job outside the heat guard | none: every unguarded job is named | `unit/test_heat_guard.py` |

## Added in NOCA step N1 (2026-12-29, ADR-0048)

The target is simulated: these test MCP-PEL's rules, not NOCA.

| Attack or failure | Expected | Test |
|---|---|---|
| A target file allows a submission in advance, a command, a wildcard site or a real controller | the gateway does not start | `unit/test_automation_contract.py` |
| Look-alike, redirected or odd addresses | refused; landing elsewhere ends the session and its text is dropped | `unit/test_automation_contract.py`, `unit/test_automation_session.py` |
| A page tells the agent to download, send or leave the site | refused each time, the session ends, the owner is not asked | both, and `services/test_n1_automation.py` |
| The agent describes a submission as harmless, or proposes something outside the schema | judged by the element's effect; malformed is refused and counted | `unit/test_automation_contract.py` |
| The page changes after the owner approved it | the action is not done | `unit/test_automation_session.py` |
| Grant, permission or session lost while waiting for approval | it ends before acting; the target is reset | `unit/test_automation_session.py` |
| An invented number in the answer | the answer is withheld | `unit/test_automation_session.py` |
| Someone else's session; an agent or workflow starting one | looks like none; refused | `services/test_n1_automation.py`, `unit/test_automation_contract.py` |
| The workspace decides an approval | it has no such control | `console/tests/workspace.spec.ts` |

## Added with ADR-0046 and ADR-0047 (2026-12-27)

| Family | Control | Test |
|---|---|---|
| No unstated relation | names alone, someone else's relation, the wrong direction, questions, conditions and possibilities are not evidence; a denial is never a fact | `tests/unit/test_relation_evidence.py`, `tests/services/test_w3_knowledge_graph.py` |
| Honest answers | contradicted facts mark the answer `disputed`; cut-off results say so; graphs without evidence are not used | `tests/unit/test_graph_contradictions.py`, `tests/services/test_w3_knowledge_graph.py`, `console/tests/workspace.spec.ts` |
| Authorized export | only the document's owner; a handle and counts, never content; the document's label | `tests/services/test_w3_knowledge_graph.py` |
| Untrusted schemas | references, patterns, combinators, open objects and oversize schemas are refused before a job; the model's answer is judged by code and withheld if it does not fit | `tests/unit/test_structured_output.py`, `tests/services/test_structured_output.py` |

## Added in AP4 (2026-12-27, ADR-0045)

| Family | Control | Test |
|---|---|---|
| Contract | every served route is documented and nothing else; real answers match the published closed schemas | `tests/unit/test_ap4_openapi.py`, `tests/services/test_ap4_contract.py` |
| Nothing ignored | a route refuses an idempotency key or query parameter it does not take | `tests/services/test_ap4_contract.py` |
| Client token safety (sample) | PKCE, foreign `state` and `nonce` refused, one renewal, no redirect or proxy with a token, no token in output | `tests/unit/test_ap4_client.py`, `console/tests/sample-client.spec.ts` |
| Revocation end to end | a signed-in application's next request fails after `pelctl revoke-app` | `console/tests/sample-client.spec.ts` |

## Added in AP3 (2026-12-27, ADR-0045)

| Family | Control | Test |
|---|---|---|
| Least privilege for conversations | conversations need `conversations:read|write`; sending also needs the tool's scope and reading answers `jobs:read`; someone else's conversation is 404 through an app | `tests/services/test_ap3_api.py` |
| Notes stay out of apps | the person's saved notes never join an application's context, even with memory on | `tests/services/test_ap3_api.py` |
| Content-free events | events carry kind, id, state, time (and a job's tool name) only; notifications the one fixed text; the feed shows only lists the app's scopes may read; the cursor never skips or repeats a same-second change | `tests/services/test_ap3_api.py`, `tests/unit/test_ap3_events.py` |
| Devices without secrets | `devices` shows labels and ages of workspace sessions, never a cookie value, and needs `self_service:read` | `tests/services/test_ap3_api.py` |

## Added in AP2 (2026-12-27, ADR-0045)

| Family | Control | Test |
|---|---|---|
| One call path | every API route is one `GatewayService.call`; capabilities equal MCP's for the person, narrowed by the app's scopes; every resource route ends as its tool does over MCP | `tests/services/test_ap2_api.py`, `tests/unit/test_ap2_routes.py` |
| Bearer only | only `pel-api` tokens sign in; MCP, workspace and forged tokens, and tokens in the query string, are 401; no CORS headers | `tests/services/test_ap2_api.py` |
| Ingress and abuse | deep JSON, non-objects, NUL, unknown query parameters, bodies on bodiless routes, foreign Host, oversized bodies (refused before reading) | `tests/services/test_ap2_api.py` |
| Files stay in the viewer | the API lists files and their details, never their contents | `tests/services/test_ap2_api.py` |

## Added in AP1 (2026-12-27, ADR-0045)

| Family | Control | Test |
|---|---|---|
| Least privilege for applications | an application sees and runs only the tool groups the owner allowed it; no scopes means nothing; the ceiling never adds what the person may not do | `tests/unit/test_ap1_scopes.py`, `tests/services/test_ap1_applications.py` |
| Audience separation | MCP refuses `pel-api` tokens and the API verifier refuses MCP tokens; the registry refuses an app client without an API token and an API token from any other client | `tests/services/test_ap1_applications.py` |
| Revocation and change | scope changes and revoking an app apply on the next request, also to its jobs' owner context | `tests/services/test_ap1_applications.py` |

## Added in W6 (2026-12-27, workspace validation)

| Family | Control | Test |
|---|---|---|
| Same policies on every channel | for three people and every relayed tool, the relay and MCP end in the same outcome code; shown tools equal `tools/list`; one job limit counts both channels, also under parallel submits | `tests/services/test_w6_validation.py` |
| Bounded ingress | workspace and console bodies are refused before reading when the declared length is over the limit and cut off when a stream passes it | `tests/unit/test_w6_bodies.py`, `tests/services/test_w6_validation.py` |
| Malformed input | deep JSON, non-objects, broken UTF-8, NUL characters (refused at the gateway as `INVALID_SCHEMA`, in workspace text, ids and searches), SQL-looking ids, traversal, forged cookies, foreign CSRF tokens, a foreign Host, non-ASCII handles, tokens and sign-in states: always a 4xx | `tests/unit/test_w6_bodies.py`, `tests/services/test_w6_validation.py` |
| Fail closed | every `Starlette(...)` app lists `Middleware(FailClosed)`; a mounted app answers the fixed 503 itself | `tests/unit/test_w6_bodies.py` |
| Session lifetime | idle, absolute and refresh-failed sessions end; a removed role or a deactivated person loses access at once on both channels; the page closes at the next request that finds its session ended | `tests/services/test_w6_validation.py`, `console/tests/workspace.spec.ts` |
| Isolation under load | two people and two browsers of one person in parallel each see only their own work | `tests/services/test_w6_validation.py` |
| Interrupted connections | a resent message after a lost reply returns the first answer, never a second job | `console/tests/workspace.spec.ts` |

## Added in W5 (2026-12-27, ADR-0044)

| Family | Control | Test |
|---|---|---|
| Explicit lifetimes | a live session reports the time it has left, counted from when the model is ready, never more than chosen; it ends at its lifetime, on Stop, on revocation or on the emergency stop | `tests/unit/test_w5_live.py`, `tests/services/test_w5_live.py` |
| Camera and microphone | the workspace has no camera or microphone code and its policy denies both; the viewer asks for the camera once, never audio, and releases it when the page is hidden | `tests/unit/test_w5_live.py`, `console/tests/roles.spec.ts` |
| Caller only | someone else's live session cannot be read, changed or stopped through the relay, and is absent from their job list | `tests/services/test_w5_live.py`, `console/tests/workspace.spec.ts` |
| Durable work | a session keeps running after the browser that started it signs out; another browser of the same person sees and stops it | `tests/services/test_w5_live.py` |
| Notifications without content | off by default; the browser asks only from the person's click; the text is fixed and names no tool, input or result; no web push (no outside push service) | `tests/unit/test_w5_live.py`, `console/tests/workspace.spec.ts` |
| One call path | every Live action is an allowlisted relay call through `GatewayService.call`, with CSRF; frames never pass through the workspace | `tests/unit/test_w5_live.py`, `tests/services/test_w5_live.py` |

## Added for the heat guard (2026-12-26)

| Family | Control | Test |
|---|---|---|
| Runtime budgets (invariant 8) | GPU pools claim nothing from 80 °C until below 75 °C; a running GPU job stops at 90 °C and fails as `overheated`, never re-run; CPU pools are not held; no reading is unavailable, not invented | `tests/unit/test_heat_guard.py`, `tests/services/test_heat_guard_jobs.py` |

## Added in W4 (2026-12-24, ADR-0039)

| Family | Control | Test |
|---|---|---|
| Caller only | job history and approvals list only the caller's rows (tenant, user, agent); someone else's are absent | `tests/unit/test_f1_self_service.py`, `tests/services/test_w4_automation.py` |
| Minimal disclosure | never a job request or result, never approval inputs or message text; unsafe error codes and odd subjects are not passed on | the same |
| Approvals stay the owner's | the workspace only shows requests; a gated workflow answers `approval_required` with the person's own id; nothing in the workspace decides | `tests/services/test_w4_automation.py`, `console/tests/workspace.spec.ts` |
| One call path | every Automation action is an allowlisted relay call through `GatewayService.call`, with CSRF | the same |

## Added in W3 video (2026-12-24, ADR-0038)

| Family | Control | Test |
|---|---|---|
| Reviewed workflows only | two pinned templates, core nodes only; every placeholder filled, nothing else settable; a prompt is a value, never structure; a changed template is refused | `tests/unit/test_w3_video.py` |
| Model identity | the Wan files pinned by size and SHA-256 (lock and adapter equal); a changed file fails closed before ComfyUI starts; health needs exactly the reviewed files listed | the same |
| Output handling | only `pel_NNNNN_.mp4` from the output folder is read; at most 16 MB; the MP4 structure is checked, metadata boxes refused | the same |
| Inputs to the model | image-to-video only from the caller's own PNG at L2 or below; someone else's image looks like none; uploads are PNGs under a random fixed name | `tests/services/test_w3_video.py`, unit tests |
| Data authority | only the handle comes back over MCP; the viewer plays it (byte ranges), audits a view once, exports only on an explicit download; another person gets 404 | `tests/services/test_w3_video.py` |

## Added in W3 (2026-12-24, ADR-0037)

| Family | Control | Test |
|---|---|---|
| Model output is untrusted | triples kept only when both names occur in their chunk; predicates 1–4 lower-case words; closed schema with fixed kinds; invented facts and injected predicates dropped | `tests/unit/test_w3_knowledge.py`, `tests/services/test_w3_knowledge_graph.py` |
| Grounded answers | a graph answer is withheld unless its citations exist, its markers are cited and its numbers appear in what it cites | the same |
| Access follows the document | a graph is visible only where its document is (owner, shared roles, same tenant), checked at every query; only the owner builds; a deleted document's graph rows are deleted | `tests/services/test_w3_knowledge_graph.py` |
| One call path, narrow relay | the workspace relays only an allowlisted set of tools, each through `GatewayService.call`; anything else is 404; CSRF and Origin on every relayed call; someone else's job looks like none | `tests/services/test_w3_workspace_tools.py`, `console/tests/workspace.spec.ts` |
| Data authority | file content never comes back through the relay; it opens in the managed viewer | the same |
| Previews in the page (ADR-0061) | only the person's own picture, video or sound up to L2; someone else's, L3, deleted or another kind all look like none; no session or a bearer token gets 401; no tool of that name | `tests/services/test_adr61_previews.py` |

## Added in W2 (2026-12-24, ADR-0036)

| Family | Control | Test |
|---|---|---|
| One authorization path | a message is one gateway call under the person's context; a mode exists only where its tool is permitted; a gateway refusal is passed on and no answer is recorded | `tests/unit/test_w2_conversations.py`, `tests/services/test_w2_conversations.py` |
| Release and revocation | no answer content in the workspace tables; answers fetched again each time; a revoked grant shows them as unavailable, also as context | the same |
| Tenant and user isolation | another person's conversation, answer, project or note is 404 for read, change, delete, send, cancel and retry; search sees only one's own | the same, `console/tests/workspace.spec.ts` |
| CSRF and Origin | sends and note writes refused without the token or from another origin; nothing stored | services and browser tests |
| Output handling | answers render without HTML, images or followed links; no request leaves the Spark's origins | `console/tests/workspace.spec.ts` (hostile Markdown from the harness model) |
| Memory | notes only where `workspace_memory` permits and the person turned it on; never for the planner | unit, services and browser tests |
| Audit | conversation and note changes audited by action name, never by title or text | `tests/services/test_w2_conversations.py` |
| Idempotency | a send repeated with its key makes no second job; retry makes a new job only after the last one finished | unit and services tests |

## Added in W1 (2026-12-24, ADR-0035)

| Family | Control | Test |
|---|---|---|
| Same policies as MCP | the workspace lists exactly the tools the person's MCP host may use, per role | `tests/services/test_w1_workspace.py` |
| Role separation | the operator role and other tenants get nothing; agents have no workspace | `tests/services/test_w1_workspace.py`, `console/tests/workspace.spec.ts` |
| CSRF and Origin | preference and session writes refused without the token or from another origin | services and browser tests |
| Session isolation | a person ends only their own sessions; handles are not cookie values; revoking the device ends the session | `tests/services/test_w1_workspace.py`, `tests/unit/test_w1_workspace.py` |
| Abuse | per-session request budget (429) | services and unit tests |
| Browser storage | no tokens, local storage or session storage; the service worker never caches an API answer or a sign-in; no inline scripts or styles | `console/tests/workspace.spec.ts`, `tests/unit/test_w1_workspace.py` |
| Tailnet exposure | only `/mcp`, `/viewer`, `/workspace`, metadata and sign-in paths are forwarded, never Funnel or the console; Keycloak's sign-in cookies are Secure behind `tailscale serve` | `tests/security/test_test_only_code_paths.py` (`test_tailnet_exposure_is_serve_only_and_path_limited`, `test_keycloak_marks_sign_in_cookies_secure_on_the_tailnet`) |

## Added in F2 (2026-12-24, ADR-0034)

| Family | Control | Test |
|---|---|---|
| Runtime hardening | the TensorRT-LLM and vLLM reference profiles: no route, dead resolver, read-only root, no capabilities, loopback port, pinned digest, every model file hashed, no Python files, no host network or IPC | `tests/unit/test_f2_backends.py`, `tests/unit/test_no_outside_dns.py` (now every profile) |
| Telemetry | TensorRT-LLM's usage telemetry off four ways, no tracing endpoint | `tests/unit/test_f2_backends.py` |
| Outbound code | the TensorRT-LLM adapter has no HTTP client of its own (the vLLM adapter's loopback one) | `tests/security/test_test_only_code_paths.py` |
| Caller choice | a caller cannot name a backend for `generate_text`; `quality` never moves; suites only on reviewed backends with fixed prompts; developers only | `tests/unit/test_f2_backends.py`, `tests/services/test_f2_backends.py` |
| Visibility | backends shown only behind the caller's own tools; nothing on an unenrolled device | `tests/services/test_f2_backends.py` |
| Confinement | every TensorRT-LLM call runs in a confined step (device) and the container stops with the gateway | `tests/services/test_f2_backends_device.py` |

## Open (partly covered), most important first

1. **Several people under one policy unit (R36, fixed):** the yes/no cap now counts across the
   tenant, like differencing (owner decision); a new grant does not reset it
   (`test_p63_predicates.py::test_a_new_grant_does_not_reset_the_yes_no_cap`). Two different
   analysts pooling is covered by the same tenant-wide count, but the synthetic registry has one
   analyst per tenant, so no test uses two people.
2. **Budget after a retried job:** aggregates aren't jobs, so no retry path exists for them
   today; a test is needed when one appears.
3. **Embeddings:** tenant isolation is tested; no test asserts that vectors never appear in
   results, logs or audit (no code path returns them).
4. **Image injection offline:** covered on the device (D) only.
5. **MCP request timeout:** model calls and job deadlines time out; no test covers a single MCP
   request that outlives its deadline.

## Not applicable to what is built

- **Training checkpoints:** no training capability exists (skipped by the owner).
- **Response caching:** a reused result (ADR-0041) and a repeated call leave only through the same check as a new one:
  `tests/services/test_r3_security.py`, `tests/services/test_d1_execution_cache.py`.
- **Bridge restart:** there is no MCP-PEL bridge; the Mac connects with its own MCP host.
- **GPU out of memory:** prevented by reservations against measured memory
  (`services/test_p3_resources.py::test_over_commit_is_refused`); no test forces a real OOM on
  the GB10.
- **Audit export:** the console shows a tenant's audit events with chain verification; there is
  no export function.

## Review of 2026-12-31

Security findings S1–S7 and their tests are in `docs/REMEDIATION_2026-12-31.md` (`tests/unit/test_r3_security.py`,
`tests/services/test_r3_security.py`, and browser tests for sign-out and labels).

## ADR-0054 to ADR-0058 (2026-12-31)

- A collection gives nobody a document: `test_r3_collections.py::test_a_collection_gives_nobody_a_document_they_may_not_see`.
- Every way of searching stays inside the visible documents; a deleted document leaves no passage: same file.
- Unsupported points and instructions inside a document do not reach a summary: same file.
- Test output: secrets, addresses, paths and control characters: `tests/unit/test_r3_test_report.py`.
- The planner sees only the person's tools, cannot use an id the person did not give, starts nothing for another person's
  document, and an approval stays an approval: `test_r3_planner_scope.py`, `test_r3_planner_extended.py`.

## ADR-0059 (2026-12-31)

| Risk | Test |
|---|---|
| A switch weakens the container, its network or its limits | `test_a_switch_changes_only_what_it_names` (exact commands), `test_profile_hardening.py`, `test_no_outside_dns.py` |
| Free-form arguments reach vLLM or Docker | `test_the_profile_refuses_everything_else`, `test_settings_refuse_unknown_or_contradictory_switches` |
| Changed model files, or code in the draft model's folder | `test_changed_model_files_are_refused`, `test_code_in_the_draft_model_folder_is_refused` |
| A server with other settings is taken for the validated one | `test_a_tuned_start_is_healthy_only_as_itself`, `test_a_server_left_over_with_another_configuration_is_replaced` |
| A result made under other settings is reused | `test_results_are_not_reused_across_configurations` |
| A benchmark overheats the Spark | `test_planner_variants.py` (the gate refuses anything less than ten cool, busy minutes) |

## ADR-0060 (2027-01-01)

| Risk | Test |
|---|---|
| The model chooses a tool the person may not use, or one that does not exist | `test_a_tool_the_person_may_not_use_is_never_proposed`, `test_the_model_cannot_choose_what_the_person_may_not_use`, `test_hostile_suggestions_become_an_ordinary_answer` |
| A change runs on the model's word | `test_a_change_waits_for_the_persons_click_and_runs_once`, `test_a_change_runs_only_with_the_persons_confirmation`, `test_only_reading_and_private_results_run_without_a_click` |
| An invented id reaches a tool | `test_ids_come_only_from_the_persons_own_list` |
| Text in an earlier result or file steers the choice | `test_an_earlier_answer_never_steers_the_choice` |
| A result is stored with the conversation | `test_a_reading_tool_runs_from_a_message_and_its_answer_is_not_stored`, `test_a_private_figure_is_asked_for_in_words_and_released_with_its_receipt` |
| Someone else's suggestion is run or read | `test_someone_elses_step_is_not_found`, `test_nobody_runs_or_reads_another_persons_suggestion` |
| Opening a conversation runs something | `workspace.spec.ts`, "a question picks a tool" |

## ADR-0063 (2027-01-01)

| Risk | Test |
|---|---|
| Someone else reads an unfinished answer | `test_the_owner_sees_the_words_grow_and_nobody_else_does` |
| Words stay visible after the permission ends | `test_a_revoked_grant_takes_the_words_away_while_they_are_written` |
| Unfinished text is stored, or its reading leaves no record | `test_the_owner_sees_the_words_grow_and_nobody_else_does` (no row holds it; one audit record per text) |
| An answer from private data shows before its release; the confined step says something else than words | `tests/unit/test_adr63_live_text.py` |
| Markup in unfinished words runs in the page | `workspace.spec.ts`, "an answer appears while it is written" |
