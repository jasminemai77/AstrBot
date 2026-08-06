# ASTRBOT_ARCHITECTURE_REALIGNMENT_AUDIT_REPORT

## 1. Executive Summary

The repository is no longer a compatibility-only enhancement. It is a **runtime fork with plugin-extension elements**: 31 current-diff core paths and 86 files in the branch-vs-upstream comparison introduce execution, provider, semantic, memory, and delivery control. Native AstrBot remains runnable and is still the runtime winner at `AstrMessageEvent.send`, `PipelineScheduler`, `ProviderManager`, `FunctionToolManager`, and `RespondStage`, but custom route/dispatcher/terminal layers create overlapping authorities.

The highest-risk boundary is event terminal vs delivery completion (23/25 CRITICAL). The prior overhaul TODO is incomplete, and the independent reviewer rejected the evidence package. Therefore this audit is **ARCHITECTURE_AUDIT_PARTIAL**, not decision-ready. No production code, tests, configuration, restart, canary message, or commit was changed by this audit.

## 2. Audit Scope and Limitations

Read-only source, Git, tests, TODOs, artifacts, and logs were inspected. Runtime evidence is historical; no new process was started. Token usage/pricing data is absent, so AI cost is `UNKNOWN`. The working tree is dirty with staged temporary database deletions and many untracked files; ownership cannot be proven from a clean commit.

## 3. Git and Upstream Baseline

`origin` = `https://github.com/AstrBotDevs/AstrBot.git`; `fork` = `https://github.com/jasminemai77/AstrBot.git`; branch `repair/iris-memory-root-reset`; HEAD `6ad9b08e8`; upstream `origin/master` `c6b2c65b0`; exact merge-base `c6b2c65b0`; HEAD is 3 commits ahead; nearest tag `v4.26.1-4-g6ad9b08e8`. Baseline confidence: ancestry HIGH, semantic version MEDIUM. Evidence: `SUBAGENT_A_UPSTREAM_AUDIT.md`.

## 4. Native AstrBot Architecture

Native authority chain: platform adapter creates `AstrMessageEvent` → `PipelineScheduler.execute` → `AgentRequestSubStage`/`run_agent` → native `AgentRunner` and `FunctionToolManager` → event result → `RespondStage` → `AstrMessageEvent.send`/platform adapter. `PluginManager` owns plugin lifecycle; `ProviderManager` owns provider registration and session/default selection. See `astrbot/core/star/star_manager.py:177`, `astrbot/core/provider/func_tool_manager.py:287`, `astrbot/core/provider/manager.py:31`, `astrbot/core/pipeline/scheduler.py:17`, `astrbot/core/astr_agent_run_util.py:116`, `astrbot/core/pipeline/respond/stage.py:19`, `astrbot/core/platform/astr_message_event.py:474`.

## 5. Current Custom Architecture

Custom modules add `CanonicalIntentFrame` and route planning (`astrbot/core/agent/route_execution_plan.py:49,272`), `RequiredToolDispatcher` (`required_tool_dispatcher.py:66`), model-tier policy, capability index, native-search interception, deterministic/layered memory, `PresentationResult`, stream/terminal ledgers, claim/completion guards, controlled outbound sender, and canary runtime paths. These are useful adapters only when advisory; several currently gate execution or delivery.

## 6. Authority Ownership Comparison

| Boundary | Native owner | Current owner | Result |
|---|---|---|---|
| plugin lifecycle | PluginManager | same + reload hooks | compatible |
| tool registration | FunctionToolManager | registry + MCP/memory reconciliation | overlap |
| tool execution | AgentRunner/FunctionToolManager | runner + RequiredToolDispatcher + ToolGateway | HIGH overlap |
| provider selection | ProviderManager | policy + runner fallback/lock | HIGH overlap |
| semantic intent | request/prompt path | CanonicalIntentFrame/route producer | advisory only if detached |
| reply result | event result | agent utilities + stages + plugins | multi-writer |
| delivery | event.send | ledgers/guards/bundle concepts | native still wins |
| terminal | event stop/pipeline cleanup | route consumed + claim + delivery states | CRITICAL overlap |
| fallback | native provider/runner fallback | route/native-search/dispatcher fallbacks | CRITICAL overlap |

