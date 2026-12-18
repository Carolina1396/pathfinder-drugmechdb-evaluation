#!/usr/bin/env python3
"""Collect frozen Pathfinder requests from ARAX CI; resumable, no automatic retries."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import time
import urllib.request
import urllib.error

ROOT=Path(__file__).resolve().parent
ENDPOINT='https://shepherd.ci.transltr.io/arax/query'
def now():return datetime.now(timezone.utc).isoformat()
def save(p,v):
    p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(v,indent=2,sort_keys=True)+'\n')
def sha(raw):return hashlib.sha256(raw).hexdigest()
def init_run(run):
    config=run/'config.json'
    if config.exists():return json.loads(config.read_text())
    run.mkdir(parents=True,exist_ok=True)
    cohort=json.loads((ROOT/'data/references/cohort.json').read_text())
    files=['data/references/cohort.json','data/references/references.json','results/details/reference-results.json','results/details/assets.json','results/details/distinct-nodes.json','results/details/summary.json','data/normalization/strict-normalization.snapshot.json','data/graph-mapping/mappings.json','reproduce.py','collect_arax.py']
    fingerprints={name:sha((ROOT/name).read_bytes()) for name in files}
    for name in files:
        p=run/'snapshots'/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes((ROOT/name).read_bytes())
    requests={}
    for case in cohort:
        pid=case['pair_id'];original=ROOT/'data/queries'/pid
        meta=json.loads((original/'metadata.json').read_text())
        if meta.get('http_status') is None:
            save(run/'queries'/pid/'metadata.json',dict(pair_id=pid,outcome='preparation_excluded',reason=meta.get('reason')))
        else:
            raw=(original/'request.json').read_bytes();p=run/'queries'/pid/'request.json';p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(raw);requests[pid]=sha(raw)
    data=dict(started_at_utc=now(),endpoint=ENDPOINT,environment='ci',cohort_pairs=100,query_ready_pairs=len(requests),baseline_run='20261216T015815Z',mapping_policy='normalization_first_unique_only',fixed_usable_references=160,request_sha256=requests,input_sha256=fingerprints,concurrency=2,client_timeout_seconds=330,automatic_retries=0,source_commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip())
    save(config,data)
    try:
        with urllib.request.urlopen('https://shepherd.ci.transltr.io/arax/openapi.json',timeout=30) as response:raw=response.read()
        (run/'snapshots/arax-openapi.json').write_bytes(raw)
    except Exception as e:save(run/'snapshots/openapi-error.json',dict(error=str(e)))
    return data

def collect_one(run,pid,config):
    folder=run/'queries'/pid;raw=(folder/'request.json').read_bytes()
    if sha(raw)!=config['request_sha256'][pid]:raise ValueError('Request changed: '+pid)
    meta=dict(pair_id=pid,url=config['endpoint'],started_at_utc=now(),http_status=None,request_sha256=sha(raw));start=time.monotonic();body=None
    request=urllib.request.Request(config['endpoint'],data=raw,headers={'Content-Type':'application/json','Accept':'application/json'},method='POST')
    try:
        with urllib.request.urlopen(request,timeout=config['client_timeout_seconds']) as response:
            meta['http_status']=response.status;save(folder/'headers.json',dict(response.headers));body=response.read()
        meta['outcome']='response_received'
    except urllib.error.HTTPError as e:
        meta.update(http_status=e.code,outcome='http_error',error=str(e));save(folder/'headers.json',dict(e.headers));body=e.read()
    except Exception as e:meta.update(outcome='transport_error',error=type(e).__name__+': '+str(e))
    if body is not None:
        (folder/'response.json.gz').write_bytes(gzip.compress(body,mtime=0));meta.update(response_sha256=sha(body),response_bytes=len(body))
        try:
            parsed=json.loads(body);meta.update(service_status=parsed.get('status'),data_release_versions=parsed.get('data_release_versions'),returned_results=len((parsed.get('message') or {}).get('results') or []));save(folder/'logs.json',parsed.get('logs') or [])
        except (ValueError,AttributeError) as e:meta.update(outcome='invalid_json',error=str(e))
    meta.update(elapsed_seconds=round(time.monotonic()-start,3),completed_at_utc=now());save(folder/'metadata.json',meta)
    return meta

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--run',type=Path,required=True);p.add_argument('--pairs',nargs='*',help='Pilot pair IDs; omit to collect all remaining requests');a=p.parse_args();run=a.run.resolve();config=init_run(run)
    for name,h in config['input_sha256'].items():
        if sha((ROOT/name).read_bytes())!=h:raise ValueError('Frozen input changed: '+name)
    selected=a.pairs or sorted(config['request_sha256'])
    if not set(selected)<=set(config['request_sha256']):raise ValueError('Unknown or unqueryable pair')
    pending=[pid for pid in selected if not (run/'queries'/pid/'metadata.json').exists()]
    print('Run:',run,'Pending:',len(pending),flush=True)
    with ThreadPoolExecutor(max_workers=config['concurrency']) as pool:
        futures={pool.submit(collect_one,run,pid,config):pid for pid in pending}
        for f in as_completed(futures):
            m=f.result();print(m['pair_id'],m['outcome'],m['http_status'],m.get('service_status'),m['elapsed_seconds'],'seconds',flush=True)
    print('Collection complete for selected pairs.',flush=True)
if __name__=='__main__':main()
