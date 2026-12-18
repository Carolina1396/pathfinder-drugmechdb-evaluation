#!/usr/bin/env python3
"""Regenerate results/report.md and every report table offline: python3 reproduce.py [--check].

Python 3.11+, standard library only. Inputs and raw compressed responses are
included. Mapping decisions replay the recorded complete graph lookup evidence;
the full graph search and live services are outside this reproduction scope.
"""
import argparse
import ast
import csv
import gzip
import hashlib
import importlib.util
import json
import math
import random
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal, ROUND_HALF_UP
from itertools import combinations
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

ROOT = Path(__file__).resolve().parent
ALIASES = {'UniProt':'UniProtKB', 'taxonomy':'NCBITaxon', 'reactome':'REACT', 'DB':'DRUGBANK', 'Pfam':'PFAM'}
LABELS = {'Drug':'Drug','Protein':'Protein','Disease':'Disease','BiologicalProcess':'Biological process',
 'GeneFamily':'Gene family','PhenotypicFeature':'Phenotypic feature','CellularComponent':'Cellular component',
 'GrossAnatomicalStructure':'Anatomical structure','OrganismTaxon':'Organism/taxon',
 'ChemicalSubstance':'Chemical substance','Cell':'Cell','Pathway':'Pathway','MolecularActivity':'Molecular activity'}


def read(relative):
    path = ROOT / relative
    raw = gzip.decompress(path.read_bytes()) if path.suffix == '.gz' else path.read_bytes()
    return json.loads(raw)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def equivalents(node):
    return {v for a in node.get('attributes', []) if a.get('attribute_type_id') == 'biolink:equivalent_identifiers'
            for v in a.get('value', []) if isinstance(v, str)}


def metric_functions():
    # Unmodified pure functions from the pinned upstream TestHarness; full source
    # and license are included. No third-party imports or network initialization.
    scope = dict(Any=Any, Dict=Dict, List=List, Optional=Optional, Set=Set,
                 log2=math.log2, NDCG_CUTOFF=500)
    names = {'binding_ids','merge_expected_nodes','ranked_paths','path_curies','visited_expected_nodes','pathfinder_ndcg'}
    for name in ('trapi.py','pathfinder_test_runner.py'):
        path = ROOT / 'provenance/code/testharness' / name
        tree = ast.parse(path.read_text())
        selected = [n for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in names]
        exec(compile(ast.Module(body=selected,type_ignores=[]),str(path),'exec'),scope)
    return scope


def verify_inputs():
    manifest = read('provenance/checksums.json')
    for name, expected in manifest.items():
        require(sha(ROOT/name) == expected, f'Input checksum mismatch: {name}')
    return len(manifest)


def verify_selection(refs, cohort):
    raw = gzip.decompress((ROOT/'data/references/drugmechdb.json.gz').read_bytes())
    require(hashlib.sha256(raw).hexdigest() == read('provenance/drugmechdb-source.json')['sha256'], 'DrugMechDB source checksum')
    source = json.loads(raw)
    groups = defaultdict(list)
    for record in source:
        g = record['graph']
        groups[(g.get('drugbank') or g.get('drug_mesh'),g['disease_mesh'])].append(record)
    expected = sorted(random.Random(read('data/references/selection.json')['seed']).sample(sorted(groups),100))
    actual = sorted((p['source_drug_key'],p['disease_mesh']) for p in cohort)
    require(actual == expected, 'Selected cohort does not reproduce from pinned source and seed')
    selected_records = {r['graph']['_id']:r for key in expected for r in groups[key]}
    require(len(selected_records) == len(refs), 'Selected record count')
    for ref in refs:
        require(selected_records[ref['reference_id']] == ref['original_record'], 'Reference record differs from source')
    return len(groups)