## 7. State Machine Overlap Analysis

Five active machines were identified: native event/pipeline stop; route `CREATED→COMMITTED→CONSUMED`; runner retry/fallback/tool turns; shadow stream/terminal receipts; claim guard allow/deny. `CONSUMED` does not prove delivery. The ledger is explicitly shadow/in-memory and does not perform adapter I/O (`terminal_delivery.py:235,258`). Risk scores: event terminal 23/25 CRITICAL, fallback 23/25 CRITICAL, delivery commit 22/25 CRITICAL.

## 8. Custom Change Inventory

86 files differ from `origin/master...HEAD`; 31 current unstaged core paths are touched; no `data/plugins/*` files are in that comparison, but plugin contracts are affected through core registries. Classification: E0 1, E1 8, E2 10, E3 12, E4 10 (module-level, overlapping). Highest conflict modules: route plan, required dispatcher, runner, respond stage, event, provider manager/tool manager, terminal/stream delivery. Evidence: `SUBAGENT_B_CHANGE_INVENTORY.md`.

## 9. End-to-End Execution Paths

Ordinary/deep text remain native runner paths with policy overlays. Capability list/search/explain are behavior-changed by capability index and mandatory dispatcher. Native search is potentially broken: canary first failure `NATIVE_SEARCH_NOT_INTERCEPTED`. Generic tool calling has two dispatch authorities. Memory has deterministic and generic write origins. Reply cards and duplicate delivery are potentially broken at outbound binding. Evidence: `SUBAGENT_D_COMPATIBILITY_AUDIT.md`, `artifacts/qq-canary/2bc600bbfc964f22a28348075786c990/result.json`.

## 10. Plugin Compatibility

Direct `event.send`, event-result mutation, LLM tool registration, provider registration, background jobs, renderers, MCP tools, and command handlers were reviewed. Compatibility is `COMPATIBLE_WITH_ADAPTER` only where custom state is advisory. Direct sends and legacy result mutation can bypass bundle/ledger assumptions; reply-card rendering produced `DENIED_UNBOUND_USER_VISIBLE_OUTBOUND` in runtime evidence.

## 11. Upstream Upgrade Compatibility

Low-conflict adapters (capability read views, intent metadata, model-tier hints, trace logging) can follow upstream. High-conflict route execution, mandatory runtime, provider lock, terminal/delivery ownership, and runner interception will repeatedly conflict with changes to `AgentRequestSubStage`, `run_agent`, `ProviderManager`, `RespondStage`, and event sender contracts. Upgrade compatibility is currently UNVERIFIED for those boundaries.

## 12. Retain / Downgrade / Remove Matrix

| Module | Current class | Retain value | Upstream conflict | Cost | Recommendation |
|---|---|---:|---:|---:|---|
| Capability Index | E2 | High | Low | Low | retain as read-only view |
| CanonicalIntentFrame | E2/E3 | High | Medium | Medium | retain as advisory input |
| Semantic Router | E3 | High | High | Medium | constrain to pre-routing veto/metadata |
| RouteExecutionPlan | E4 | Medium | High | High | downgrade to trace/validated request metadata |
| RequiredToolDispatcher | E3/E4 | Medium | High | Medium | keep only capability-query handler |
| Provider Tier | E2/E3 | High | Medium | Low | retain request-level preference |
| Delivery/Terminal ledgers | E4 | Low/medium | Critical | High | remove authority; observe native send |
| Memory pipeline | E3/E4 | High | High | High | expose through native tools/hooks |

## 13–16. Options and Estimates

Planning rates R1/R2/R3 = 100/200/400 per human-hour; these are planning parameters, not market quotes. PERT uses `(low + 4×most_likely + high)/6`.

