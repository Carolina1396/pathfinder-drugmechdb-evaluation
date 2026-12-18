#!/usr/bin/env python3
"""Compare a saved ARAX run with the frozen ARAGORN benchmark, entirely offline."""
import argparse
from collections import Counter
import copy
import csv
import gzip
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import tempfile
ROOT=Path(__file__).resolve().parent
_engine_spec=importlib.util.spec_from_file_location('benchmark_engine',ROOT/'reproduce.py')
engine=importlib.util.module_from_spec(_engine_spec)
_engine_spec.loader.exec_module(engine)

def save(path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,indent=2,sort_keys=True,ensure_ascii=False)+'\n')
def read(path):return json.loads(path.read_text())
def digest(raw):return hashlib.sha256(raw).hexdigest()
def helper():
    spec=importlib.util.spec_from_file_location('path_helpers',ROOT/'provenance/code/path_helpers.py')
    mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod);return mod

def decode_response(body,source,target,metric,path_helper):
    """Reject incompatible or undecodable responses rather than count them as misses."""
    message=body.get('message') or {};results=message.get('results') or []
    release=(body.get('data_release_versions') or {}).get('infores:dogpark-tier0')
    if release is not None and release!='1.0.2':raise ValueError('Graph release differs: '+str(release))
    if len(results)>1:raise ValueError('Expected at most one endpoint-pair result')
    if not results:return [],dict(resource_ids=[],missing_scores=0,tied_scores=0,graph_release=release,mapping_records_checked=0)
    bindings=results[0].get('node_bindings') or {}
    if path_helper.ids(bindings.get('n0'))!=[source] or path_helper.ids(bindings.get('n1'))!=[target]:raise ValueError('Returned endpoints differ from submitted IDs')
    analyses=results[0].get('analyses') or [];resources=sorted({a.get('resource_id','') for a in analyses})
    if analyses and any(r not in {'infores:arax','infores:shepherd-arax'} for r in resources):raise ValueError('Unexpected analysis resource: '+str(resources))
    for a in analyses:
        if a.get('score') is not None and not math.isfinite(float(a['score'])):raise ValueError('Non-finite score')
    decoded,errors,_=path_helper.returned_paths(body)
    if errors:raise ValueError('Path reconstruction errors: '+json.dumps(errors[:3]))
    ranked=metric['ranked_paths'](message);byid={p['path_id']:p for p in decoded}
    if len(ranked)!=len(set(ranked)) or len(ranked)!=len(decoded):raise ValueError('Duplicate or missing path binding')
    paths=[]
    for rank,pid in enumerate(ranked,1):
        p=byid[pid]
        if metric['path_curies'](message,pid)!=set(p['nodes']):raise ValueError('Path node-set mismatch')
        paths.append(dict(path_id=pid,rank=rank,score=p['score'],nodes=p['nodes']))
    scores=[a.get('score') for a in analyses];nonmissing=[s for s in scores if s is not None]
    return paths,dict(resource_ids=resources,missing_scores=sum(s is None for s in scores),tied_scores=len(nonmissing)-len(set(nonmissing)),graph_release=release)

