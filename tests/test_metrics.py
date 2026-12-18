"""Boundary tests for metric interpretation and query scope; standard library only."""
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from reproduce import metric_functions, first_hit, ndcg, evaluate_profile, distinct_node_recovery


def response_paths(*sequences):
    return [dict(rank=i,path_id=f'p{i}',nodes=list(nodes),score=1/i) for i,nodes in enumerate(sequences,1)]


class MetricBoundaries(unittest.TestCase):
    def test_nodes_cannot_be_combined_across_paths(self):
        paths=response_paths(['D','A','T'],['D','B','T'])
        self.assertIsNone(first_hit(paths,{'A','B'}))
        self.assertEqual(first_hit(paths,{'A'})['rank'],1)

    def test_rank_cutoff_and_first_hit_score(self):
        self.assertEqual(ndcg({'rank':3}),0.5)
        self.assertEqual(ndcg({'rank':501}),0)
        self.assertEqual(ndcg(None),0)

    def test_extra_nodes_and_reordered_nodes_pass_presence_not_exact(self):
        sequence=['D','A','B','T']
        refs=[dict(pair_id='q',reference_id='ref',structural_issues=[],
                   original_record={'nodes':[{'id':n,'name':n,'label':'Protein'} for n in sequence]},
                   branches=[{'nodes':sequence}])]
        results={'q':dict(success=True,source='D',target='T',paths=response_paths(['D','B','X','A','T']))}
        summary,branches,assets,_=evaluate_profile(refs,{n:n for n in sequence},results)
        self.assertEqual(summary['all_node_matches'],1)
        self.assertEqual(summary['exact_matches'],0)
        self.assertEqual(summary['assets']['1-node']['tests'],2)
        self.assertEqual(summary['assets']['2-node']['tests'],1)
        self.assertTrue(all(set(a['expected_nodes']) <= {'A','B'} for a in assets))

    def test_unusable_sequences_do_not_create_reference_hits_or_assets(self):
        sequence=['D','A','B','T']
        refs=[dict(pair_id='q',reference_id='ref',structural_issues=[],
                   original_record={'nodes':[{'id':n,'name':n,'label':'Protein'} for n in sequence]},
                   branches=[{'nodes':sequence}])]
        results={'q':dict(success=True,source='D',target='T',paths=response_paths(sequence))}
        for ids in ({'D':'D','A':None,'B':'B','T':'T'},
                    {'D':'D','A':'B','B':'B','T':'T'}):
            with self.subTest(ids=ids):
                summary,branches,assets,_=evaluate_profile(refs,ids,results)
                self.assertEqual(summary['assessable_paths'],0)
                self.assertIsNone(branches[0]['any_intermediate_found'])
                self.assertEqual(assets,[])

    def test_unrelated_query_does_not_supply_distinct_node_hit(self):
        source={'A':dict(source_id='A',node_type='Protein',graph_id='A',pairs=['q1'])}
        results={'q1':dict(paths=response_paths(['D','T'])),
                 'q2':dict(paths=response_paths(['D','A','T']))}
        table,detail=distinct_node_recovery(source,results,[{'pair_id':'q1','saved_query_matches':True},
                                                         {'pair_id':'q2','saved_query_matches':True}])
        self.assertEqual(table[0]['mapped'],1)
        self.assertEqual(table[0]['found'],0)
        self.assertEqual(table[0]['recovery'],0)

    def test_mapped_without_query_stays_in_recovery_denominator(self):
        source={'A':dict(source_id='A',node_type='Protein',graph_id='A',pairs=['skipped'])}
        table,detail=distinct_node_recovery(source,{},[])
        self.assertEqual(table[0]['mapped'],1)
        self.assertEqual(table[0]['query_evaluable'],0)
        self.assertEqual(table[0]['recovery'],0)

    def test_upstream_score_sort_and_duplicate_equivalents(self):
        m=metric_functions()
        msg={'results':[{'analyses':[{'score':1,'path_bindings':{'p0':{'ids':['low']}}},
                                    {'score':3,'path_bindings':{'p0':{'ids':['high']}}}]}],
             'knowledge_graph':{'edges':{'e':{'subject':'A','object':'T'}}},
             'auxiliary_graphs':{'low':{'edges':['e']},'high':{'edges':['e']}}}
        self.assertEqual(m['ranked_paths'](msg),['high','low'])
        self.assertEqual(m['pathfinder_ndcg'](msg,[['A'],['A','alias']],2),0)


if __name__=='__main__':
    unittest.main(verbosity=2)