| Option | Meaning | P50 h | P90 h | Calendar (single/multi) | Initial engineering cost R1/R2/R3 |
|---|---|---:|---:|---|---|
| A | Keep current controlled runtime | 63 | 95 | 8–12d / 5–8d | 8k / 16k / 32k |
| B | Partial realignment | 190 | 280 | 25–35d / 12–20d | 24k / 48k / 96k |
| C | Full upstream realignment | 357 | 520 | 45–65d / 25–40d | 45k / 90k / 180k |
| D | Freeze permanent fork | 137 | 210 | 18–28d / 10–16d | 17k / 34k / 68k |

WBS and assumptions are in `SUBAGENT_E_EFFORT_ESTIMATE.md`. Twelve-month maintenance: A 220–360h, B 140–240h, C 80–160h, D 300–500h. AI cost: UNKNOWN; no trustworthy token/price logs were found. Token planning envelopes are estimates only, not billing.

## 17. AI and Engineering Cost Model

Engineering cost = human hours × planning rate. AI cost would be `input_tokens/1M×input_rate + output_tokens/1M×output_rate`; inputs, outputs, model, and rates are unavailable, so no fabricated dollar amount is reported.

## 18. Three / Six / Twelve Month Maintenance

| Option | 3m | 6m | 12m |
|---|---:|---:|---:|
| A | 60–90h | 120–180h | 220–360h |
| B | 40–70h | 80–130h | 140–240h |
| C | 25–45h | 50–90h | 80–160h |
| D | 80–130h | 170–280h | 300–500h |

## 19. Independent Review

SubAgent F status is FAIL: inventory, authority, compatibility, estimate method, cost model, and recommendation were all challenged. Eight findings were challenged, notably that route commit/consume precedes RespondStage delivery, native send and bundle/ledger flags overlap, provider lock is not proven single-authority, and runtime evidence contains legacy plus semantic paths. Evidence: `SUBAGENT_F_INDEPENDENT_REVIEW.md`.

## 20. Recommendation

Conditional recommendation: **B (partial realignment)** is the best resource-balanced target, but it is not approved for implementation by this audit. Short-term containment is A with strict observability and no new authority. C is the long-term compatibility ceiling but exceeds likely solo-project capacity. D is not recommended because 12-month maintenance is highest. Re-open decision only after a clean worktree inventory, delivery-boundary proof, native-search canary pass, and independent review PASS.

## 21. Decision Gate

`preferred_option=B`; `secondary_option=A`; `do_not_choose=D unless upstream freeze is intentional`; `confidence=LOW`; `decision_ready=false`.

## 22. Evidence Appendix

Primary evidence files: `SUBAGENT_A_UPSTREAM_AUDIT.md`, `SUBAGENT_B_CHANGE_INVENTORY.md`, `SUBAGENT_C_AUTHORITY_AUDIT.md`, `SUBAGENT_D_COMPATIBILITY_AUDIT.md`, `SUBAGENT_E_EFFORT_ESTIMATE.md`, `SUBAGENT_F_INDEPENDENT_REVIEW.md`, prior `docs/agent_work/unified_semantic_routing_overhaul/TODO.md`, `artifacts/qq-canary/2bc600bbfc964f22a28348075786c990/result.json`, `artifacts/qq-canary/2bc600bbfc964f22a28348075786c990/report.md`, and `artifacts/native-search-trace.jsonl`.

## Required Answers

