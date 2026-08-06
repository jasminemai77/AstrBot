# ASTRBOT Unified Semantic Routing Overhaul

## Status legend

[ ] PENDING
[~] IN_PROGRESS
[x] PASS
[!] BLOCKED
[-] DEFERRED

## Gate 0 — Contract Freeze

[x] G0-01 Collect current runtime evidence — audit: two `apply_route` callers; lifecycle and dispatcher are unintegrated
[x] G0-02 Confirm route creation entry points — pre-plugin claim and normal handler both call `apply_route`
[x] G0-03 Confirm provider resolution entry points — resolver binding plus core provider selection/reselection boundary
[x] G0-04 Confirm FunctionToolManager execution entry point — resolution then `ToolGateway → FunctionToolExecutor.execute`
[x] G0-05 Confirm duplicate commit call source — second normal-route call is rejected, not reused
[x] G0-06 Freeze file ownership — B semantic module; C dispatcher; D lifecycle; E binding/roles; G shared integration only
[x] G0-07 Freeze acceptance contract — one commit/reuse/consume; tool once before primary reply; no fallback; one delivery

## Gate 1 — Parallel Implementation

[x] G1-01 Negation Scope — deterministic parser tests passed
[x] G1-02 Clause / Mixed Intent Parser — zero-execution evidence tests passed
[x] G1-03 External Intent Evidence — target plus freshness/source evidence passed
[x] G1-04 RequiredToolDispatcher — single Gateway dispatch contract passed
[x] G1-05 Tool Authorization — dispatcher requires planned FUNCTION_TOOL_MANAGER authority
[x] G1-06 RequiredToolResult — typed success/failure contract passed
[x] G1-07 Single Route Plan Commit — lifecycle commit/reuse tests passed
[!] G1-08 Plan Reuse / Consume — delivery-boundary terminality remains unresolved
[x] G1-09 Fingerprint Propagation — tool/provider validation tests passed
[x] G1-10 Provider Matrix Repair — exact matrix and collision assertions passed
[x] G1-11 LLM Call Role Classification — primary/native/sidecar role contract passed
[!] G1-12 Shared Integration — independent review rejected: terminal precedes Bundle/Send

## Gate 2 — Evidence Review

[x] G2-01 Focused Unit Tests — 90 selected tests passed
[x] G2-02 Integration Tests — 8 new cross-module tests passed
[x] G2-03 Compile — selected touched modules passed
[x] G2-04 Ruff — selected touched modules passed
[x] G2-05 Diff Boundary Review — selected diff check passed; unrelated global delivery changes excluded
[!] G2-06 Independent Reviewer — rejected lifecycle ordering and unregistered-tool exit
[!] G2-07 Runtime Test Manifest — blocked by Gate 2 rejection

## Gate 3 — Runtime Canary

[ ] G3-01 Single Foreground Restart
[ ] G3-02 Capability List
[ ] G3-03 Capability Search
[ ] G3-04 Capability Explain
[ ] G3-05 Standard Text
[ ] G3-06 Deep Text
[ ] G3-07 Standard Native Search
[ ] G3-08 Mixed Route Rejection
[ ] G3-09 Single Delivery Review
[ ] G3-10 Final Decision

## Final

[!] ROOT_CAUSE_CLOSED — rejected after two local integration repair rounds
[-] READY_FOR_PLUGIN_FUNCTION_EXPANSION — deferred pending delivery-boundary ownership review

## Delivery Boundary Ownership Repair

[~] DBO-01 Read-only ownership audit
[ ] DBO-02 RouteExecutionOutcome contract
[ ] DBO-03 Controlled failure conversion
[ ] DBO-04 Shared delivery-boundary integration
[ ] DBO-05 Added focused and integration tests
[ ] DBO-06 Independent review
[ ] DBO-07 Runtime Canary eligibility
