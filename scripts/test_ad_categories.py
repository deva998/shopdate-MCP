"""Offline checks for official category joins. Never start a browser or bridge."""
from pathlib import Path
from datetime import datetime,timezone
import sys
import unittest
import tempfile
import subprocess

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'components/jd'))
from shopdate_workflows.ad_categories import valid_mapping, rank_candidates, map_ranked, expand_sales, RANK, PRICE
from shopdate_workflows.ad_runner import load_category_cache
from shopdate_workflows.evidence import write_evidence
from shopdate_workflows.metrics import CN

DAY='2026-01-14'
STORE='sycm:account:1'
TREE=[dict(id='1',names=['A'],path=['1'],sales=12),
      dict(id='2',names=['A','B'],path=['1','2'],sales=12),
      dict(id='3',names=['A','B','C'],path=['1','2','3'],sales=0)]
CATALOG={c['id']:c for c in TREE}


def sample(i):
    return dict(itemId={'value':i},item=dict(itemId=i,categoryId=3,userId='seller'),
                statDate={'value':int(datetime.fromisoformat(DAY).replace(tzinfo=CN).timestamp()*1000)},
                cateId={'value':3},cateLevel1Id={'value':1},sellerId={'value':'seller'})


def response(rows):
    return {'code':0,'data':{'recordCount':len(rows),'data':rows}}


