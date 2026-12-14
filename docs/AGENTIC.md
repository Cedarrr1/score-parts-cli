# Agent research CLI

The first agent release adds independently verified, on-disk candidates and bounded dynamic tool selection. The desktop workflow remains available. This is a synthetic pilot implementation, not evidence that agents or skills improve musical delivery.

## Install and offline run

From the repository root, use Python 3.10+:

```powershell
python -m pip install -e ".[agent]"
score-parts-agent benchmarks/pilot-v0/f01-v0.musicxml --part P1 --output output/first-run --controller workflow
score-parts-agent benchmarks/pilot-v0/f13-v0.musicxml --part P1 --max-pages 1 --output output/layout-rules --controller rules
```

Output directories must be new. Existing runs are never overwritten. Part selection uses a declared ID, not a potentially ambiguous name. The default controller is the offline workflow; `rules` is a fixed-search baseline, not a simulated language model.

Every successful extraction creates candidate MusicXML. Rendered candidates also contain PDF, parameters, source identity, tool version, hashes and independent verification. `plan.json`, `events.jsonl`, `transcript.json`, `receipt.json` and `report.md` describe the run. A receipt remains `review_required` even when all covered checks pass. No run automatically uploads pages or creates a delivery archive.

## Independent verifier

```powershell
score-parts-verify --score benchmarks/pilot-v0/f01-v0.musicxml --part output/first-run/candidates/c000/part.musicxml --part-id P1 --pdf output/first-run/candidates/c000/part.pdf --json
```

Exit codes: 0 = covered hard checks passed, 1 = confirmed hard failure, 2 = invalid input/check execution failure. Warnings and a successful exit do not establish full musical correctness.

Version 1.0 compares ordered per-measure XML after ignoring namespaces, attribute order, formatting-only whitespace, `print`, measure `width`, and `default-x/default-y/relative-x/relative-y`. All other content is conservative: semantically equivalent rewrites can fail. It preserves note order, voice/staff, duration, attributes, transpose, directions and notations; it is not an OMR or concert/written pitch interpretation verifier. Differences include measure index, source number and an XML location.

PDF checks cover readability, A4, page count, ink boundaries, sparse last pages and labels. Header-only pages fail the score-content check. The exclusion assumes this application's generated 50-point header band. Arbitrary externally engraved PDFs may need a different policy. `page_turn_review` is a legacy geometric hint, not a musical page-turn judgment, and does not count as a geometric repair target.

Coverage explicitly leaves musical page turns, symbol collisions and pitch-mode interpretation `not_checked`. XML fidelity does not prove that a renderer displayed every symbol correctly.

## Real model controller

```powershell
$env:SCORE_PARTS_API_KEY = "YOUR_KEY"
$env:SCORE_PARTS_MODEL = "YOUR_TOOL_CAPABLE_MODEL"
# Optional: a service implementing the Responses function-call protocol.
# $env:SCORE_PARTS_BASE_URL = "https://your-service.example/v1"
score-parts-agent benchmarks/pilot-v0/f13-v0.musicxml --part P1 --max-pages 1 --output output/layout-agent --controller agent --skills progressive
```

`OPENAI_API_KEY` and `OPENAI_MODEL` are accepted fallbacks. Missing configuration fails explicitly before creating a model run. Credentials are not written into artifacts. The model receives symbolic task information, local tool observations and skill content; do not use private scores unless this transfer is authorized. The existing page-image review service is separate and its consent behavior is unchanged.

The adapter uses the OpenAI Python SDK's Responses API with retries disabled. It requests non-parallel calls. If a compatible endpoint still returns multiple proposals, only the first is executed; unexecuted proposals are recorded and the controller replans from the new observation. A merely Chat-Completions-compatible endpoint is insufficient. Provider/model-specific incompatibility is surfaced as `controller_error`, not silently routed to another model. API parsing and accounting are tested with mocked SDK responses; this does not count as live model validation.

Controllers share six domain tools: inspect score, extract part, render, verify, inspect layout and apply a layout patch. Candidate IDs are resolved by the runtime; model-supplied filesystem paths are rejected. Write operations support dry-run. An applied layout patch creates a child candidate and automatically reruns all covered checks.

Limits: 12 domain calls, 3 modifications, at most one load of each of the 3 skill bodies and references, and 16,000 cumulative input+output tokens by default. Two modification candidates without improvement stop the search. Repeated identical actions in the same state also stop. Allowed scales are 70/65/60 and symmetric side margins are 12/15/18 mm. Changing scale now changes virtual page area relative to the legacy default of 70; scaling SVG alone would have been canceled by the existing A4 normalization.