def map_nodes(refs):
    source = {}
    for ref in refs:
        for n in ref['original_record']['nodes']:
            row = source.setdefault(n['id'],dict(source_id=n['id'],names=set(),types=set(),pairs=set(),roles=set()))
            row['names'].add(n['name']); row['types'].add(n['label']); row['pairs'].add(ref['pair_id'])
            role = 'drug' if n['id']==ref['source'] else 'disease' if n['id']==ref['target'] else 'intermediate'
            row['roles'].add(role)
    norm = read('data/normalization/strict-normalization.snapshot.json')
    graph = read('data/graph-mapping/matched-graph-records.json')
    original_cache = {r['source_id']:r for r in read('data/graph-mapping/mappings.json')}
    ci = read('data/graph-mapping/ci-nodes.baseline.json')
    ci.update(read('data/graph-mapping/ci-verification/response.json')['message']['knowledge_graph']['nodes'])
    for gid,node in graph.items():
        require(gid in ci and equivalents(ci[gid]) == equivalents(node), f'CI graph equivalence evidence: {gid}')
    lookup = defaultdict(set)
    for gid,node in graph.items():
        for identifier in equivalents(node)|{gid}:
            lookup[identifier].add(gid)
    candidates = []
    for sid,row in source.items():
        prefix,local = sid.split(':',1)
        key = ALIASES.get(prefix,prefix)+':'+local
        require(key in norm, f'Missing saved normalization response: {key}')
        n = norm[key]
        ids = ({n['id']['identifier']}|{v['identifier'] for v in n['equivalent_identifiers']}) if n else set()
        hits = sorted(set().union(*(lookup[i] for i in ids))) if ids else []
        cached = sorted(c['graph_id'] for c in original_cache[sid]['graph_candidates'])
        require(hits == cached, f'Graph lookup replay differs from full-scan cache: {sid}')
        status = 'normalizer_unresolved' if n is None else 'graph_unmapped' if not hits else 'graph_unique' if len(hits)==1 else 'graph_ambiguous'
        row.update(normalizer_preferred_id=n['id']['identifier'] if n else None,
                   graph_id=hits[0] if len(hits)==1 else None,status=status,graph_candidates=hits,
                   node_type=' / '.join(LABELS[t] for t in sorted(row['types'])))
        for field in ('names','types','pairs','roles'):row[field]=sorted(row[field])
        for gid in hits:
            candidates.append(dict(source_id=sid,graph_id=gid,graph_name=graph[gid].get('name'),
                matched_identifiers=sorted(ids&(equivalents(graph[gid])|{gid})),
                preferred_is_graph_key=n['id']['identifier']==gid,normalized_id_is_graph_key=gid in ids))
    return source,candidates


def load_paths(cohort, metric):
    spec=importlib.util.spec_from_file_location('path_helpers',ROOT/'provenance/code/path_helpers.py')
    helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
    results={}; query_rows=[]
    for case in cohort:
        pid=case['pair_id'];folder=ROOT/'data/queries'/pid
        metadata=read(folder/'metadata.json');entry=dict(success=False,source=None,target=None,paths=[])
        response=folder/'response.json.gz'
        if response.exists():
            raw=gzip.decompress(response.read_bytes())
            require(hashlib.sha256(raw).hexdigest()==metadata['response_sha256'],f'Raw response integrity: {pid}')
            body=json.loads(raw);message=body.get('message') or {}
            success=metadata['http_status']==200 and body.get('status','').lower()=='success'
            require(success,f'Unexpected unsuccessful saved response: {pid}')
            require(body['data_release_versions']['infores:dogpark-tier0']=='1.0.2',f'Graph release: {pid}')
            require(len(message['results'])==1,f'Expected one endpoint-pair result: {pid}')
            request=read(folder/'request.json');q=request['message']['query_graph'];qp=next(iter(q['paths'].values()))
            source=q['nodes'][qp['subject']]['ids'][0];target=q['nodes'][qp['object']]['ids'][0]
            decoded,errors,_=helper.returned_paths(body)
            require(not errors,f'Path reconstruction error: {pid}: {errors}')
            byid={p['path_id']:p for p in decoded};ranked=metric['ranked_paths'](message)
            require(len(ranked)==len(set(ranked))==len(decoded),f'Duplicate/missing path binding: {pid}')
            paths=[]
            for rank,path_id in enumerate(ranked,1):
                p=byid[path_id];visited=metric['path_curies'](message,path_id)
                require(visited==set(p['nodes']),f'Path node-set mismatch: {pid}/{path_id}')
                paths.append(dict(pair_id=pid,path_id=path_id,rank=rank,score=p['score'],nodes=p['nodes']))
            entry=dict(success=True,source=source,target=target,paths=paths)
        results[pid]=entry
        query_rows.append(dict(pair_id=pid,drug=case['drug'],disease=case['disease'],query_successful=entry['success'],
            submitted_source=entry['source'],submitted_target=entry['target'],returned_paths=len(entry['paths']),
            skip_reason=metadata.get('reason')))
    return results,query_rows


