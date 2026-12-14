# P2 real-work excerpt pilot v1

Six real string quartets from OpenScore String Quartets (CC0), pinned at upstream commit `2614b0b2958dd1ce3f52e172a43e5f4d0e29570f`. Full native scores were downloaded and exported locally with MuseScore 4.7.5; the first 24 ordered measures of each of the four parts form each frozen input.

- Development: Beethoven Op.18 No.1, Mozart K.387, Mendelssohn Op.12.
- Evaluation: Haydn Hob.III24, Schubert D.703, Borodin No.1.
- 18 execution tasks: two declared-part extractions and one missing-part rejection per work.
- 48 authored routing cases: eight skill combinations/unsupported requests per work; required/optional/forbidden labels are explicit.
- Exact source paths, upstream commit, native/export/excerpt hashes, conversion tool hash and derivation are in `provenance.json`. Upstream license, README and citation are retained under `license/`.
- `protocol.json` specifies phase order, description selection, limits and limitations. `freeze.json` pins every dataset file and the runtime/skills/tools. Runners validate it before output creation or model calls.

This is an exploratory real-work **excerpt** pilot, not full orchestral validation. Public works may be present in model training. Family separation prevents within-project leakage; it does not establish uncontaminated training data. Routing shares intent templates across works. Correctness is relative to exported MusicXML, not a professional check against a historical edition. Layout effectiveness remains outside the execution task set; layout intent recognition is included in routing.

Existing pilot-v0/live acceptance cases are excluded. Development results may inform description selection; evaluation must not be used to tune the frozen harness. See `docs/P2_PROTOCOL.md` for commands and data acquisition details.