def load_arax(run,cohort,metric):
    config=read(run/'config.json');path_helper=helper();entries={};rows=[]
    frozen_graph=read(ROOT/'data/graph-mapping/matched-graph-records.json')
    for case in cohort:
        pid=case['pair_id'];folder=run/'queries'/pid;mp=folder/'metadata.json'
        meta=read(mp) if mp.exists() else dict(outcome='not_collected')
        entry=dict(success=False,source=None,target=None,paths=[])
        row=dict(pair_id=pid,drug=case['drug'],disease=case['disease'],outcome=meta.get('outcome'),http_status=meta.get('http_status'),service_status=meta.get('service_status'),elapsed_seconds=meta.get('elapsed_seconds'),returned_paths=0,graph_release=None,resource_ids=[],missing_scores=0,tied_scores=0,mapping_records_checked=0,error=meta.get('error'))
        if pid in config['request_sha256']:
            raw=(folder/'request.json').read_bytes()
            engine.require(digest(raw)==config['request_sha256'][pid],'Request integrity: '+pid)
            q=json.loads(raw)['message']['query_graph'];path=next(iter(q['paths'].values()))
            entry.update(source=q['nodes'][path['subject']]['ids'][0],target=q['nodes'][path['object']]['ids'][0])
        response=folder/'response.json.gz'
        if response.exists():
            raw=gzip.decompress(response.read_bytes());engine.require(digest(raw)==meta['response_sha256'],'Response integrity: '+pid)
            try:body=json.loads(raw)
            except ValueError:body={};row['outcome']='invalid_json'
            if meta.get('http_status')==200 and isinstance(body.get('message'),dict) and str(body.get('status') or 'success').lower() in ('success','ok'):
                try:
                    paths,audit=decode_response(body,entry['source'],entry['target'],metric,path_helper)
                    kg=(body.get('message') or {}).get('knowledge_graph') or {};kg_nodes=kg.get('nodes') or {};checked=0
                    for gid,node in kg_nodes.items():
                        if gid in frozen_graph:
                            if engine.equivalents(node)!=engine.equivalents(frozen_graph[gid]):raise ValueError('Graph equivalent IDs changed for '+gid)
                            checked+=1
                    row.update(audit,mapping_records_checked=checked,outcome='success_with_paths' if paths else 'success_empty',returned_paths=len(paths))
                    for p in paths:p['pair_id']=pid
                    entry.update(success=True,paths=paths)
                except (ValueError,KeyError,TypeError) as e:row.update(outcome='incompatible_response',error=str(e))
            elif row['outcome']=='response_received':row['outcome']='service_error'
        entries[pid]=entry;rows.append(row)
    return entries,rows

def fixed_profile(refs,ids,entries):
    """Fixed benchmark score: unavailable submitted queries contribute zero hits.

    This does not relabel query outcomes: caller retains those in queries.csv and
    reports successful-query-only comparison separately.
    """
    scoring=copy.deepcopy(entries)
    for e in scoring.values():
        if e['source'] is not None and e['target'] is not None:e['success']=True
    return engine.evaluate_profile(refs,ids,scoring)

def verify_run(run):
    config=read(run/'config.json')
    for rel,h in config['input_sha256'].items():
        engine.require(digest((run/'snapshots'/rel).read_bytes())==h,'Snapshot integrity: '+rel)
        engine.require(digest((ROOT/rel).read_bytes())==h,'Benchmark changed since collection: '+rel)
    return config

