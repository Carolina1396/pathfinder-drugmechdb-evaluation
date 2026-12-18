"""ARAX response parsing and fixed-benchmark failure semantics."""
import copy
from pathlib import Path
import sys
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import compare_arax as compare
import reproduce as engine

def body():
    return {'message':{'results':[{'node_bindings':{'n0':{'ids':['D']},'n1':{'ids':['T']}},'analyses':[
        {'resource_id':'infores:arax','score':0.2,'path_bindings':{'p0':{'ids':['low']}}},
        {'resource_id':'infores:arax','score':0.9,'path_bindings':{'p0':{'ids':['high']}}}]}],
        'knowledge_graph':{'edges':{'e1':{'subject':'A','object':'D'},'e2':{'subject':'A','object':'T'},'e3':{'subject':'D','object':'T'}}},
        'auxiliary_graphs':{'high':{'edges':['e2','e1']},'low':{'edges':['e3']}}}}

class AraxComparison(unittest.TestCase):
    def decode(self,b):return compare.decode_response(b,'D','T',engine.metric_functions(),compare.helper())
    def test_missing_optional_status_and_version_preserve_unknown(self):
        paths,audit=self.decode(body())
        self.assertEqual([p['path_id'] for p in paths],['high','low'])
        self.assertEqual(paths[0]['nodes'],['D','A','T'])
        self.assertIsNone(audit['graph_release'])
    def test_conflicting_version_is_rejected(self):
        b=body();b['data_release_versions']={'infores:dogpark-tier0':'different'}
        with self.assertRaisesRegex(ValueError,'Graph release'):self.decode(b)
    def test_wrong_endpoint_or_worker_is_rejected(self):
        b=body();b['message']['results'][0]['node_bindings']['n0']['ids']=['OTHER']
        with self.assertRaisesRegex(ValueError,'endpoints'):self.decode(b)
        b=body();b['message']['results'][0]['analyses'][0]['resource_id']='infores:aragorn'
        with self.assertRaisesRegex(ValueError,'resource'):self.decode(b)
    def test_malformed_bound_path_is_not_an_empty_success(self):
        b=body();del b['message']['knowledge_graph']['edges']['e2']
        with self.assertRaisesRegex(ValueError,'reconstruction'):self.decode(b)
    def test_failed_query_keeps_fixed_denominator_without_mutating_outcome(self):
        nodes=['D','A','T'];refs=[dict(pair_id='q',reference_id='ref',structural_issues=[],original_record={'nodes':[dict(id=n,name=n,label='Protein') for n in nodes]},branches=[{'nodes':nodes}])]
        entries={'q':dict(success=False,source='D',target='T',paths=[])}
        fixed,branches,assets,_=compare.fixed_profile(refs,{n:n for n in nodes},entries)
        self.assertFalse(entries['q']['success'])
        self.assertEqual(fixed['assessable_paths'],1)
        self.assertEqual(fixed['assets']['1-node']['tests'],1)
        self.assertEqual(fixed['assets']['1-node']['passed'],0)
        conditional,*_=engine.evaluate_profile(refs,{n:n for n in nodes},entries)
        self.assertEqual(conditional['assessable_paths'],0)
    def test_successful_empty_response_has_no_paths(self):
        paths,_=self.decode({'message':{'results':[]}})
        self.assertEqual(paths,[])

if __name__=='__main__':unittest.main(verbosity=2)
