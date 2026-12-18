# ARAGORN vs ARAX Pathfinder: DrugMechDB comparison

Generated offline from saved CI responses. Both workers are evaluated with the same frozen normalization-first mappings and the same requests.

ARAGORN run: `20261216T015815Z`. ARAX started: `2026-12-18T23:25:33.985035+00:00`. Frozen mapping graph release: `1.0.2`. ARAX responses may omit release metadata; this prevents confirming complete graph-version parity.

The cohort contains 100 pairs and 212 source references; 98 pairs have query-ready endpoints. The fixed benchmark contains 160 usable references: 157 multihop and 3 direct. It is not reselected after seeing ARAX responses.

## Query outcomes

| ARAX outcome | Pairs |
|---|---:|
| preparation_excluded | 2 |
| success_with_paths | 98 |

Preparation exclusions, transport/HTTP/service errors, incompatible responses and successful empty results are distinct. Full requests, responses and logs are retained in `queries/`. No automatic retries were made.

## Fixed benchmark

**Unavailable or incompatible query responses contribute zero to these fixed-denominator scores.** These scores include operational completion as well as recovery; errors are not evidence of biological absence. A successful-query-only comparison follows.

| Metric | ARAGORN | ARAX |
|---|---:|---:|
| Any intermediate per reference | 130/157 (82.8%) | 130/157 (82.8%) |
| All expected nodes on one path | 5/160 (3.1%) | 5/160 (3.1%) |
| Exact ordered sequence | 3/160 (1.9%) | 0/160 (0.0%) |
| Exact multihop sequence | 0/157 (0.0%) | 0/157 (0.0%) |
| Exact direct sequence | 3/3 | 0/3 |
| 1-node assets | 113/353 (32.0%) | 119/353 (33.7%) |
| 1-node mean NDCG@500 | 0.0895 | 0.1460 |
| 2-node assets | 9/730 (1.2%) | 25/730 (3.4%) |
| 2-node mean NDCG@500 | 0.0021 | 0.0078 |
| Full-reference node-presence mean NDCG@500 | 0.0226 | 0.0205 |

The first qualifying path contributes `1/log2(rank+1)`; absence in the top 500 contributes zero. Scores are averaged over assets, including zeroes. Returned paths are ordered by each worker’s score using the pinned TestHarness ordering; ties preserve response order. No cross-worker score magnitudes are compared.

## Pairs with compatible successful responses from both workers

98 pairs contribute. Both columns use the exact same subset; this conditional comparison excludes operational failures and must not replace the fixed benchmark.

| Metric | ARAGORN | ARAX |
|---|---:|---:|
| Any intermediate | 130/157 | 130/157 |
| Exact sequence | 3/160 | 0/160 |
| 1-node assets | 113/353 | 119/353 |
| 2-node assets | 9/730 | 25/730 |

## Returned path lengths

| Hops | Usable reference sequences | ARAGORN top-500 paths | ARAX top-500 paths |
|---|---:|---:|---:|
| 1 | 3 | 93 | 0 |
| 2 | 3 | 91 | 0 |
| 3 | 24 | 3642 | 3059 |
| 4 | 27 | 44710 | 45521 |
| 5 | 44 | 0 | 0 |
| 6 | 26 | 0 | 0 |
| 7 | 27 | 0 | 0 |
| 8 | 6 | 0 | 0 |

A reference cannot match exactly when its hop count is absent from the returned set. These are observed path lengths, not a claim about all paths available in either graph.

## Distinct-node recovery

This table uses all 440 original source IDs, including endpoints, rather than only nodes in complete usable references. Recovery = Found / Mapped; all 412 uniquely mapped IDs remain in the denominator. A hit must occur in a compatible successful response for an associated pair.

| Source node type | Expected | Mapped | ARAGORN found | ARAX found | ARAGORN recovery | ARAX recovery |
|---|---:|---:|---:|---:|---:|---:|
| Biological process | 92 | 90 | 11 | 9 | 12.2% | 10.0% |
| Drug | 90 | 87 | 87 | 87 | 100.0% | 100.0% |
| Disease | 81 | 81 | 79 | 79 | 97.5% | 97.5% |
| Protein | 70 | 63 | 45 | 51 | 71.4% | 81.0% |
| Chemical substance | 24 | 23 | 11 | 7 | 47.8% | 30.4% |
| Phenotypic feature | 20 | 20 | 8 | 2 | 40.0% | 10.0% |
| Organism/taxon | 16 | 16 | 5 | 2 | 31.3% | 12.5% |
| Gene family | 15 | 0 | 0 | 0 | — | — |
| Anatomical structure | 11 | 11 | 1 | 2 | 9.1% | 18.2% |
| Cellular component | 6 | 6 | 0 | 0 | 0.0% | 0.0% |
| Molecular activity | 6 | 6 | 0 | 1 | 0.0% | 16.7% |
| Cell | 4 | 4 | 1 | 0 | 25.0% | 0.0% |
| Pathway | 3 | 3 | 0 | 0 | 0.0% | 0.0% |
| Biological process / Pathway | 1 | 1 | 0 | 0 | 0.0% | 0.0% |
| Chemical substance / Drug | 1 | 1 | 1 | 1 | 100.0% | 100.0% |
| **Total** | **440** | **412** | **249** | **241** | **60.4%** | **58.5%** |

## Reproduction and limits

Run `python3 compare_arax.py --run runs/arax-ci-20261218T232533Z --check` from the repository root.

The analysis replays frozen normalization and graph-mapping evidence. It does not normalize again or repeat a full graph scan. Endpoint bindings and overlapping graph-equivalence records are checked. Explicitly conflicting response graph releases are rejected; absent release metadata is recorded as unknown and is not treated as proof of version parity. Failed responses may provide no version evidence.

These runs were collected on different dates; deployment/model drift is not controlled. Four-hop search scope and a top-500 cutoff constrain recall. Node presence does not establish mechanism recovery. Edge predicates and directions are not part of exact node-sequence matching.

[Query audit](analysis/queries.csv) · [Per-pair comparison](analysis/pairs.csv) · [Reference evidence](analysis/references.json) · [Asset evidence](analysis/assets.json) · [Node-type CSV](analysis/node-types.csv) · [Summary JSON](analysis/summary.json)