Candidates rank by hard validity, actionable finding count, page-limit excess, then largest scale (policy v2). Initial layout is common to all arms. No controller can edit note content, the verifier or review flags. Source and candidate changes outside tools invalidate the run's final checks. A budget stop may retain a good verified candidate; unresolved targets escalate.

The runtime uses UTF-8 byte length for its initial input allowance. Subsequent allowances use the preceding actual input usage plus the byte growth of the append-only transcript and framing slack, without assuming a shared tokenizer across providers. It reserves output space before a call and accounts for actual returned usage afterwards. Provider overhead can still exceed the allowance; excess is logged and no returned mutation is executed. This policy can stop earlier than an exact tokenizer and must remain fixed across compared model arms.

`none` exposes neither skill names nor loading tools. `progressive` exposes descriptions and requires explicit body/reference loads. `full` includes all bodies and references. `hybrid` adds a short common rule to the index and otherwise loads progressively. The three executable skills are score-extract, qa-triage and layout-repair. D1/D2/D3 vary descriptions while keeping bodies and tool capabilities fixed.

Optional `--prices rates.json` accepts nonnegative `input`, `cached`, `output` USD-per-million-token rates. Input usage includes cache reads; the calculation subtracts cached input before applying the uncached rate. Cache writes remain unknown if the SDK does not report them. Missing prices or cache usage leave cost unknown. Calculated usage cost is an estimate under supplied rates, not an invoice. Credentials, retries and provider pricing are never guessed.

## Explicit delivery

After reviewing the chosen candidate and unresolved findings:

```powershell
score-parts-agent-bundle output/layout-agent --confirm-review
```

Packaging rechecks the source identity, candidate hashes and independent verifier. Hard failures block packaging. Confirmed soft findings remain in the receipt. The ZIP contains the selected XML/PDF, receipt and run report; it excludes source scores, prompts and raw event logs. Existing archives are versioned. A separate `delivery.receipt.json` (or versioned equivalent) records packaging; the original run receipt, plan, candidates and logs remain unchanged. The original batch bundler also rejects known hard-error findings; old batch files remain readable but are not retroactively declared independently verified.

## Frozen pilot and experiments

`benchmarks/pilot-v0` contains generated inputs, hidden fixture facts, task labels and a matrix hash. Reproduce it in a new directory:

```powershell
score-parts-bench generate --output output/generated-pilot
score-parts-bench execute --dataset benchmarks/pilot-v0 --output output/offline-smoke --arms workflow rules --split development --repeats 1 --limit 2
```

The execution set has 24 extraction and 16 geometric layout tasks. Development and evaluation each contain 12 extraction and 8 layout tasks, grouped by source family. Some extraction tasks deliberately request an unavailable part; some layout targets are infeasible. Correct escalation requires input-rejection evidence or an independently checked unresolved page limit; a network error or immediate unsupported claim is not a successful escalation.

The fixture oracle compares generated musical facts independently of verifier hashes, checks source identity, and reads PDF page count separately. It is still synthetic and does not establish real orchestral coverage. Read the fixture audit alongside results. Hidden fixture facts are not included in model observations. Independent tests inject wrong notes/octaves/durations, missing measures, duplicate parts, missing transpose and header-only PDF.

```powershell
# Explicit paid model calls; validate provider/model and budget before starting.
score-parts-bench execute --dataset benchmarks/pilot-v0 --output output/execution-pilot --split evaluation --repeats 3
score-parts-bench routing --dataset benchmarks/pilot-v0 --output output/routing-pilot --split evaluation --repeats 3
```

The full execution matrix is 4 arms × 40 tasks × 3 repeats = 480 runs. The default evaluation-only command runs 240. The full routing matrix is 3 descriptions × 2 library conditions × 80 tasks × 3 repeats = 1,440 runs; evaluation-only runs 720. Development and evaluation are reported separately. Each model run starts a fresh conversation and has no persistent memory. A repeat number is an index, not a promise of API seed determinism.

Routing uses explicit `select_skills` calls and then loads selected documents. The single-skill condition is supplied by the task labels and is an oracle recognition condition, not autonomous selection. The three-skill condition evaluates selection. Multiple required skills are valid; forbidden selections, not mere multiple loads, are errors. The output reports exposed/selected/loaded sets and per-skill TP/FP/FN/TN, precision, recall, macro-F1 and exact-set success. Compliance and execution remain `not_measured` in this routing-only experiment. Request failures are separately recorded.