def render(summary,types):
    a=summary['aragorn_fixed'];x=summary['arax_fixed'];status=summary['arax_query_outcomes'];lines=[
    '# ARAGORN vs ARAX Pathfinder: DrugMechDB comparison','',
    'Generated offline from saved CI responses. Both workers are evaluated with the same frozen normalization-first mappings and the same requests.','',
    f"ARAGORN run: `20261216T015815Z`. ARAX started: `{summary['started_at_utc']}`. Frozen mapping graph release: `1.0.2`. ARAX responses may omit release metadata; this prevents confirming complete graph-version parity.",'',
    f"The cohort contains 100 pairs and 212 source references; 98 pairs have query-ready endpoints. The fixed benchmark contains {a['assessable_paths']} usable references: {a['assessable_multihop_paths']} multihop and {a['assessable_paths']-a['assessable_multihop_paths']} direct. It is not reselected after seeing ARAX responses.",'',
    '## Query outcomes','', '| ARAX outcome | Pairs |','|---|---:|']
    for k,v in sorted(status.items()):lines.append(f'| {k} | {v} |')
    lines+=['','Preparation exclusions, transport/HTTP/service errors, incompatible responses and successful empty results are distinct. Full requests, responses and logs are retained in `queries/`. No automatic retries were made.','',
    '## Fixed benchmark','',
    '**Unavailable or incompatible query responses contribute zero to these fixed-denominator scores.** These scores include operational completion as well as recovery; errors are not evidence of biological absence. A successful-query-only comparison follows.','',
    '| Metric | ARAGORN | ARAX |','|---|---:|---:|']
    def row(label,num,den):
        return f"| {label} | {a[num]}/{a[den]} ({engine.percent(a[num],a[den])}) | {x[num]}/{x[den]} ({engine.percent(x[num],x[den])}) |"
    lines += [row('Any intermediate per reference','any_intermediate_matches','assessable_multihop_paths'),row('All expected nodes on one path','all_node_matches','assessable_paths'),row('Exact ordered sequence','exact_matches','assessable_paths'),row('Exact multihop sequence','exact_multihop_matches','assessable_multihop_paths')]
    lines.append(f"| Exact direct sequence | {a['exact_matches']-a['exact_multihop_matches']}/{a['assessable_paths']-a['assessable_multihop_paths']} | {x['exact_matches']-x['exact_multihop_matches']}/{x['assessable_paths']-x['assessable_multihop_paths']} |")
    for kind in ('1-node','2-node'):
        av=a['assets'][kind];xv=x['assets'][kind]
        lines+=[f"| {kind} assets | {av['passed']}/{av['tests']} ({engine.percent(av['passed'],av['tests'])}) | {xv['passed']}/{xv['tests']} ({engine.percent(xv['passed'],xv['tests'])}) |",f"| {kind} mean NDCG@500 | {av['mean_ndcg']:.4f} | {xv['mean_ndcg']:.4f} |"]
    lines+=[f"| Full-reference node-presence mean NDCG@500 | {a['mean_all_node_ndcg']:.4f} | {x['mean_all_node_ndcg']:.4f} |",'',
    'The first qualifying path contributes `1/log2(rank+1)`; absence in the top 500 contributes zero. Scores are averaged over assets, including zeroes. Returned paths are ordered by each worker’s score using the pinned TestHarness ordering; ties preserve response order. No cross-worker score magnitudes are compared.','',
    '## Pairs with compatible successful responses from both workers','',
    f"{summary['shared_success_pairs']} pairs contribute. Both columns use the exact same subset; this conditional comparison excludes operational failures and must not replace the fixed benchmark.",'',
    '| Metric | ARAGORN | ARAX |','|---|---:|---:|']
    aa=summary['aragorn_shared_success'];xx=summary['arax_shared_success']
    for label,num,den in [('Any intermediate','any_intermediate_matches','assessable_multihop_paths'),('Exact sequence','exact_matches','assessable_paths')]:lines.append(f"| {label} | {aa[num]}/{aa[den]} | {xx[num]}/{xx[den]} |")
    for kind in ('1-node','2-node'):
        av=aa['assets'][kind];xv=xx['assets'][kind];lines.append(f"| {kind} assets | {av['passed']}/{av['tests']} | {xv['passed']}/{xv['tests']} |")
    lines+=['','## Returned path lengths','', '| Hops | Usable reference sequences | ARAGORN top-500 paths | ARAX top-500 paths |','|---|---:|---:|---:|']
    lengths=summary['returned_hop_counts']
    for hops in sorted(set(lengths['aragorn'])|set(lengths['arax'])|set(summary['reference_hop_counts']),key=int):
        lines.append(f"| {hops} | {summary['reference_hop_counts'].get(hops,0)} | {lengths['aragorn'].get(hops,0)} | {lengths['arax'].get(hops,0)} |")
    lines+=['','A reference cannot match exactly when its hop count is absent from the returned set. These are observed path lengths, not a claim about all paths available in either graph.','', '## Distinct-node recovery','',
    'This table uses all 440 original source IDs, including endpoints, rather than only nodes in complete usable references. Recovery = Found / Mapped; all 412 uniquely mapped IDs remain in the denominator. A hit must occur in a compatible successful response for an associated pair.','',
    '| Source node type | Expected | Mapped | ARAGORN found | ARAX found | ARAGORN recovery | ARAX recovery |','|---|---:|---:|---:|---:|---:|---:|']
    for r in types:lines.append(f"| {r['node_type']} | {r['expected']} | {r['mapped']} | {r['aragorn_found']} | {r['arax_found']} | {engine.percent(r['aragorn_found'],r['mapped'])} | {engine.percent(r['arax_found'],r['mapped'])} |")
    lines.append(f"| **Total** | **{sum(r['expected'] for r in types)}** | **{sum(r['mapped'] for r in types)}** | **{sum(r['aragorn_found'] for r in types)}** | **{sum(r['arax_found'] for r in types)}** | **{engine.percent(sum(r['aragorn_found'] for r in types),sum(r['mapped'] for r in types))}** | **{engine.percent(sum(r['arax_found'] for r in types),sum(r['mapped'] for r in types))}** |")
    lines+=['','## Reproduction and limits','',
    f"Run `python3 compare_arax.py --run runs/{summary['run_name']} --check` from the repository root.",'',
    'The analysis replays frozen normalization and graph-mapping evidence. It does not normalize again or repeat a full graph scan. Endpoint bindings and overlapping graph-equivalence records are checked. Explicitly conflicting response graph releases are rejected; absent release metadata is recorded as unknown and is not treated as proof of version parity. Failed responses may provide no version evidence.','',
    'These runs were collected on different dates; deployment/model drift is not controlled. Four-hop search scope and a top-500 cutoff constrain recall. Node presence does not establish mechanism recovery. Edge predicates and directions are not part of exact node-sequence matching.','',
    '[Query audit](analysis/queries.csv) · [Per-pair comparison](analysis/pairs.csv) · [Reference evidence](analysis/references.json) · [Asset evidence](analysis/assets.json) · [Node-type CSV](analysis/node-types.csv) · [Summary JSON](analysis/summary.json)','']
    return '\n'.join(lines)

