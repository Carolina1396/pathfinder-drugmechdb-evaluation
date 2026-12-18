"""Offline ordered-path diagnostics for the fixed ten-case CI run.

Only bound auxiliary graphs count as returned paths. Their edges may be unordered
and parallel: reconstruct the undirected chain, oriented by query endpoints.
Never count unordered co-occurrence, shorter paths, or extra-node paths as exact.
"""
import argparse
import csv
import hashlib
import json
import shutil
from collections import Counter, defaultdict
from pathlib import Path


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n")


def ids(binding):
    if isinstance(binding, dict):
        return binding.get("ids", [binding["id"]] if "id" in binding else [])
    return [b["id"] for b in binding or []]


def chain(edge_ids, edges, source, target):
    adjacent = defaultdict(set)
    for eid in edge_ids:
        e = edges[eid]
        u, v = e["subject"], e["object"]
        if u == v:
            raise ValueError("self_loop")
        adjacent[u].add(v); adjacent[v].add(u)
    if len(adjacent[source]) != 1 or len(adjacent[target]) != 1:
        raise ValueError("invalid_endpoint_degree")
    if any(len(v) != 2 for k, v in adjacent.items() if k not in (source, target)):
        raise ValueError("branched_or_disconnected_aux_graph")
    sequence = [source]
    while sequence[-1] != target:
        choices = adjacent[sequence[-1]] - set(sequence)
        if len(choices) != 1:
            raise ValueError("not_one_simple_chain")
        sequence.append(next(iter(choices)))
    if set(sequence) != set(adjacent):
        raise ValueError("extra_nodes_outside_path")
    return sequence


def returned_paths(body):
    message = body.get("message") or {}
    edges = (message.get("knowledge_graph") or {}).get("edges") or {}
    aux = message.get("auxiliary_graphs") or {}
    candidates, errors, rank = [], [], 0
    for result in message.get("results") or []:
        source_ids = ids(result.get("node_bindings", {}).get("n0"))
        target_ids = ids(result.get("node_bindings", {}).get("n1"))
        for analysis in result.get("analyses") or []:
            rank += 1
            bound = ids(analysis.get("path_bindings", {}).get("p0"))
            if len(source_ids) != 1 or len(target_ids) != 1 or not bound:
                errors.append({"rank": rank, "error": "missing_or_ambiguous_bindings"})
                continue
            for path_id in bound:
                try:
                    edge_ids = aux[path_id]["edges"]
                    sequence = chain(edge_ids, edges, source_ids[0], target_ids[0])
                    hops = [[{"edge_id": eid, **edges[eid]} for eid in edge_ids
                             if {edges[eid]["subject"], edges[eid]["object"]} == {u, v}]
                            for u, v in zip(sequence, sequence[1:])]
                    candidates.append({"rank": rank, "path_id": path_id, "score": analysis.get("score"),
                                       "nodes": sequence, "hops": hops})
                except (KeyError, ValueError) as error:
                    errors.append({"rank": rank, "path_id": path_id, "error": str(error)})
    return candidates, errors, rank


def expected_sets(source_ids, audit, normalization, mode):
    sets, unresolved = [], []
    for curie in source_ids:
        row = audit[curie]
        lookup = row["lookup_candidate"]
        node = normalization.get(lookup)
        if mode == "literal":
            sets.append({curie})
            continue
        if node is None:
            # Explicitly retain literal evidence for unresolved nodes, but flag
            # this reference as mapping-incomplete; no canonical ID is invented.
            unresolved.append(curie)
            sets.append({curie, lookup})
        else:
            sets.append({curie, lookup, node["id"]["identifier"],
                         *[i["identifier"] for i in node["equivalent_identifiers"]]})
    return sets, unresolved


def exact(sequence, allowed):
    return len(sequence) == len(allowed) and all(n in a for n, a in zip(sequence, allowed))