Execution summaries macro-average task success and estimate pass^3 as C(s,3)/C(n,3), not pass@3 or the cube of aggregate pass@1. Three repeats are sufficient; fewer leave pass^3 unknown. Paired differences use 10,000 family-cluster bootstrap samples and report gains/regressions. Small pilot intervals are exploratory. Timing, usage and known costs remain available in individual receipts and rows.

Full injection-strategy, script-vs-text, cross-model and learned-skill experiments are not run by this pilot. The runner exposes injection modes for later controlled matrices. No effect-size claim, statistical power claim, live-model success or musical page-turn capability is implied by passing the offline suite.

## Validation

```powershell
python -m unittest discover -s tests -v
```

Tests cover the existing product, verifier mutations, header-only pages, restricted/dry-run tools, immutable candidates, repeated actions, no-progress stops, token overrun, skill/reference loads, live-adapter response parsing without network, packaging confirmation/tampering, deterministic family splits and pass^3 statistics. Live model acceptance is separate from the offline suite; the DeepSeek integration run is documented in DEEPSEEK_ACCEPTANCE.md.

Initial offline validation record (2026-11-24): the full 32-test suite passed, followed by one additional passing missing-usage regression test and focused reruns after final accounting/prompt changes. All three skill validators passed. The wheel includes all six skill/reference files and the new CLI entry points. A hand-selected two-task, one-repeat workflow/rules check confirmed successful page reduction and evidence-backed escalation; these are not statistical results. Independent CLI verification of the repaired one-page candidate passed. At that stage, credentials were unavailable. The subsequent DeepSeek acceptance is recorded separately; the full paid matrix remains unrun.

## DeepSeek configuration and live acceptance

The user-provided key was used only in transient process environment variables; it is not saved in repository files. For a future session, supply credentials in your own process:

```powershell
$env:SCORE_PARTS_BASE_URL = "https://api.deepseek.com"
$env:SCORE_PARTS_MODEL = "deepseek-flash"
$env:SCORE_PARTS_REASONING_EFFORT = "none"
$env:SCORE_PARTS_API_KEY = "YOUR_DEEPSEEK_KEY"
score-parts-agent benchmarks/pilot-v0/f01-v0.musicxml --part P1 --output output/deepseek-extract --controller agent --skills progressive
```

Model IDs were verified through the authenticated models endpoint on 2026-11-24. The selected integration configuration uses the Responses protocol and non-thinking mode with `store=False`. `SCORE_PARTS_REASONING_EFFORT` is optional; when unset, the provider default applies. Reasoning configuration, endpoint and model are recorded without credentials in plan.json. Changing this configuration changes the experimental condition.

[Live acceptance report](DEEPSEEK_ACCEPTANCE.md) records successful extraction with loaded skill/reference, successful two-to-one-page repair without skills, and an unresolved page target escalated by the token guard. Failed early adapter and budget-estimator attempts are retained. These selected single runs do not estimate skill effectiveness.

## Reliability update (2026-11-24, P0/P1)

The pre-change harness, tool definitions, file hashes, limits and recorded model configuration are frozen in `docs/baselines/pre-reliability-20261124.json`. This is an engineering baseline, not a new evaluation result. Historical acceptance records retain their original meaning and policy.

Verifier 1.1 records `max_pages` and `page_excess`. Ranking uses finding count, excess pages, then larger scale, so an equally flagged three-page result wins over four pages. Improvement and no-progress use the same objective. Layout deduplication uses XML content hash, scale and margin across parents; an `E_REPEAT_ACTION` observation ends the run without another model request.

Receipts expose `termination_kind`: model escalation, controller escalation, budget stop, runtime stop, execution error, input rejection or completed. `status=escalated` still means human attention is required; it does not imply a model made an infeasibility decision. Execution scoring only credits explicit escalation with unresolved-target evidence, or independently confirmed input rejection. Budget/no-progress stops are not correct escalation successes. Summaries report termination counts and model-initiated correct escalation separately. Do not compare old and new success rates without rescoring under a common policy.

For relocated historical runs, explicitly choose a source override or root mapping:

```powershell
score-parts-agent-bundle output/layout-agent --confirm-review --source-override D:/scores/source.musicxml
score-parts-agent-bundle output/deepseek-acceptance/layout-none --confirm-review --path-map ../migration-path-map.json
```

Both routes require the original source SHA-256 and fresh candidate verification. A mapping only relocates paths beneath its declared old root. Packaged receipts record original/resolved source, source hash, original receipt/plan hashes and (when used) mapping hash. Historical paths in candidates and logs are evidence and are never rewritten. The original run receipt remains the generation record; the new sidecar and ZIP receipt record review and packaging.

