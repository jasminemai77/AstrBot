# SUBAGENT_F_INDEPENDENT_REVIEW

## Review scope and evidence status

This is a read-only independent challenge review. I inspected the available
audit artifacts, the prior overhaul TODO, and current source evidence. Only
`SUBAGENT_A_UPSTREAM_AUDIT.md` and the new audit `TODO.md` were available;
Subagent B (change inventory), C (authority/state audit), D (execution and
compatibility audit), E (estimates), and the final report were not present.
The working tree is heavily modified and includes staged deletions and many
untracked files, so source observations are not attributable to a clean
single change set.

## Structured result

```text
SUBAGENT_F_INDEPENDENT_REVIEW
inventory_accuracy=FAIL
authority_analysis=FAIL
compatibility_analysis=FAIL
estimate_method=FAIL
cost_model=FAIL
recommendation_supported=FAIL
challenged_findings=8
required_corrections=REQUIRED
status=FAIL
```

## Independent findings

### 1. Baseline confidence is narrower than an architecture conclusion

Subagent A credibly establishes Git ancestry (`origin/master` merge-base and
current branch) and maps native AstrBot owners. That supports a **baseline
ancestry confidence of HIGH**, not a high-confidence semantic comparison of
the current fork. A explicitly states that runtime logs/canary evidence were
not inspected and delegates all current-change ownership to B. Therefore any
claim that the project is compatible, or that a particular custom module is
only an adapter, is not established by A alone.

Evidence: `docs/agent_work/architecture_realign_audit/SUBAGENT_A_UPSTREAM_AUDIT.md`
(`baseline_confidence`, `Limitations`); `git status --short` (large staged,
modified, and untracked working tree).

### 2. The semantic router is an execution/control participant, not merely a plugin adapter

The router registers event handlers at priorities 100001, 100000, and 90000,
before/around native wake and plugin processing. The 100001 handler calls
`control_plane.apply_route` and may enter `_claim_internal_native_search`; the
90000 handler materializes wake state, commits a route plan, dispatches required
tools, sets event results, and calls `stop_event`/`continue_event` in numerous
branches. This is control-plane behavior that can suppress or redirect native
pipeline execution, so classifying the whole router as ordinary E1 plugin
extension would be inaccurate. At minimum it contains E3 control override and
E4 runtime-authority replacement branches.

Evidence: `data/plugins/astrbot_plugin_semantic_router/main.py:1212-1219`,
`:2026-2079`, `:2653-2660`, `:3117-3254`, `:3658-3677`; native owners in
`astrbot/core/pipeline/scheduler.py:78-104` and
`astrbot/core/pipeline/respond/stage.py:339-456`.

### 3. Route plan state and delivery state are still coupled at the boundary

`RouteExecutionPlan` documents itself as the single execution authority, with
`COMMITTED -> CONSUMED` transitions (`astrbot/core/agent/route_execution_plan.py:40-67,
225-257`). In the capability-query and mixed-route branches, the router calls
`consume_route_execution_plan` before the result reaches `RespondStage`
(`main.py:3132-3157`, `:3236-3253`, `:3267-3275`). `RespondStage` then requires
the plan to already be `CONSUMED` before reserving/committing visible delivery
(`respond/stage.py:148-205`). This is a real coupling between route completion
and delivery terminality, not just an observable projection. A prior TODO also
records that terminal ordering was rejected (`docs/agent_work/unified_semantic_routing_overhaul/TODO.md:G1-08,
G1-12`).

### 4. There are multiple delivery authorities, even though some are shadow-only

Native `AstrMessageEvent.send` remains the platform delivery contract (A's
baseline map). Current code additionally maintains event-local terminal and
stream ledgers (`astr_message_event.py:190-194`, `728-735`), visible-bundle and
delivery commit flags (`astr_message_event.py:221-305`), and a separate
`TerminalDeliveryLedger` state machine (`terminal_delivery.py:234-341`). The
SHADOW function is deliberately no-I/O, which limits immediate blast radius,
but the production event still has competing lifecycle flags and the router's
native-search path performs direct `event.send` before marking its terminal
state (`main.py:1619-1669`). The safe conclusion is **overlapping state models
with runtime impact**, not “no delivery authority overlap.”