1. Compatibility enhancement? **No; runtime fork with extensions.**
2. Distribution/Core/Runtime fork? **Runtime fork, with core-fork portions.**
3. Semantic Router overreach? **Yes where it stops/continues or selects execution; advisory use is safe.**
4. CanonicalIntentFrame? **Retain as advisory strategy input.**
5. Capability Index? **Retain read-only.**
6. Model Tier Policy? **Retain request-level preference.**
7. RouteExecutionPlan? **Downgrade to metadata/logging; remove terminal authority.**
8. Mandatory Tool Dispatcher? **Limit to capability-query handler; remove generic runtime authority.**
9. Provider Lock? **Canary/request-scoped only; do not make global authority.**
10. Delivery Ledger vs Router? **Keep observationally separate; native event/send owns delivery.**
11. Double authorities? **Tool execution, provider selection, result writing, delivery commit, event terminal, fallback, memory write.**
12. Shadow paths with side effects? **Route consume, claim/terminal guards, delivery ledgers, native-search fallback/legacy provider paths.**
13. Market plugin compatibility? **Adapters can remain compatible; direct send/result mutation/reply-card paths are potentially broken.**
14. Upgrade difficulty? **High for E3/E4; low-to-medium for read-only adapters.**
15. Highest retained value? **Capability Index, advisory intent frame, tier preference, observability/native search as extension.**
16. Highest maintenance cost? **Delivery/terminal authority, generic mandatory runtime, provider lock, permanent fork.**
17. First rollback? **Terminal/delivery authority, then generic dispatcher and provider lock.**
18. Minimum maintainable path? **B-lite: native pipeline/runner/provider/respond/send remain authoritative; custom layers advisory.**
19. Most stable long term? **C architecture direction, executed incrementally through B-lite gates.**
20. Best for current solo resources? **A short-term containment, B-lite target; full C is not currently resource-fit.**

## Final Result

```yaml
ASTRBOT_ARCHITECTURE_REALIGNMENT_AUDIT_RESULT:
  orchestration:
    todo_created: PASS
    subagents_created: 6
    production_code_changed: false
    restart_count: 0
    canary_message_count: 0
  baseline:
    upstream_identified: PASS
    upstream_ref: origin/master@c6b2c65b0
    merge_base: c6b2c65b0
    baseline_confidence: HIGH
  inventory:
    total_changes: 86
    core_changes: 31
    plugin_changes: 0
    authority_replacements: 10
    critical_conflicts: 5
  architecture:
    astrbot_compatible_extension: "35%"
    core_fork_percentage: "40%"
    runtime_fork_percentage: "25%"
    double_authorities: 11
    state_machine_overlaps: 5
    highest_risk_boundary: event_terminal_vs_delivery_commit
  retain:
    retain_modules: [CapabilityIndex, CanonicalIntentFrame, ModelTierPolicy, observability]
    downgrade_modules: [SemanticRouter, RouteExecutionPlan, RequiredToolDispatcher, ProviderLock]
    remove_modules: [DeliveryTerminalAuthority, generic mandatory runtime authority]
    undecided_modules: [layered_memory integration, reply-card bundle ownership]
  estimates:
    option_A_p50_hours: 63
    option_A_p90_hours: 95
    option_B_p50_hours: 190
    option_B_p90_hours: 280
    option_C_p50_hours: 357
    option_C_p90_hours: 520
    option_D_p50_hours: 137
    option_D_p90_hours: 210
  cost:
    option_A_cost_R1_R2_R3: [8000,16000,32000]
    option_B_cost_R1_R2_R3: [24000,48000,96000]
    option_C_cost_R1_R2_R3: [45000,90000,180000]
    option_D_cost_R1_R2_R3: [17000,34000,68000]
    ai_cost: UNKNOWN
    twelve_month_maintenance: {A: "220-360h", B: "140-240h", C: "80-160h", D: "300-500h"}
  recommendation:
    preferred_option: B
    secondary_option: A
    do_not_choose: [D]
    confidence: LOW
    rationale: "B preserves high-value advisory features while returning Runner/Event/Delivery authority to AstrBot; independent review must pass first."
  independent_review:
    status: FAIL
    challenged_findings: 8
    unresolved_questions: [clean ownership of dirty worktree, delivery-boundary proof, native-search canary pass]
  report_path: docs/agent_work/architecture_realign_audit/ASTRBOT_ARCHITECTURE_REALIGNMENT_AUDIT_REPORT.md
  todo_complete: FAIL
  status: ARCHITECTURE_AUDIT_PARTIAL
```