def first_hit(paths, expected):
    return next((p for p in paths if expected <= set(p['nodes'])),None)


def ndcg(hit):
    return 1/math.log2(hit['rank']+1) if hit and hit['rank']<=500 else 0.0


def evaluate_profile(refs, ids, results):
    branches=[];assets={};occurrences=[]
    for ref in refs:
        pid=ref['pair_id'];response=results[pid];source_nodes={n['id']:n for n in ref['original_record']['nodes']}
        paths=response['paths'][:500]
        for bi,branch in enumerate(ref['branches']):
            original=branch['nodes'];mapped=[ids.get(n) for n in original]
            missing=[n for n in original if ids.get(n) is None];counts=Counter(n for n in mapped if n)
            collapsed=any(n>1 for n in counts.values())
            eligible=not missing and not collapsed and not ref['structural_issues']
            compatible=response['success'] and (mapped[0],mapped[-1])==(response['source'],response['target'])
            assessable=eligible and compatible
            any_hit=None
            all_hit=exact_hit=None
            if assessable:
                all_hit=first_hit(paths,set(mapped))
                exact_hit=next((p for p in paths if p['nodes']==mapped),None)
                if len(mapped)>2:
                    any_hit=next((p for p in paths if set(p['nodes'])&set(mapped[1:-1])),None)
                for size in (1,2):
                    for nodes in combinations(sorted(set(mapped[1:-1])),size):
                        key=(pid,nodes)
                        asset=assets.setdefault(key,dict(pair_id=pid,asset_type=f'{size}-node',expected_nodes=list(nodes),required=size,references=[]))
                        asset['references'].append(dict(reference_id=ref['reference_id'],branch_index=bi))
            branches.append(dict(pair_id=pid,reference_id=ref['reference_id'],branch_index=bi,
                original_nodes=original,mapped_nodes=mapped,reference_hops=len(original)-1,
                missing_or_ambiguous=missing,collapsed=collapsed,mapping_eligible=eligible,
                saved_query_matches=bool(compatible),assessable=bool(assessable),
                any_intermediate_found=bool(any_hit) if assessable and len(mapped)>2 else None,
                any_intermediate_ndcg=ndcg(any_hit) if assessable and len(mapped)>2 else None,
                all_nodes_found=bool(all_hit) if assessable else None,
                all_nodes_ndcg=ndcg(all_hit) if assessable else None,
                exact_sequence_found=bool(exact_hit) if assessable else None,
                first_exact_rank=exact_hit['rank'] if exact_hit else None))
            for pos,sid in enumerate(original[1:-1],1):
                gid=ids.get(sid);valid=bool(compatible and gid and counts[gid]==1)
                hit=first_hit(paths,{gid}) if valid else None
                node=source_nodes[sid]
                occurrences.append(dict(pair_id=pid,reference_id=ref['reference_id'],branch_index=bi,position=pos,
                    source_id=sid,source_name=node['name'],source_type=node['label'],graph_id=gid,
                    branch_assessable=bool(assessable),node_assessable=valid,
                    found=bool(hit) if valid else None,first_rank=hit['rank'] if hit else None,
                    first_path_id=hit['path_id'] if hit else None))
    asset_rows=[]
    for i,((pid,nodes),a) in enumerate(sorted(assets.items()),1):
        hit=first_hit(results[pid]['paths'][:500],set(nodes))
        asset_rows.append(dict(asset_id=f'asset-{i:04d}',**a,passed=bool(hit),first_rank=hit['rank'] if hit else None,
                               first_path_id=hit['path_id'] if hit else None,ndcg_at_500=ndcg(hit)))
    eligible=[b for b in branches if b['assessable']];multi=[b for b in eligible if b['reference_hops']>1]
    summary=dict(reference_paths=len(branches),all_nodes_uniquely_mapped=sum(not b['missing_or_ambiguous'] for b in branches),
       collapsed_paths=sum(b['collapsed'] for b in branches),assessable_paths=len(eligible),
       assessable_multihop_paths=len(multi),any_intermediate_matches=sum(b['any_intermediate_found'] for b in multi),
       all_node_matches=sum(b['all_nodes_found'] for b in eligible),exact_matches=sum(b['exact_sequence_found'] for b in eligible),
       exact_multihop_matches=sum(b['exact_sequence_found'] for b in multi),
       mean_all_node_ndcg=sum(b['all_nodes_ndcg'] for b in eligible)/len(eligible) if eligible else None,assets={})
    for kind in ('1-node','2-node'):
        sub=[a for a in asset_rows if a['asset_type']==kind]
        summary['assets'][kind]=dict(tests=len(sub),passed=sum(a['passed'] for a in sub),mean_ndcg=sum(a['ndcg_at_500'] for a in sub)/len(sub) if sub else None)
    return summary,branches,asset_rows,occurrences