def relation_check(reference_edges, path):
    checks = []
    plain = {"causes": "biolink:causes", "produces": "biolink:produces", "capable of": "biolink:capable_of",
             "participates in": "biolink:participates_in", "in taxon": "biolink:in_taxon", "treats": "biolink:treats",
             "negatively correlated with": "biolink:negatively_correlated_with",
             "positively correlated with": "biolink:positively_correlated_with",
             "produced by": "biolink:produced_by", "affected by": "biolink:affected_by"}
    qualified = {"decreases activity of": ("activity", "decreased"),
                 "increases abundance of": ("abundance", "increased"),
                 "positively regulates": (None, "increased"), "negatively regulates": (None, "decreased")}
    for index, ref in enumerate(reference_edges):
        candidates = path["hops"][index]
        predicate = ref["key"]
        matches = []
        for edge in candidates:
            match = edge["predicate"] == plain.get(predicate, "biolink:" + predicate.replace(" ", "_"))
            if predicate in qualified and edge["predicate"] == "biolink:affects":
                aspect, direction = qualified[predicate]
                qualifiers = {q["qualifier_type_id"]: q["qualifier_value"] for q in edge.get("qualifiers", [])}
                match |= (qualifiers.get("biolink:object_direction_qualifier") == direction and
                          (aspect is None or qualifiers.get("biolink:object_aspect_qualifier") == aspect))
            if match:
                matches.append(edge)
        checks.append({"reference_predicate": predicate,
            "direction_available": any(e["subject"] == path["nodes"][index] for e in candidates),
            "predicate_available_ignoring_direction": bool(matches),
            "predicate_and_direction_available": any(e["subject"] == path["nodes"][index] for e in matches),
            "returned_edges": [{k: e.get(k) for k in ("edge_id", "subject", "predicate", "object", "qualifiers")} for e in candidates]})
    return checks


def write_csv(path, rows):
    with path.open("w") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows({k: json.dumps(v, ensure_ascii=False) if isinstance(v, (list, dict)) else v
                          for k, v in row.items()} for row in rows)


