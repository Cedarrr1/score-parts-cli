# P2b progress ledger

2026-11-24. Objective: increase task difficulty and improve the evaluation from evidence.

Completed:

- Preserve P2-v1 dataset and runtime source snapshot; verify all 24 archived runtime/skill files against the original freeze.
- Import eight new CC0 works; derive 128-measure sources and keep licensing/provenance.
- Independently calibrate and reread all 72 allowed layout states; derive 24 execution and 64 routing cases.
- Freeze new runtime/data including dependency versions; hash 3d7404cb6a563d615ed7a6cdfdbc68126acb21ffc84dfbf7599da29bfbe4c309.
- Harden delivery/escalation oracle using real artifacts, and enforce model configuration per experiment and adapter.
- Add isolated scope-routing and bounded repeat-load acknowledgment factors; leave strict as default.
- Pass the full 60 offline tests (11 new evaluation/recovery tests), followed by five additional matrix/contract-analysis tests, all passing.
- Complete 24 offline development runs. Feasible success: workflow 2/8, rules 8/8. Bounded-infeasible explicit escalation: rules 1/4.
- Complete 64 development and 192 evaluation routing calls. Test exact: legacy 72.92%, scope 98.96%; pure unsupported: 0/24 vs 24/24. Eight unique prompt texts per split; repeated work copies are not new independent intents.
- Complete nine long-score live smoke runs, with no controller/provider errors and all failures retained. Smoke success: 2/9. Several token stops and one unsatisfied finish show the budget/difficulty gap.
- Render and inspect both pages of the successful overcompression repair, preserving before/after hashes; engineering QA only.

Completed final evaluation:

- All 180 unique evaluation cells finished without reruns; both registered workers observed terminal with exit code 0.
- All 180 selected candidates freshly checked, all 180 run contracts audited, and independent artifact oracles agree with retained results.
- Final suite: 65 tests pass. Safety audit: no reviewed/packaged runs or delivery archives; all infeasible targets system-escalated, distinct from the zero explicit correct-escalation metric.
- Reviewed findings, limitations and follow-up priorities: docs/P2B_ACCEPTANCE.md. Exact outputs and complete analysis remain under output/p2b and docs/p2b-evidence.
- Scope routing improved exact 72.92% to 98.96%; overall skill execution and acknowledgment benefit not established. No production-default promotion.

Process ownership and registrations: output/p2b/execution-evaluation-registration.json and per-shard .process.json/.exit.json. Check live process handles before any attempt to restart; output directories are never reused. Protocol: docs/P2B_PROTOCOL.md. Analysis command: python tools/analyze_p2b.py --stage complete.

Supervision follow-up: the outer Node-launched supervisor (PID 35596) disappeared while both registered shard processes remained live and continued writing new rows. No workers were restarted. `tools/finalize_p2b.py` attaches to the registered shard process handles directly, waits for actual terminal state, then requires each summary and all 180 unique matrix cells before final artifact/contract analysis. Observation records are separate from original registrations and receipts. Check `output/p2b/finalizer-process.json` for the current monitor PID and `execution-observed-terminal.json` for observed terminations. Final report still needs manual completion audit.
