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