P2 remains gated on fresh, licensed source material, work-family-separated development/holdout splits and a frozen protocol. Start with description/multi-skill routing, then compare the four execution arms with fixed tools and budgets. Existing pilot and live-acceptance cases remain development examples. No new paid matrix or musical-domain expansion is included in P0/P1.

## P2 real-work excerpt pilot

`benchmarks/p2-real-v1` freezes six CC0 OpenScore quartet excerpts, 18 execution tasks and 48 routing cases, with work-family development/evaluation separation. `score-parts-bench freeze/validate` pins and checks dataset files, runtime code, tool schemas and skills before paid execution. Existing pilot cases remain development examples.

Routing supports `--descriptions D1 D2 D3`, `--libraries three`, `--token-budget` and optional `--prices`. Execution supports the same token/pricing options and `--description` so a development-selected description stays fixed across agent arms. Each routing request saves its prompt, tool schema, returned action, measured usage and credential-free configuration. Costs calculated from supplied prices remain estimates.

The P2 protocol is in `P2_PROTOCOL.md`; the completed-run evidence and limitations are recorded separately in `P2_ACCEPTANCE.md`. Dataset/runtime changes require a new registration, rather than silently replacing the old freeze. The current execution set measures extraction/rejection; it does not establish geometric repair, musical page-turn or orchestral delivery effectiveness.

## P2b harder-layout experiment

`benchmarks/p2-hard-v2` adds new 128-measure real-work sources, exhaustive nine-layout calibration, independently reread escalation artifacts and task-level difficulty strata. The protocol is in `P2B_PROTOCOL.md`. Dependency/Python versions and registered model configuration are actively checked. Historical P2-v1 data-only validation uses `score-parts-bench validate --dataset benchmarks/p2-real-v1 --data-only`; executing an old dataset under a changed runtime remains blocked.

`--routing-policy scope` tests an explicit tool-capability boundary context against the unchanged D2 index. `--load-policy idempotent` allows one already-loaded acknowledgment per document without reinjection or extra budget; strict remains default. The optional `agent-progressive-ack` benchmark arm isolates this policy from the unchanged progressive arm. Primary escalation scoring rereads actual XML, metadata and PDF rather than trusting receipt claims; calibrated infeasibility additionally requires all nine supported states to exceed the target.

## P2c experimental context (2026-11-25)

`score-parts-agent --context-mode history_state|projection_state` enables an explicit experimental context. Default `legacy` remains unchanged. Both experimental modes expose the same current state card and remaining cumulative tokens, domain calls, modifications and controller requests. Projection preserves loaded skill/reference text, every candidate and attempted layout, recent observation and repeat-guard action memory. Exact model inputs and state hashes are stored under each run's `model-inputs/`; full audit transcript/events remain separate.

Use `docs/P2C_PROTOCOL.md` and its hash-frozen JSON specifications for research runs. `tools/run_p2c.py register` records the new runtime, scripts and interleaved four-condition development schedule; `execute` refuses drift and prevents automatic restarts. `tools/summarize_p2c.py` audits actual input snapshots, resource/usage bookkeeping, matrix coverage and independent artifacts before reporting success. These modes do not change skill contents, 16k token cap or termination rules. Old P2b runtime is archived; validate historical datasets with `--data-only` after runtime changes.

## P2d registered static-delivery probe (2026-11-25)

`tools/cost_ledger.py` reconciles exact local estimator bytes separately from provider-metered tokens. `tools/run_p2d.py register` and `tools/supervise_p2d.py experiment` provide a separately frozen 72-cell development full/progressive comparison; historical P2c scripts remain immutable. The supervisor persists terminal status independently of the interactive kernel. See P2D_PROTOCOL.md and P2D_ACCEPTANCE.md. The completed probe passed engineering audits and 80 tests, but failed the candidate adoption gate due to an initially-satisfied control regression. Default runtime behavior and tool/skill contents remain unchanged.

## P2e budget policies and preloaded visibility (2026-11-25)

Full mode now defaults to `--tool-visibility preloaded`: all existing body/reference text remains available and both already-completed load operations are hidden. `--tool-visibility legacy` explicitly preserves the historical interface for replay. None and corrected full expose the same eight tools. Unknown/unoffered operations are rejected, while repeat-layout and no-progress safeguards remain unchanged.