def evaluate(directory):
    snapshots = directory / "snapshots"
    config = json.loads((directory / "config.json").read_text())
    cases = json.loads((snapshots / "references.json").read_text())["cases"]
    audit_rows = json.loads((snapshots / "pilot-10-mapping-audit.json").read_text())
    audit = {r["source_id"]: r for r in audit_rows}
    strict = json.loads((snapshots / "mapping-evidence/strict.response.json").read_text())
    conflated = json.loads((snapshots / "mapping-evidence/gene-protein-conflated.response.json").read_text())
    pairs, references, coverage = [], [], []
    for case, submitted in zip(cases, config["cases"]):
        assert case["case_id"] == submitted["case_id"]
        case_dir = directory / case["case_id"]
        meta = json.loads((case_dir / "metadata.json").read_text())
        body = {}
        if (case_dir / "response.json").exists():
            try:
                body = json.loads((case_dir / "response.json").read_text())
            except ValueError:
                pass
        successful = meta["http_status"] == 200 and body.get("status", "Success").lower() == "success" and "message" in body
        paths, parse_errors, analyses = returned_paths(body) if successful else ([], [], 0)
        message = body.get("message") or {}
        kg_nodes = (message.get("knowledge_graph") or {}).get("nodes") or {}
        path_nodes = {n for p in paths for n in p["nodes"]}
        save(case_dir / "path-reconstruction-errors.json", parse_errors)
        save(case_dir / "returned-paths.json", [{k: v for k, v in p.items() if k != "hops"} for p in paths])
        save(case_dir / "server-logs.json", body.get("logs") or [])
        case_references = []
        for index, reference in enumerate(case["directed_simple_paths"]):
            reference_edges = [case["record"]["links"][i] for i in reference["source_link_indices"]]
            row = {"case_id": case["case_id"], "reference_id": case["reference_id"], "branch_index": index,
                   "original_nodes": reference["nodes"], "identity_eligibility": "pending_identity_adjudication"}
            for mode, normalization in [("literal", strict), ("strict", strict), ("gene_protein_conflated", conflated)]:
                allowed, unresolved = expected_sets(reference["nodes"], audit, normalization, mode)
                matches = [p for p in paths if exact(p["nodes"], allowed)]
                overlaps = [(sum(bool(set(p["nodes"]) & a) for a in allowed), p) for p in paths]
                best = max(overlaps, key=lambda item: (item[0], -item[1]["rank"]), default=(0, None))
                row[mode] = {"mapping_unresolved_ids": unresolved, "exact_match_count": len(matches),
                    "first_matching_rank": min((p["rank"] for p in matches), default=None),
                    "matching_path_ids": [p["path_id"] for p in matches],
                    "max_reference_nodes_cooccurring_in_one_path": best[0],
                    "best_overlap_path": None if best[1] is None else {k: best[1][k] for k in ("rank", "path_id", "nodes")},
                    "outcome": "query_unsuccessful" if not successful else "recovered" if matches else
                               "no_match_observed_mapping_incomplete" if unresolved else "no_match_observed",
                    "relation_checks": [{"path_id": p["path_id"], "hops": relation_check(reference_edges, p)} for p in matches]}
            case_references.append(row); references.append(row)
        for node in case["record"]["nodes"]:
            coverage_row = {"case_id": case["case_id"], "source_id": node["id"], "source_name": node["name"]}
            for mode, normalization in [("strict", strict), ("gene_protein_conflated", conflated)]:
                allowed, unresolved = expected_sets([node["id"]], audit, normalization, mode)
                coverage_row[mode + "_returned_path_ids"] = sorted(path_nodes & allowed[0])
                coverage_row[mode + "_returned_kg_ids"] = sorted(set(kg_nodes) & allowed[0])
                coverage_row[mode + "_mapping_unresolved"] = bool(unresolved)
            coverage.append(coverage_row)
        backbone = [l.get("message", "") for l in body.get("logs", []) if "not on the backbone" in l.get("message", "")]
        pairs.append({"case_id": case["case_id"], "drug": case["record"]["graph"]["drug"],
            "disease": case["record"]["graph"]["disease"], "http_status": meta["http_status"],
            "service_status": body.get("status"), "query_successful": successful, "elapsed_seconds": meta["elapsed_seconds"],
            "submitted_source": submitted["submitted_source"], "submitted_target": submitted["submitted_target"],
            "returned_analyses": analyses, "decoded_paths": len(paths), "path_parse_errors": len(parse_errors),
            "path_hop_counts": dict(Counter(len(p["nodes"]) - 1 for p in paths)),
            "strict_recovered_branches": sum(r["strict"]["exact_match_count"] > 0 for r in case_references),
            "conflated_recovered_branches": sum(r["gene_protein_conflated"]["exact_match_count"] > 0 for r in case_references),
            "reference_branches": len(case_references), "backbone_warning": backbone,
            "data_release_versions": body.get("data_release_versions"), "identity_eligibility": "pending_identity_adjudication"})
    summary = {"pairs": len(pairs), "reference_branches": len(references),
        "http_status_counts": dict(Counter(str(p["http_status"]) for p in pairs)),
        "successful_queries": sum(p["query_successful"] for p in pairs),
        "pairs_with_returned_paths": sum(p["decoded_paths"] > 0 for p in pairs),
        "total_returned_analyses": sum(p["returned_analyses"] for p in pairs),
        "total_decoded_paths": sum(p["decoded_paths"] for p in pairs),
        "total_parse_errors": sum(p["path_parse_errors"] for p in pairs),
        "pairs_with_backbone_warning": sum(bool(p["backbone_warning"]) for p in pairs),
        "strict_recovered_pairs": sum(p["strict_recovered_branches"] > 0 for p in pairs),
        "conflated_recovered_pairs": sum(p["conflated_recovered_branches"] > 0 for p in pairs),
        "strict_recovered_branches": sum(p["strict_recovered_branches"] for p in pairs),
        "conflated_recovered_branches": sum(p["conflated_recovered_branches"] for p in pairs),
        "mapping_complete_branches_strict": sum(not r["strict"]["mapping_unresolved_ids"] for r in references),
        "identity_verified_branches": 0,
        "qualification": "Exploratory observed matches using frozen proposed mappings; no validated recovery-rate denominator yet"}
    save(directory / "summary.json", summary)
    save(directory / "per-pair.json", pairs); write_csv(directory / "per-pair.csv", pairs)
    save(directory / "per-reference.json", references)
    flat = [{"case_id": r["case_id"], "reference_id": r["reference_id"], "branch_index": r["branch_index"],
             **{f"{mode}_{key}": r[mode][key] for mode in ("literal", "strict", "gene_protein_conflated")
                for key in ("outcome", "first_matching_rank", "exact_match_count", "mapping_unresolved_ids")}} for r in references]
    write_csv(directory / "per-reference.csv", flat)
    save(directory / "node-coverage.json", coverage); write_csv(directory / "node-coverage.csv", coverage)
    lines = ["# DrugMechDB ten-pair exploratory CI run", "",
        f"Run started: {config['started_at_utc']}. Endpoint: `{config['endpoint']}`.", "",
        f"All counts describe these ten purposively selected pairs and their {len(references)} directed reference branches. "
        "Mappings remain unadjudicated; this is not the fixed 100-pair baseline or a validated biological recovery rate.", "",
        f"Successful queries: {summary['successful_queries']}/10. Pairs returning paths: {summary['pairs_with_returned_paths']}/10. "
        f"Decoded bound paths: {summary['total_decoded_paths']}; reconstruction errors: {summary['total_parse_errors']}.", "",
        f"Exact ordered-node matches: {summary['strict_recovered_branches']}/{len(references)} branches under strict proposed equivalences; "
        f"{summary['conflated_recovered_branches']}/{len(references)} with gene/protein conflation. "
        f"Only {summary['mapping_complete_branches_strict']}/{len(references)} branches have all nodes resolved, and none has completed identity adjudication. "
        "Unresolved mappings remain preparation limitations, not failures in the validated denominator.", "",
        "| Case | Drug → disease | Paths | Strict exact branches | Conflated exact branches | Backbone warning |",
        "| --- | --- | ---: | ---: | ---: | --- |"]
    for p in pairs:
        lines.append(f"| {p['case_id']} | {p['drug']} → {p['disease']} | {p['decoded_paths']} | {p['strict_recovered_branches']}/{p['reference_branches']} | {p['conflated_recovered_branches']}/{p['reference_branches']} | {'yes' if p['backbone_warning'] else 'no'} |")
    lines.extend(["", "## Interpretation", "",
        "In this run all eight nonempty responses reached the 500-analysis limit. Some reference intermediates do occur: "
        "cobalamin in the hydroxocobalamin response, VEGFA as a gene under conflation in the bevacizumab response, and enterocyte in the glutamine response. "
        "These occurrences do not reconstruct the complete reference sequence. The per-reference JSON includes the best node-overlap witness separately from exact recovery.", "",
        "Requests use the frozen strict canonical drug/disease candidates, with no node-category or intermediate constraints and cache bypass enabled. "
        "Original and submitted IDs are preserved in config.json. The imatinib source MeSH ID resolves to the mesylate salt; no switch to the free base was made. "
        "A successful HTTP response with no paths is distinct from a transport or service failure.", "",
        "The primary diagnostic requires the complete ordered node sequence and exactly the reference's number of nodes. "
        "Only path-bound auxiliary graphs are evaluated; unused auxiliary/support graphs are excluded. Parallel edges are retained for relationship review. "
        "Literal matching is also saved. Strict matching uses the frozen no-conflation equivalence sets. "
        "The conflated comparison permits the frozen gene/protein cliques and is explicitly a secondary diagnostic, not proof of protein/gene identity.", "",
        "For unresolved nodes, literal original and recorded namespace spellings can supply positive evidence, but absence is labeled mapping-incomplete. "
        "For each pair, any recovered reference branch counts as pair recovery; all branch counts are also shown. "
        "References to additional DrugMechDB records for the same pair are outside this fixed pilot.", "",
        "Edge directions and predicate agreement are recorded separately for any exact node match. Predicate checks use conservative literal Biolink names and "
        "explicit affects/activity-or-abundance qualifiers; no hierarchy, inverse-predicate, or broader semantic equivalence is assumed. "
        "Without an exact node match, predicate/direction agreement for that reference is not assessable.", "",
        "A backbone warning establishes that at least one submitted endpoint was not in that search backbone; it does not identify which endpoint, "
        "or prove absence from the complete knowledge graph. Returned-node coverage is evidence only about these responses. "
        "Responses report their data releases; the exact deployed code and search-backbone build remain unknown. "
        "The service limits returned analyses (the logs record the applied limit), so missing paths are not proof of graph disconnection.", "",
        "## Case diagnostics", ""])
    for p in pairs:
        lines.extend([f"### {p['case_id']}: {p['drug']} → {p['disease']}", "",
            f"Submitted `{p['submitted_source']}` → `{p['submitted_target']}`. HTTP {p['http_status']}; "
            f"{p['elapsed_seconds']:.1f} seconds; hop counts: `{p['path_hop_counts']}`.", ""])
        lines.extend([f"- Service warning: {warning}" for warning in p["backbone_warning"]])
        missing = [r["source_name"] + " (`" + r["source_id"] + "`)" for r in coverage
                   if r["case_id"] == p["case_id"] and not r["gene_protein_conflated_returned_path_ids"]]
        lines.extend(["- Reference nodes not observed in returned paths under the proposed conflated mappings: " + ("; ".join(missing) or "none") + ".", "",
            f"[Request]({p['case_id']}/request.json) · [Complete response]({p['case_id']}/response.json) · "
            f"[Decoded paths]({p['case_id']}/returned-paths.json) · [Server logs]({p['case_id']}/server-logs.json)", ""])
    lines.extend(["## Files", "", "- [Run configuration and submitted IDs](config.json)",
        "- [Per-pair results](per-pair.csv)", "- [Per-reference and branch results](per-reference.csv)",
        "- [Full reference results, including relationship checks](per-reference.json)",
        "- [Node coverage](node-coverage.csv)", "- [Execution log](execution.log)",
        "- [Frozen references](snapshots/references.json)", "- [Frozen mapping audit](snapshots/pilot-10-mapping-audit.json)", ""])
    (directory / "README.md").write_text("\n".join(lines))
    shutil.copy2(__file__, directory / Path(__file__).name)
    save(directory / "artifact-hashes.json", {str(p.relative_to(directory)): hashlib.sha256(p.read_bytes()).hexdigest()
         for p in directory.rglob("*") if p.is_file() and p.name != "artifact-hashes.json"})
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_dir", type=Path)
    evaluate(parser.parse_args().run_dir.resolve())