class CategoryTests(unittest.TestCase):
    def test_acquire_and_resume(self):
        from shopdate_workflows.ad_source import acquire
        from shopdate_workflows.ad_review import analyze_ads
        import json
        calls=[]
        def metrics(n):
            return dict(charge=n,click=n,alipayInshopAmt=2*n,alipayInshopNum=n,adPv=4*n)
        class Provider:
            def identity(self):return dict(loggedIn=True,uid=1)
            def switch(self,name):pass
            def close(self):pass
            def scene(self,scene,day):
                return dict(data=dict(list=[metrics(4 if scene=='keyword' else 0)]))
            def page(self,kind,day,offset):
                rows=([dict(metrics(int(i<5)),promotionId=i) for i in range(1,6)]
                      if kind=='item' else [dict(metrics(4),campaignId=1,bizCode='onebpSearch')])
                return dict(data=dict(list=rows,count=len(rows)))
            def sales(self,day):
                return dict(overview={day:dict(payAmt=12)},categories=dict(code=0,data=[
                    dict(cateId=1,cateName='A',payAmt=12,children=[
                        dict(cateId=3,cateName='C',isLeaf='Y',payAmt=12)])]))
            def ranked_items(self,day,page):
                calls.append(page)
                return response([sample(i) for i in range(1,4)])
            def price(self,i):
                calls.append(i)
                return dict(cateId=3,cateName='A&gt;C')
        p=Provider()
        first=acquire(p,STORE,DAY,category_limit=4)
        self.assertEqual(first['pending_category_ids'],['5'])
        state=json.loads(json.dumps(first['acquisition_state'],sort_keys=True))
        state['mappings']['5']=dict(cateId=None,path=[])
        second=acquire(p,STORE,DAY,state=state,category_limit=1)
        self.assertEqual(calls,[1,'4','5'])
        self.assertEqual(first['channels'],second['channels'])
        before,after=[analyze_ads(x,STORE,DAY) for x in (first,second)]
        self.assertEqual(before['status'],'partial')
        self.assertEqual(after['status'],'ok')
        self.assertEqual(before['totals'],after['totals'])
        self.assertEqual(after['totals']['roi'],2)
        self.assertEqual(after['quality']['unmatched_items'],0)
        with self.assertRaisesRegex(ValueError,'未核实'):
            acquire(p,STORE,DAY,state=state,category_seed=dict(first,identity_verified=False))

    def test_incomplete_cache(self):
        self.assertTrue(valid_mapping(dict(cateId=3,path=['A','B'])))
        for invalid in (dict(cateId=0,path=['A']),dict(cateId=3,path=['A',' ']),dict(path=['A']),{}):
            self.assertFalse(valid_mapping(invalid))

    def test_rank_matching(self):
        def run(row):
            return rank_candidates(response([row]),DAY,{'9'},CATALOG)
        self.assertEqual(run(sample(9))['9']['path'],['A','B','C'])
        self.assertEqual(run(sample(8)),{})
        for field,value in [('cateId',2),('sellerId','other'),('cateLevel1Id',2),
                            ('item',dict(itemId=8,userId='seller',categoryId=3))]:
            self.assertFalse(run(dict(sample(9),**{field:value})))
        with self.assertRaises(ValueError):run(dict(sample(9),statDate=0))
        with self.assertRaises(ValueError):
            rank_candidates(response([sample(9),sample(9)]),DAY,{'9'},CATALOG)

    def test_cap_and_resume(self):
        calls=[]
        class Provider:
            def ranked_items(self,day,page):
                calls.append((day,page))
                return response([sample(i) for i in range(1,11)])
        state={'mappings':{}}
        ids=list(map(str,range(1,11)))
        for offset in (0,5):
            self.assertEqual(map_ranked(state,Provider(),DAY,ids[offset:],CATALOG,
                                         lambda:None,lambda s:None,5),5)
        self.assertEqual(calls,[(DAY,1)])
        self.assertEqual(set(state['mappings']),set(ids))

    def test_cache_scope(self):
        with tempfile.TemporaryDirectory() as tmp:
            f=Path(tmp)/'symc'/'sycm_account_1'/DAY/'ad-review'/'test'/'evidence.json'
            items=[dict(id=str(i),category_id='3',official_path=['A','B','C'],category_mapping_source=s,
                        category_observed_at=datetime.now(timezone.utc).isoformat()) for i,s in enumerate((PRICE,RANK))]
            write_evidence(f,dict(platform='symc',store_key=STORE,date=DAY,identity_verified=True,items=items))
            self.assertEqual(len(load_category_cache(tmp,STORE,day=DAY)['items']),2)
            self.assertEqual(len(load_category_cache(tmp,STORE,day='2026-01-15')['items']),1)
            self.assertIsNone(load_category_cache(tmp,'sycm:account:2',day=DAY))

    def test_leaf_projection(self):
        if '--ali' not in sys.argv:
            subprocess.run([sys.executable,'-B',__file__,'--ali'],check=True)
            return
        class Provider:
            def leaf_page(self,day,root,page):
                self.calls+=1
                return response([dict(cateId=3,cateName='C',payAmt=10),dict(cateId=4,cateName='D',payAmt=2)])
        provider=Provider()
        provider.calls=0
        state=dict(raw=dict(sales=dict(categories=dict(data=[dict(cateId=1,payAmt=12,
            children=[dict(cateId=2,payAmt=12,children=[dict(cateId=3,isLeaf='Y',payAmt=0)])])]))))
        def run():
            return expand_sales(state,TREE,provider,DAY,lambda:None,lambda s:None)
        self.assertEqual(expand_sales(state,TREE,provider,DAY,lambda:None,lambda s:None,fetch_missing=False),TREE)
        self.assertEqual(state['unresolved_leaf_roots'],['1'])
        self.assertEqual(provider.calls,0)
        self.assertEqual([x['sales'] for x in run()],[12,10,2])
        self.assertFalse(state['unresolved_leaf_roots'])
        self.assertEqual(run()[1]['path'],['1','3'])
        self.assertEqual(provider.calls,1)
        snap=state['raw']['sales']['leaf_reports']['1']
        snap['pages'][0]['data']['data'][0]['payAmt']=9
        self.assertEqual(run(),TREE)
        self.assertEqual(state['unresolved_leaf_roots'],['1'])
        # An official empty set with a zero root does not invent a leaf.
        snap['pages']=[response([])]
        self.assertEqual(run(),TREE)
        self.assertEqual(state['unresolved_leaf_roots'],['1'])
        zeros=[dict(r,sales=0) for r in TREE]
        out=expand_sales(state,zeros,provider,DAY,lambda:None,lambda s:None)
        self.assertTrue(out[0]['empty_leaf_set'])
        self.assertEqual(len(out),1)
        self.assertEqual(state['unresolved_leaf_roots'],[])
        snap['day']='2026-01-01'
        with self.assertRaises(ValueError):run()


if __name__=='__main__':
    sys.path.insert(0,str(ROOT/'components/ali'))
    unittest.main(argv=[__file__,'CategoryTests.test_leaf_projection'] if '--ali' in sys.argv else None)