The default `--budget-mode tokens` retains the existing cumulative-token cap. Optional `--budget-mode economic --prices PRICES_JSON --cost-limit-usd AMOUNT --token-budget RAW_CAP` additionally enforces a fixed USD policy and the independent raw-token cap. Rates are input/cache/output USD per million tokens, with keys `input`, `cached`, `output`; cached input is already included in total input. Future requests reserve all estimated input at the miss rate; actual metered cache hits are charged afterwards. Incomplete/invalid usage fails closed. These policy USD values are not an invoice. API credentials remain environment-only, never in PRICES_JSON.

Receipts retain `termination_kind` and add `termination_detail` to distinguish token/cost estimate guards, actual overrun, domain-call/controller-step limits, repeat/no-progress protection and explicit finish/escalation. Experimental context cards show active raw resources and optional policy balances. Model-input snapshots, cumulative metering and final independent validation remain available.

The completed 144-cell concurrent none/full × tokens/economic study is recorded in P2E_PROTOCOL.md and P2E_ACCEPTANCE.md. Corrected full produced no repeat-load stops, but none-economic had the better exploratory repair results. Production defaults are not switched to full or economic mode; fresh work-family and part-balanced holdout validation is still required. See P2E_ARCHITECTURE_DECISION.md for the resulting architecture choice and next research boundary.


## P2f isolated finish and knowledge representation probes (2026-11-25)

The default API/CLI benchmark behavior keeps cumulative tokens, legacy finish, and duplicate full knowledge. Explicit `--finish-policy validated` returns `E_TARGET_UNMET` when finish is proposed without a candidate meeting covered geometric goals. One corrective opportunity uses the same remaining budgets; a second unresolved finish stops. Successful finish and modification-repeat safeguards are retained. This is an experimental policy; it does not certify musical correctness.

Explicit full-only `--knowledge-placement system_only` retains original skill bodies and references in the system message while the state card lists names and `location=system`. It removes document duplication, without rewriting knowledge or exposing loading tools.

`--profile benchmark` is the default CLI entry and selects 16k tokens unless overridden. Explicit `--profile product --prices PRICES_JSON --cost-limit-usd AMOUNT` selects economic policy with a 64k raw safety cap; missing prices or monetary cap is rejected before creating output. `--budget-mode` and `--token-budget` can override profile defaults. This is an agent CLI entry; the desktop does not yet invoke it. Policy fees are estimates at supplied rates, not provider invoices.

P2F_PROTOCOL.md freezes an archived-runtime bridge, offline reservation calibration, bounded finish feedback, and a separate concurrent full representation probe. These are development experiments. No automatic production adoption or rewritten historical evidence follows from their results.


## P2g failure-signature repair controller (2026-11-25)

Use `score-parts-agent INPUT --part P1 --output NEW_RUN --controller repair --repair-strategy routed`. Strategies are `routed`, `rules`, `model`, and `rule_once_then_model`. Python callers use `run(..., controller="repair", repair_strategy="routed")`. Old workflow/rules/agent defaults retain their behavior.

All four repair strategies automatically extract and render the initial candidate, including independent verification. These two domain calls and their runtime count toward the same run. `routed` fixes its initial executor: page-limit-only findings use rules; geometric-only and mixed page/geometric findings use the no-skill model. Unknown findings or verification failures stop for review. The sequential comparator permits one rule modification before an unmet handoff; it does not refresh budgets or protections.

This controller supports only none skills, fixes context to history_state, and uses the bounded unmet-finish contract. It creates the model adapter only when the model branch is reached. A successful covered-goal verification ends repair without another API request, with `completion_actor=runtime`; it still requires human review and is not model-initiated completion.

The shared caps are 12 domain calls, three modification candidates, 21 repair decisions, and the chosen token/money policy. `repair_decisions` counts both rules and model calls; `controller_calls` counts only actual model requests. For this new controller the state-card `remaining_controller_requests` field reflects remaining repair decisions. Bootstrap and final read-only verification are outside repair decisions; bootstrap counts as two domain calls, while final verification is separately logged. All elapsed time is recorded. Exhausting three modifications or rule options is not proof that all nine layouts are infeasible.

New events include dispatch, failure_signature, handoff with resource snapshots, and final_verification. Receipts add repair_strategy, initial_signature, final_actor, completion_actor and repair_decisions. Raw observations retain real timestamps; cross-strategy bootstrap checks exclude only those timestamps, and actual model inputs are audited in full.

P2G_PROTOCOL.md describes the frozen 144-cell development comparison. No desktop integration, automatic packaging, skill-content change or new musical coverage is implied.