def distinct_node_recovery(source, results, branches):
    compatible={b['pair_id'] for b in branches if b['saved_query_matches']}
    detail=[]
    for sid,n in sorted(source.items()):
        associated=[p for p in n['pairs'] if p in compatible]
        mapped=n['graph_id'] is not None
        witnesses=[]
        if mapped:
            for pid in associated:
                hit=first_hit(results[pid]['paths'][:500],{n['graph_id']})
                if hit:witnesses.append(dict(pair_id=pid,rank=hit['rank'],path_id=hit['path_id']))
        detail.append(dict(**n,query_evaluable=bool(mapped and associated),found=bool(witnesses),witnesses=witnesses))
    groups=defaultdict(list)
    for r in detail:groups[r['node_type']].append(r)
    table=[]
    for kind,sub in sorted(groups.items(),key=lambda kv:(-len(kv[1]),kv[0])):
        mapped=sum(r['graph_id'] is not None for r in sub);found=sum(r['found'] for r in sub)
        table.append(dict(node_type=kind,expected=len(sub),mapped=mapped,found=found,
            recovery=found/mapped if mapped else None,query_evaluable=sum(r['query_evaluable'] for r in sub)))
    return table,detail


def write_json(path,value):
    path.write_text(json.dumps(value,indent=2,ensure_ascii=False,sort_keys=True)+'\n')


