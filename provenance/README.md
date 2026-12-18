# Sources, policies, and reproduction boundaries

See [sources.json](sources.json) for versions and policy assignments, and [checksums.json](checksums.json) for SHA-256 hashes of every input.

- **DrugMechDB:** SuLab/DrugMechDB commit `aef224217071216748740c10faeb6db8e3f15901`. The full pinned source is compressed under `data/references/`. Its CC0 1.0 Universal dedication is retained in [licenses/DrugMechDB-CC0.txt](licenses/DrugMechDB-CC0.txt). Source: https://github.com/SuLab/DrugMechDB/tree/aef224217071216748740c10faeb6db8e3f15901.
- **TestHarness:** TranslatorSRI/TestHarness commit `1e5f7268305fcb08e550b9f4c2153c2ad6e471af`. Unmodified metric source is under `code/testharness/`; its [MIT license](licenses/TestHarness-MIT.txt) is retained. Only pure metric functions are extracted and executed; no upstream package installation is needed.
- **Path reconstruction:** `code/path_helpers.py` is the evaluator snapshot used in the original Shepherd experiment. It reconstructs the ordered chain from actual returned edges. The raw response bytes and reconstructed node sets are verified.
- **Queries:** saved CI run `20261216T015815Z`, `https://shepherd.ci.transltr.io/aragorn/query`, graph release `1.0.2`. Requests, responses and status metadata are included. Responses are losslessly gzip-compressed and verified against original hashes.
- **Normalization:** saved strict Node Normalizer responses, Babel `2026jul22`, with `conflate=false` and `drug_chemical_conflate=false`.
- **Graph lookup:** graph release `1.0.2`, build `388d8fe696cb`; complete scan of 1,766,267 graph nodes. All positive candidate records and complete lookup outcomes are included, including supplemental CI evidence for the bone-resorption ambiguity.

## Current analysis policy

All current results use normalization-first mapping with unique graph candidates only. Of the 212 source reference sequences, 165 have unique mappings for every node; five collapse distinct nodes onto one graph ID, leaving 160 usable sequences. Intermediate-only metrics exclude the three direct references.

The distinct-node table evaluates the full 440-ID source cohort under the same mapping policy. It does not require every node in an associated reference to map. Recovery remains Found / Mapped, with endpoints included.

## Historical evidence

The [source draft snapshot](reference-report.snapshot.txt), `data/graph-mapping/original-mappings.json`, and `expected-results/original-*` retain the earlier mixed-policy work for traceability only. They do not drive current calculations. The old draft omitted the ambiguous mapping and used an inconsistent intermediate denominator. Its original-graph results are superseded by the normalization-first report.

`expected-results/normalization-first-summary.json` and `distinct-node-reference.csv` validate recomputed counts; table values are calculated from the included evidence, not copied from those summaries.

## Scope

This reproduces the **frozen-results analysis**, not the live experiment. It reconstructs paths, replays mapping decisions, and recalculates node-presence, NDCG, exact-sequence and node-type results. The complete 4 GB graph and deployed service/model are not included. Negative graph lookups inherit the recorded complete-scan evidence; they cannot be independently re-scanned without the full graph. Historical absolute paths in provenance are descriptive only and are never used by `reproduce.py`.

Biological identity review remains pending. The graph may group proteins with genes or merge chemical forms. Node presence does not prove a mechanism, and absence in the top 500 does not prove absence from the graph. Original graph provenance and attribution remain in the saved response records; no blanket license is asserted for third-party graph evidence.
