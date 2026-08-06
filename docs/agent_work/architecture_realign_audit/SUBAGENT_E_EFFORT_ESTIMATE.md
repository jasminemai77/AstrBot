# SUBAGENT_E_EFFORT_ESTIMATE

Read-only estimate based on upstream audit (`origin/master` merge-base available) and current working-tree evidence (41 tracked files changed, +8,338/-738 lines, plus many untracked agent/semantic/delivery modules and tests). Rates below are planning parameters, not market quotations.

## Assumptions

- 8 engineering hours per working day; PERT expected = `(low + 4*most_likely + high) / 6`.
- R1/R2/R3 engineering rates = 100/200/400 planning units per human-hour.
- Human-hour totals include review, regression tests, and runtime validation; AI-agent hours are not converted to currency.
- No trustworthy provider token logs or model price card were found; AI cost is therefore `UNKNOWN` (token envelopes are planning estimates only).

## WBS and schedule

| Option | WBS (summary) | Core engineering range (h) | P50 (h) | P90 (h) | Single-agent calendar | Multi-agent calendar | Restarts | Canary rounds |
|---|---|---:|---:|---:|---|---|---:|---:|
| A Keep current controlled runtime | Authority ADR/freeze; runtime hardening; plugin/regression checks; canary/docs | 40/60/100 | 63 | 95 | 8–12d | 5–8d | 1 | 2 |
| B Partial realignment | Return Event/Delivery authority; demote dispatcher/provider lock; retain capability/intent/tier/search/canary; adapters/tests; rollout | 120/180/300 | 190 | 280 | 25–35d | 12–20d | 2 | 3 |
| C Full upstream realignment | Native contract map; rewrite runner/pipeline/provider/tool ownership; rebuild features as plugins/hooks; restore event/delivery lifecycle; compatibility and migration | 220/340/560 | 357 | 520 | 45–65d | 25–40d | 3 | 4–6 |
| D Permanent fork | Fork/release process; security/runtime ownership; backport tooling; plugin contract tests; ops docs | 80/130/220 | 137 | 210 | 18–28d | 10–16d | 1 | 1–2 |

Estimated P50 human-hours including review/test/validation: A≈80, B≈240, C≈450, D≈170.

## Cost and maintenance

| Option | Initial engineering cost R1/R2/R3 | 3-month maintenance (h) | 6-month (h) | 12-month (h) |
|---|---|---:|---:|---:|
| A | 8,000 / 16,000 / 32,000 | 60–90 | 120–180 | 220–360 |
| B | 24,000 / 48,000 / 96,000 | 40–70 | 80–130 | 140–240 |
| C | 45,000 / 90,000 / 180,000 | 25–45 | 50–90 | 80–160 |
| D | 17,000 / 34,000 / 68,000 | 80–130 | 170–280 | 300–500 |

AI planning token envelopes (input/output, millions): A 1–3 / 0.3–0.8; B 3–8 / 1–2; C 6–15 / 2–5; D 2–5 / 0.5–1.5. `ai_cost_confidence=UNKNOWN`.

## Uncertainty and recommendation signal

Largest uncertainties are uncommitted diff ownership, runtime side effects in shadow paths, plugin contract breakage, upstream churn, test deficit, and human review throughput. Estimate confidence: `MEDIUM`.

For a personal-maintained project, B is the balanced recommendation; A is short-term containment, C is the long-term compatibility target when resources permit, and D is a last resort because 12-month maintenance is highest.

status=PASS
