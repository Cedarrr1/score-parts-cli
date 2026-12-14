# P2 harder real-work layout pilot v2

Eight new CC0 OpenScore works, absent from p2-real-v1, each with 128 ordered measures per part (previous pilot: 24). Four development and four evaluation work families. Source/native/export hashes, upstream commit and license evidence are retained in provenance.json and license/.

24 execution tasks: default wide-margin page target, an overcompressed starting layout, and a policy-bounded infeasible page target per work. Initial layouts and tool/budget constraints are shared across all arms. Tasks distinguish already-satisfied controls, page reduction, geometric recovery and bounded infeasibility.

Every source/part was rendered at all nine supported scale/margin combinations. Calibration records retain actual PDF/XML hashes, independent source-content and pypdf page rereads, hard checks and geometric findings. Bounds refer only to the supported finite layout policy; they are not musical or unrestricted engraving impossibility claims. Artifacts remain under output/p2b/calibration for audit; tools/audit_p2b_calibration.py rechecks them without rerendering.

64 authored routing cases contrast existing-part vs new extraction, transpose preservation vs pitch interpretation, geometric repair vs musical page turns, and mixed supported/unsupported requests. Development and evaluation wording differ; intent categories remain related. Routing compares D2 with legacy vs explicit scope context, with identical skill descriptions, bodies, tools and budgets. No label sets or calibration grid enter model observations.

Five execution arms isolate the prior four-arm comparison from a repeat-load acknowledgment factor. The ack arm permits at most one already-loaded acknowledgment per skill/reference and never reinjects its text; subsequent repetition stops. All arms share 12 domain calls, 3 modifications, 16,000 cumulative tokens and 21 controller turns. Strict remains the default; skills are unchanged.

Frozen data and runtime include Python/dependency versions. Historical P2-v1 artifacts/receipts remain unchanged; data-only audit is available, and the original source runtime is archived under docs/baselines/p2-v1-runtime.zip. A new runtime is not silently treated as the old experiment.

See construction-protocol.json, protocol.json and docs/P2B_PROTOCOL.md. Limitations: four test families, quartet excerpts rather than orchestral coverage, possible cut ties/extenders, authored labels without independent human agreement; geometric finding labels share product checker code, while content/identity/page-count evidence is independently reread.