def write_csv(path,rows):
    with path.open('w',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader()
        writer.writerows({k:json.dumps(v,ensure_ascii=False,sort_keys=True) if isinstance(v,(list,dict)) else v for k,v in row.items()} for row in rows)


def percent(n,d):
    if not d:return '—'
    return str((Decimal(n)*100/Decimal(d)).quantize(Decimal('.1'),rounding=ROUND_HALF_UP))+'%'


def markdown_report(summary, types):
    s=summary;n=s['normalization_first'];d=s['distinct'];m=s['mapping_statuses']
    lines=['# Pathfinder evaluation using 100 DrugMechDB pairs','',
      'Generated by `python3 reproduce.py` from the included frozen evidence. Every section uses normalization-first mapping with unique graph candidates only. Counting units and eligibility requirements are stated for each metric.','',
      '## 1. Cohort','',
      '| Unit | Count |','|---|---:|',
      f"| Selected drug–disease pairs | {s['selected_pairs']} |",
      f"| DrugMechDB records | {s['source_records']} |",
      f"| Reference paths | {n['reference_paths']} |",
      f"| Distinct source node IDs, including endpoints | {d['expected']} |",
      f"| Intermediate-node occurrences | {s['intermediate_occurrences']} |",
      f"| Successfully queried pairs | {s['successful_queries']} |",
      f"| Returned Pathfinder paths | {s['returned_paths']:,} |",'',
      'A pair can have multiple reference paths. The cohort was randomly sampled before eligibility checks, with seed `20261216`; no unresolved pair was replaced. The saved ARAGORN Pathfinder CI run is `20261216T015815Z`, graph release `1.0.2`. Two pairs had unresolved drug endpoints and were not submitted.','',
      '## 2. Node Normalizer → graph mapping','',
      '**Policy: normalization-first.** Use each saved strict Node Normalizer preferred ID and all returned equivalents, then search graph IDs and graph equivalents. Accept exactly one candidate; flag multiple candidates. Saved Babel version: `2026jul22`, with both conflation settings disabled.','',
      '| Result | Distinct source IDs |','|---|---:|',
      f"| Normalized and matched exactly one graph node | {m.get('graph_unique',0)} |",
      f"| Normalized but matched multiple graph nodes | {m.get('graph_ambiguous',0)} |",
      f"| Normalized but no graph match | {m.get('graph_unmapped',0)} |",
      f"| Unresolved by Node Normalizer | {m.get('normalizer_unresolved',0)} |",
      f"| **Total** | **{d['expected']}** |",'',
      'The unresolved IDs comprise 14 InterPro IDs, one PFAM ID, two UniProtKB IDs and one GO ID. The ambiguous bone-resorption ID (`GO:0045453`) also matches a disease node through a shared UMLS ID. Both candidate records were checked against CI.','',
      f"Normalization-first mapping leaves **{n['assessable_paths']} usable reference sequences**. All reference and asset metrics below use these same usable sequences. The distinct-node table evaluates individual nodes across the full cohort using the same mapping policy.",'',
      '[Mapping table](tables/mapping-summary.csv) · [Per-ID mapping audit](details/mappings.csv) · [All candidate matches](details/mapping-candidates.csv)','',
      '## 3. Any intermediate node per reference','',
      '**Policy: normalization-first, unique graph candidates only. Counting unit: reference path.** Query endpoints are excluded. A pass means at least one expected intermediate node occurs on at least one top-500 returned path for the corresponding query.','',
      '| Evaluation | Matched / assessed | Rate |','|---|---:|---:|',
      f"| Any expected intermediate node | **{n['any_intermediate_matches']}/{n['assessable_multihop_paths']}** | **{percent(n['any_intermediate_matches'],n['assessable_multihop_paths'])}** |",'',
      f"The {n['assessable_paths']} usable references include three direct edges without intermediate nodes, so the denominator here is {n['assessable_multihop_paths']}.",'',
      '[Reference summary](tables/reference-summary.csv) · [Every reference result](details/reference-results.csv)','',
      '## 4. Specific expected intermediate-node assets','',
      '**Policy: normalization-first, unique graph candidates only.** For `Drug → A → B → C → Disease`:','',
      '| Asset type | Tests generated |','|---|---|',
      '| One-node | Find A; find B; find C — three tests |',
      '| Two-node | Find A+B; find A+C; find B+C together — three tests |','',
      'A two-node test requires both specified nodes on the same returned path, not in separate paths. Extra nodes and different order are allowed. Endpoints are excluded; duplicate expected-node sets within a query are removed. Expected node pairs must come from the same reference branch.','',
      '| Asset type | Requirement | Passed / tests | Pass rate | Mean NDCG@500 |','|---|---|---:|---:|---:|']
    for kind,label,requirement in [('1-node','One-node','One specified intermediate'),('2-node','Two-node','Two specified intermediates together')]:
        a=n['assets'][kind]
        lines.append(f"| {label} | {requirement} | **{a['passed']}/{a['tests']}** | **{percent(a['passed'],a['tests'])}** | {a['mean_ndcg']:.4f} |")
    lines += ['',
      'Assets are tests, not additional queries or reference paths. ','',
      '[Asset summary](tables/asset-summary.csv) · [Asset definitions and first-hit evidence](details/assets.json)','',
      '## 5. Distinct-node recovery by type','',
      '**Policy: normalization-first, unique graph candidates only. Counting unit: original source ID.** Each source ID counts once, even if it appears in several references or queries.','',
      '- **Expected:** distinct DrugMechDB source IDs.',
      '- **Mapped:** normalized and matched exactly one graph node.',
      '- **Found:** its mapped ID occurs in a top-500 path for at least one associated successful query with compatible endpoints. Unrelated queries do not count.',
      '- **Recovery = Found / Mapped**, including mapped IDs without compatible saved query evidence in the denominator.','',
      '**This table includes endpoints and intermediates across all 212 source reference paths.** Individual-node recovery does not require the entire reference sequence to be usable; it uses the same normalization-first mapping policy. It is not an intermediate-only mechanism recovery rate.','',
      '| DrugMechDB node type | Distinct expected | Mapped | Found | Recovery |','|---|---:|---:|---:|---:|']
    order=['Protein','Chemical substance','Biological process','Phenotypic feature','Anatomical structure','Organism/taxon','Gene family','Pathway','Cellular component','Cell','Molecular activity','Drug','Disease','Chemical substance / Drug','Biological process / Pathway']
    lookup={r['node_type']:r for r in types}
    for kind in order:
        r=lookup[kind]
        lines.append(f"| {kind} | {r['expected']} | {r['mapped']} | {r['found'] if r['mapped'] else '—'} | {percent(r['found'],r['mapped'])} |")
    lines += [f"| **Total** | **{d['expected']}** | **{d['mapped']}** | **{d['found']}** | **{percent(d['found'],d['mapped'])}** |",'',
      f"{d['mapped']-d['query_evaluable']} mapped IDs have no compatible saved query; their absence is missing evidence, not proof of a failed retrieval. Two mixed-type rows preserve conflicting source labels without double-counting. DrugMechDB proteins retain their source type even if the graph uses gene IDs.",'',
      '[Node-type table](tables/node-type-recovery.csv) · [Per-node roles, associated queries and matching paths](details/distinct-nodes.json)','',
      '']
    return '\n'.join(lines)


def build(destination):
    metric=metric_functions();verified=verify_inputs()
    refs=read('data/references/references.json');cohort=read('data/references/cohort.json')
    population=verify_selection(refs,cohort)
    source,candidates=map_nodes(refs)
    results,queries=load_paths(cohort,metric)
    ids={sid:r['graph_id'] for sid,r in source.items()}
    current,branches,assets,occurrences=evaluate_profile(refs,ids,results)
    baseline=read('provenance/expected-results/normalization-first-summary.json')
    require(current['assessable_paths']==baseline['saved_response_assessable_paths'], 'Normalization-first reference parity')
    require(current['exact_matches']==baseline['exact_recovered_paths'], 'Normalization-first exact match parity')
    types,distinct=distinct_node_recovery(source,results,branches)
    with (ROOT/'provenance/expected-results/distinct-node-reference.csv').open() as f:
        previous={r['node_type']:r for r in csv.DictReader(f)}
    for row in types:
        old=previous[row['node_type']]
        require((row['expected'],row['mapped'],row['found'])==(int(old['expected_distinct_source_ids']),int(old['uniquely_graph_mapped']),int(old['observed_in_any_associated_query'])),'Distinct-node parity')
    # Verify optimized expected-set scoring against original TestHarness NDCG
    # using small synthetic TRAPI messages built from the independently decoded paths.
    for pid in results:
        paths=results[pid]['paths'];edges={};aux={};analyses=[]
        for p in paths:
            eids=[]
            for j,(u,v) in enumerate(zip(p['nodes'],p['nodes'][1:])):
                eid=f"{p['path_id']}-{j}";edges[eid]={'subject':u,'object':v};eids.append(eid)
            aux[p['path_id']]={'edges':eids}
            analyses.append({'score':-p['rank'],'path_bindings':{'p0':{'ids':[p['path_id']]}}})
        message={'results':[{'analyses':analyses}],'knowledge_graph':{'edges':edges},'auxiliary_graphs':aux}
        for a in (a for a in assets if a['pair_id']==pid):
            actual=metric['pathfinder_ndcg'](message,[[n] for n in a['expected_nodes']],a['required'])
            require(abs(actual-a['ndcg_at_500'])<1e-12,f"Official NDCG parity: {a['asset_id']}")
    statuses=dict(Counter(r['status'] for r in source.values()))
    summary=dict(run_id='20261216T015815Z',selected_pairs=len(cohort),source_records=len(refs),population_pairs=population,
      intermediate_occurrences=len(occurrences),successful_queries=sum(q['query_successful'] for q in queries),returned_paths=sum(len(r['paths']) for r in results.values()),
      mapping_statuses=statuses,normalization_first=current,
      distinct=dict(expected=len(distinct),mapped=sum(r['graph_id'] is not None for r in distinct),
                    found=sum(r['found'] for r in distinct),query_evaluable=sum(r['query_evaluable'] for r in distinct)),
      definitions=dict(reference_policy='Normalization-first with all preferred/equivalent IDs; unique candidates only for every metric. Reference and asset metrics exclude collapsed or incomplete sequences and require compatible saved responses.',
         distinct_recovery='Normalization-first with all preferred/equivalent IDs; unique candidates only. Found / Mapped includes endpoints and mapped IDs without query evidence.',
         assets='Distinct expected intermediate-node sets of size 1 or 2 within a query; both nodes must co-occur for size 2.',
         mapping_reproduction='Replay complete cached graph lookup evidence; full graph scan not rerun.'),
      validation=dict(input_files_verified=verified,cohort_resampled_from_source=True,all_raw_response_hashes_verified=True,
         all_paths_reconstructed=True,all_asset_ndcg_scores_match_pinned_testharness=True,
         normalization_first_counts_reproduced=True,distinct_node_counts_reproduced=True))
    destination.mkdir(parents=True,exist_ok=True)
    out=destination/'results';tables=out/'tables';details=out/'details'
    tables.mkdir(parents=True,exist_ok=True);details.mkdir(exist_ok=True)
    write_json(details/'summary.json',summary)
    write_json(details/'assets.json',assets)
    write_json(details/'reference-results.json',branches)
    write_json(details/'distinct-nodes.json',distinct)
    write_csv(tables/'mapping-summary.csv',[dict(outcome=k,distinct_source_ids=v) for k,v in sorted(statuses.items())])
    write_csv(tables/'asset-summary.csv',[dict(mapping_policy='normalization_first',asset_type=k,**v,pass_rate=v['passed']/v['tests']) for k,v in current['assets'].items()])
    write_csv(tables/'reference-summary.csv',[
        dict(mapping_policy='normalization_first',metric='Any intermediate',found=current['any_intermediate_matches'],assessed=current['assessable_multihop_paths']),
        dict(mapping_policy='normalization_first',metric='All expected nodes',found=current['all_node_matches'],assessed=current['assessable_paths']),
        dict(mapping_policy='normalization_first',metric='Exact sequence',found=current['exact_matches'],assessed=current['assessable_paths']),
        dict(mapping_policy='normalization_first',metric='Exact multihop sequence',found=current['exact_multihop_matches'],assessed=current['assessable_multihop_paths'])])
    write_csv(tables/'node-type-recovery.csv',types)
    write_csv(details/'reference-results.csv',branches)
    write_csv(details/'intermediate-nodes.csv',occurrences)
    write_csv(details/'queries.csv',queries)
    write_csv(details/'mappings.csv',list(sorted(source.values(),key=lambda r:r['source_id'])))
    write_csv(details/'mapping-candidates.csv',candidates)
    with (details/'returned-paths.jsonl').open('w') as f:
        for pid in sorted(results):
            for path in results[pid]['paths']:f.write(json.dumps(path,sort_keys=True)+'\n')
    (out/'report.md').write_text(markdown_report(summary,types))
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check',action='store_true',help='Rebuild in temporary storage and verify committed report/results are identical.')
    args=parser.parse_args()
    if args.check:
        with tempfile.TemporaryDirectory(prefix='pathfinder-check-') as temp:
            dest=Path(temp);summary=build(dest)
            expected=[str(p.relative_to(dest)) for p in sorted((dest/'results').rglob('*')) if p.is_file()]
            actual=[str(p.relative_to(ROOT)) for p in sorted((ROOT/'results').rglob('*')) if p.is_file()]
            require(actual==expected, 'Generated result file set differs; remove obsolete results and regenerate')
            for name in expected:
                require((ROOT/name).exists() and (ROOT/name).read_bytes()==(dest/name).read_bytes(),f'Generated file differs: {name}; run reproduce.py')
        print(f'PASS: report and all {len(expected)-1} table/detail files reproduce byte-for-byte.')
    else:
        summary=build(ROOT)
        print('Generated results/report.md, results/tables/, and results/details/.')
    print(json.dumps({'mapping':summary['mapping_statuses'],'normalization_first':summary['normalization_first'],'distinct':summary['distinct']},indent=2))


if __name__=='__main__':
    main()