def build(run,destination):
    config=verify_run(run);engine.verify_inputs();cohort=engine.read('data/references/cohort.json');refs=engine.read('data/references/references.json');engine.verify_selection(refs,cohort)
    source,_=engine.map_nodes(refs);ids={k:v['graph_id'] for k,v in source.items()};metric=engine.metric_functions()
    aragorn,_=engine.load_paths(cohort,metric);arax,queries=load_arax(run,cohort,metric)
    old_branches=read(ROOT/'results/details/reference-results.json');eligible={(r['reference_id'],r['branch_index']) for r in old_branches if r['assessable']}
    frozen=refs  # Keep source branch indices intact; eligibility is verified below.
    ag,ag_refs,ag_assets,_=fixed_profile(frozen,ids,aragorn);ax,ax_refs,ax_assets,occurrences=fixed_profile(frozen,ids,arax)
    engine.require(ag['assessable_paths']==ax['assessable_paths']==160,'Fixed reference denominator changed')
    for rows in (ag_refs,ax_refs):
        engine.require({(r['reference_id'],r['branch_index']) for r in rows if r['assessable']}==eligible,'Fixed reference identities changed')
    expected=read(ROOT/'results/details/assets.json')
    key=lambda a:(a['pair_id'],tuple(a['expected_nodes']))
    engine.require({key(a) for a in expected}=={key(a) for a in ax_assets}=={key(a) for a in ag_assets},'Fixed asset definitions changed')
    for a in ax_assets:
        a['query_available']=arax[a['pair_id']]['success']
    for r in ax_refs:r['query_available']=arax[r['pair_id']]['success']
    common={pid for pid in aragorn if aragorn[pid]['success'] and arax[pid]['success']}
    commonrefs=[r for r in frozen if r['pair_id'] in common]
    ag_common,*_=engine.evaluate_profile(commonrefs,ids,aragorn);ax_common,*_=engine.evaluate_profile(commonrefs,ids,arax)
    _,node_branches,_,_=engine.evaluate_profile(refs,ids,arax)
    axtypes,axnodes=engine.distinct_node_recovery(source,arax,node_branches)
    with (ROOT/'results/tables/node-type-recovery.csv').open() as f:agtypes={r['node_type']:r for r in csv.DictReader(f)}
    types=[dict(node_type=r['node_type'],expected=r['expected'],mapped=r['mapped'],aragorn_found=int(agtypes[r['node_type']]['found']),arax_found=r['found'],arax_query_evaluable=r['query_evaluable']) for r in axtypes]
    # Check actual TRAPI responses against the pinned upstream NDCG for every asset.
    for pid in common:
        body=json.loads(gzip.decompress((run/'queries'/pid/'response.json.gz').read_bytes()))
        checks=[(a['expected_nodes'],a['required'],a['ndcg_at_500']) for a in ax_assets if a['pair_id']==pid]
        checks += [(r['mapped_nodes'],len(r['mapped_nodes']),r['all_nodes_ndcg']) for r in ax_refs if r['pair_id']==pid and r['assessable']]
        for nodes,required,expected_score in checks:
            score=metric['pathfinder_ndcg'](body['message'],[[n] for n in nodes],required)
            engine.require(abs(score-expected_score)<1e-12,'Upstream NDCG mismatch: '+pid)
    outcome=dict(Counter(q['outcome'] for q in queries));summary=dict(run_name=run.name,started_at_utc=config['started_at_utc'],arax_query_outcomes=outcome,arax_returned_paths=sum(len(e['paths']) for e in arax.values()),shared_success_pairs=len(common),aragorn_fixed=ag,arax_fixed=ax,aragorn_shared_success=ag_common,arax_shared_success=ax_common,arax_distinct=dict(expected=len(axnodes),mapped=sum(r['graph_id'] is not None for r in axnodes),found=sum(r['found'] for r in axnodes)),ndcg_matches_pinned_testharness=True)
    out=destination/'analysis';out.mkdir(parents=True,exist_ok=True)
    inputs={str(p.relative_to(run)):digest(p.read_bytes()) for p in sorted(run.rglob('*')) if p.is_file() and p.relative_to(run).parts[0] in ('queries','snapshots')};inputs['config.json']=digest((run/'config.json').read_bytes())
    save(out/'input-checksums.json',inputs)
    summary['analysis_code_sha256']={name:digest((ROOT/name).read_bytes()) for name in ('compare_arax.py','reproduce.py')}
    summary['reference_hop_counts']=dict(Counter(str(r['reference_hops']) for r in ag_refs if r['assessable']))
    summary['returned_hop_counts']={name:dict(Counter(str(len(p['nodes'])-1) for e in entries.values() for p in e['paths'][:500])) for name,entries in [('aragorn',aragorn),('arax',arax)]}
    summary['graph_release_unreported_pairs']=sum(q['outcome'].startswith('success') and q['graph_release'] is None for q in queries)
    summary['mapping_records_checked']=sum(q['mapping_records_checked'] for q in queries)
    pair_rows=[]
    for case in cohort:
        pid=case['pair_id'];row=dict(pair_id=pid,drug=case['drug'],disease=case['disease'],arax_outcome=next(q['outcome'] for q in queries if q['pair_id']==pid))
        for name,branches,assets in [('aragorn',ag_refs,ag_assets),('arax',ax_refs,ax_assets)]:
            group=[r for r in branches if r['pair_id']==pid and r['assessable']]
            row[name+'_references']=len(group)
            row[name+'_multihop_references']=sum(r['reference_hops']>1 for r in group)
            row[name+'_any_intermediate_matches']=sum(bool(r['any_intermediate_found']) for r in group)
            row[name+'_exact_matches']=sum(bool(r['exact_sequence_found']) for r in group)
            for kind in ('1-node','2-node'):
                sub=[a for a in assets if a['pair_id']==pid and a['asset_type']==kind]
                row[name+'_'+kind+'_tests']=len(sub);row[name+'_'+kind+'_passed']=sum(a['passed'] for a in sub)
        pair_rows.append(row)
    engine.write_csv(out/'pairs.csv',pair_rows)
    save(out/'summary.json',summary);save(out/'references.json',ax_refs);save(out/'assets.json',ax_assets);save(out/'distinct-nodes.json',axnodes)
    engine.write_csv(out/'queries.csv',queries);engine.write_csv(out/'node-types.csv',types);engine.write_csv(out/'intermediate-nodes.csv',occurrences)
    with (out/'returned-paths.jsonl').open('w') as f:
        for pid,e in sorted(arax.items()):
            for p in e['paths']:f.write(json.dumps(p,sort_keys=True)+'\n')
    (destination/'report.md').write_text(render(summary,types))
    return summary

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',type=Path,required=True);p.add_argument('--check',action='store_true');p.add_argument('--inspect',action='store_true');a=p.parse_args();run=a.run.resolve()
    if a.inspect:
        verify_run(run);_,rows=load_arax(run,engine.read('data/references/cohort.json'),engine.metric_functions())
        for row in rows:
            if row['outcome'] not in ('not_collected','preparation_excluded'):print(json.dumps(row),flush=True)
        return
    if a.check:
        with tempfile.TemporaryDirectory(prefix='arax-check-') as tmp:
            dest=Path(tmp);summary=build(run,dest)
            expected={str(p.relative_to(dest)) for p in dest.rglob('*') if p.is_file()}
            actual={str(p.relative_to(run)) for p in (run/'analysis').rglob('*') if p.is_file()}|{'report.md'}
            engine.require(expected==actual,'Comparison output file set differs')
            for p in dest.rglob('*'):
                if p.is_file():engine.require(p.read_bytes()==(run/p.relative_to(dest)).read_bytes(),'Generated comparison differs: '+str(p.relative_to(dest)))
        print('PASS: comparison report and analysis reproduce byte-for-byte.')
    else:summary=build(run,run)
    print(json.dumps(summary,indent=2))
if __name__=='__main__':main()
