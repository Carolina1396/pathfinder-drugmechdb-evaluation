# Pathfinder–DrugMechDB evaluation

A  self-contained analysis of the saved **100-pair ARAGORN Pathfinder evaluation**.

## Reproduce

Python 3.11+ is sufficient; no extra packages or network access are needed for the CLI. Run from this directory:

```sh
python3 reproduce.py
python3 reproduce.py --check
```


## One mapping policy

Every metric uses **normalization-first mapping**: the saved Node Normalizer preferred ID plus all equivalents are searched against graph IDs and aliases; exactly one graph candidate is required.

Reference and one-/two-node asset metrics use **160 usable sequences** (157 multihop and 3 direct). References with missing or ambiguous mappings, collapsed nodes, or incompatible saved query endpoints are excluded.

The distinct-node table covers all 440 source IDs across the 100 pairs. **Recovery = Found / Mapped** includes endpoints and can assess an individual mapped node even when its full reference is unusable. Intermediate-node assets exclude endpoints.

## Layout

```text
README.md                 Start here
analysis.ipynb            One notebook
reproduce.py              One calculation engine
data/
  references/             Pinned source, fixed cohort, reference paths
  normalization/          Saved Node Normalizer responses
  graph-mapping/          Normalizer-to-graph candidate evidence
  queries/                Requests, compressed responses, status metadata
results/
  report.md               Generated report
  tables/                 CSV versions of report tables
  details/                Per-node, per-reference and per-asset evidence
provenance/               Versions, checksums, reference draft, licenses, pinned metric code
tests/                    Metric boundary checks
```


## ARAX comparison

The same frozen cohort, requests, normalization-first mappings, and 160 usable reference sequences are evaluated against Shepherd's ARAX Pathfinder worker.

- [ARAGORN–ARAX comparison report](runs/arax-ci-20261218T232533Z/report.md)
- [One notebook for both analyses](analysis.ipynb)
- [ARAX query outcomes and timings](runs/arax-ci-20261218T232533Z/analysis/queries.csv)

Rebuild the comparison offline:

```sh
python3 compare_arax.py --run runs/arax-ci-20261218T232533Z
python3 compare_arax.py --run runs/arax-ci-20261218T232533Z --check
```

The fixed-benchmark results retain all 160 references and all 353 one-node / 730 two-node assets. Unavailable responses contribute zero to these end-to-end scores, while query errors, successful empty results, and mapping exclusions are reported separately. A second comparison uses only pairs with compatible successful responses from both workers. The distinct-node table retains all 440 source IDs and uses Found / Mapped.

The ARAX API currently omits graph-release metadata. Endpoint IDs and overlapping graph-equivalence records are checked against the frozen evidence, but complete graph-version parity is unconfirmed. The runs also occurred on different dates.

### Collect a new ARAX run

This command sends live requests; use a new UTC timestamp for each independent run. It reuses the saved 98 query-ready requests, with concurrency two, a 330-second client timeout, and no automatic retries. The other two pairs remain preparation exclusions.

```sh
python3 collect_arax.py --run runs/arax-ci-YYYYMMDDTHHMMSSZ --pairs pair-025 pair-032 pair-057
python3 compare_arax.py --run runs/arax-ci-YYYYMMDDTHHMMSSZ --inspect
# After inspecting the pilot, collect the remaining requests:
python3 collect_arax.py --run runs/arax-ci-YYYYMMDDTHHMMSSZ
python3 compare_arax.py --run runs/arax-ci-YYYYMMDDTHHMMSSZ
```

Collection resumes only requests without a saved outcome; it does not overwrite responses or retry failed requests. Each run contains frozen input snapshots, exact requests, complete compressed responses, logs, timing/status metadata, checksums, per-reference/asset/node results, and a generated report.
