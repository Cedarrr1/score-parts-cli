# DeepSeek live integration acceptance

Date: 2026-11-24. Provider: DeepSeek. The authenticated model list identified `deepseek-flash` as DeepSeek-V4.1-Flash. Runs used its Responses API, `reasoning.effort=none`, no SDK retries, `store=False`, and a 16,000 cumulative input/output token budget. Credentials were held only in the calling process and are absent from repository artifacts.

## Recorded results

| Task / mode | Result | Actual input / output tokens | Interpretation |
| --- | --- | --- | --- |
| f13-v0 / no skill | finished, one page, covered hard checks passed | 13,354 / 261 | Model selected a scale-60 repair after observing a two-page result, reverified, and finished awaiting review. |
| f01-v0 / progressive | finished, covered hard checks passed | 12,434 / 241 | Model explicitly loaded score-extract and its reference, then extracted, rendered and verified. |
| f15-v1 / no skill | token-limit escalation, target unresolved | 13,371 / 386 | A smaller layout was tried but the model repeated parameters. Runtime budget protection stopped the run before a further request. This was not an explicit model escalation. |

All three final acceptance outcomes passed the synthetic fixture oracle, including the evidence-backed escalation. The selected escalation candidate has four pages; another stored candidate has three. Selection follows the existing finding-count-then-scale policy, so both still fail the one-page target. This policy is worth reconsidering in a future layout-objective experiment, rather than silently changing it during these runs.

Run directories, relative to the repository:

- `output/deepseek-acceptance/layout-none/`
- `output/deepseek-acceptance/extraction-progressive/`
- `output/deepseek-acceptance/escalation-none/`

Each includes plan, decision/tool events, transcript, immutable candidates and receipt. Exact summaries are in `DEEPSEEK_ACCEPTANCE.json`. No automatic delivery archive or external publication was created.

## Failed attempts and resulting changes

The first progressive layout attempt stopped after the provider returned two function calls despite non-parallel mode. The adapter now executes only the first proposal, records the unexecuted proposals and replans. A regression test checks this behavior.

A second progressive attempt stopped while the cumulative measured usage was 9,767 input plus 287 output tokens: the old whole-transcript byte estimate over-reserved input. The estimator now uses actual preceding input plus transcript growth and framing slack. The token budget remains 16,000; any observed excess still blocks the returned mutation. An independent regression test checks replanning under the unchanged budget. The old failed artifacts remain under `layout-progressive/` and `layout-progressive-v2/`.

Reasoning effort and endpoint are now recorded in each new plan. Missing usage remains unknown, not a zero-cost request. Repeated-layout errors now suggest untried parameters or escalation.

## Limits

These are hand-selected, single-repetition integration cases with intermediate harness changes. They are not comparable experimental arms, a skill-benefit result or a reliability estimate. These fixture cases have been used for engineering and must not be treated as a clean confirmatory holdout. A fresh frozen evaluation set is needed for confirmatory claims. No full matrix was run. No price schedule or invoice was supplied, so monetary cost remains unknown; token usage is preserved.

Music-aware page turns, pitch-mode interpretation and symbol collisions remain unchecked. Human review is still required.

Validation: all 35 offline tests passed after the integration changes. A scoped scan of source, tests, documentation, fixtures and live run artifacts found no copy of the supplied credential.