### 5. RequiredToolDispatcher is bounded for capability queries but creates a second execution path

The capability-query branch directly constructs `RequiredToolDispatcher` and
executes the selected registered tool (`main.py:3179-3228`), bypassing the
normal Agent Runner loop described in A. This may be a valid specialized
handler for read-only capability discovery, but it is a second execution path
for user-visible work and can set the event result itself. It must therefore be
classified and tested as a bounded E3 adapter with explicit scope, not assumed
to be equivalent to native Agent Runner execution. The unregistered-tool path
also converts to a controlled failure in this branch, but no cross-path proof
exists that every route kind has the same fail-closed behavior.

### 6. Provider authority is conditionally duplicated, not proven single

Native `ProviderManager` is the baseline provider owner per A. The custom plan
stores selected and reply providers, a protocol, and a lock flag
(`route_execution_plan.py:49-69`; `control_plane.py:4614-4643`). The lock is only
enabled for internal-canary text/capability/native-search routes and is disabled
for excluded modalities (`control_plane.py:4614-4618`). The router also binds
provider requests in high-priority `on_llm_request` hooks (`main.py:3658-3677`
and following hook). Consequently, “single provider authority” is not proven;
the actual winner is route-dependent and must be traced for normal, canary,
multimodal, and fallback paths.

### 7. Compatibility cannot be marked PASS from the available evidence

The router deliberately runs before ordinary plugin handlers for selected
events and can materialize wake flags, stop events, suppress the standard
pipeline, or send directly. Those are observable behavior changes for plugins
that rely on `event.send`, `event.result`, wake flags, handler ordering, or
native tool/provider selection. No Subagent D inventory, plugin matrix, runtime
logs, or test manifest was supplied. Compatibility status must therefore remain
`UNVERIFIED`/`POTENTIALLY_BROKEN` for affected contracts until those artifacts
exist.

### 8. Estimates, costs, and recommendation are presently unsupported

No Subagent E output exists, no work-breakdown tasks or PERT inputs are
available, and no token/provider usage data was inspected. The request's cost
model explicitly forbids invented prices when usage data is absent. Thus P50,
P90, engineering cost, AI cost, and 3/6/12-month maintenance figures cannot be
validated. A recommendation among options A–D would be premature; the only
defensible status is audit-partial/blocked pending B–E evidence.

## Required corrections before decision-ready status

1. Produce Subagent B's complete file/symbol change inventory, including E0–E4
   classifications and rollback difficulty.
2. Produce Subagent C's authority/state table with actual runtime winners and
   risk scores, explicitly covering route-plan consumption versus delivery
   commit ordering.
3. Produce Subagent D's end-to-end path matrix and plugin compatibility results;
   include direct `event.send`, result-return, tool registration, provider,
   background-job, renderer, MCP, and command-handler contracts.
4. Produce Subagent E's WBS, P50/P90 calculations, assumptions, and separate
   engineering/AI/test/maintenance costs; mark unknown prices as UNKNOWN.
5. Reconcile the final recommendation with the above evidence and retain an
   explicit unresolved/blocked state if runtime logs or clean attribution are
   unavailable.
6. Do not mark `AUDIT_COMPLETE` or `DECISION_READY` while `TODO.md` Gate 0–2
   evidence remains unchecked and the independent review is FAIL.

## Conclusion

The available evidence supports the narrower conclusion that the current tree
contains a substantial runtime/control fork layered over AstrBot's native
pipeline, provider, tool, event, and response authorities. It does **not** yet
support a quantified option recommendation or a claim of broad compatibility.
The audit should remain `ARCHITECTURE_AUDIT_PARTIAL` (or `BLOCKED` if the missing
B–E artifacts cannot be produced), with no production-code changes made by this
review.
