"""Offline concurrency checks. No bridge or business API calls."""
import asyncio
import json
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'components/jd'))
from shopdate_workflows.concurrent_reads import ConcurrentReads


class ConcurrentTests(unittest.IsolatedAsyncioTestCase):
    def test_attribution_windows(self):
        from shopdate_workflows.metrics import analyze, window
        from shopdate_workflows.runner import attribution
        for task in ('daily','weekly'):
            args = ('symc','sycm:account:1','2026-01-15',task)
            rows = [dict(platform=args[0], store_key=args[1], date=d,
                         values=dict(payAmt=100+i, uv=50+i, payByrCnt=10))
                    for i,d in enumerate(window(*args))]
            result = attribution(analyze(*args,rows))
            self.assertEqual(result['delta_gmv'], 1 if task=='daily' else 49)
            self.assertEqual(result['contributions']['访客数(UV)']['current'],
                             56 if task=='daily' else 420)
            for value in (None,0,-1):
                for row in rows[-(7 if task=='weekly' else 1):]:
                    row['values']['payByrCnt']=value
                self.assertEqual(attribution(analyze(*args,rows))['status'],'unavailable')

    async def test_parallel_replay(self):
        from tb import mcp_server
        from shopdate_workflows import runner
        from shopdate_workflows.evidence import write_evidence
        from shopdate_workflows.metrics import window, JD_AMOUNT, JD_BUYERS, JD_UV
        from shopdate_workflows.mcp import install
        with tempfile.TemporaryDirectory() as tmp, patch.object(runner,'ROOT',Path(tmp)), \
             patch.object(mcp_server,'build',mcp_server.build), patch.object(mcp_server,'execute') as execute:
            install('jd')
            server=mcp_server.build()
            store='jd:mall:1'
            day='2026-01-15'
            dates=window('jd',store,day,'weekly')
            rows=[dict(platform='jd',store_key=store,date=d,compare_date=dates[i-1],
                       comparisons={},values={JD_AMOUNT:i*100,JD_UV:100,JD_BUYERS:10})
                  for i,d in enumerate(dates) if i>=7]
            path=Path(tmp)/'evidence.json'
            write_evidence(path,dict(platform='jd',store_key=store,identity_verified=True,rows=rows))
            args=dict(task='daily',date=day,store=store,evidence_path=str(path))
            cases=[args,dict(args,store='jd:mall:2'),dict(args,date='2026-01-14'),args]
            from mcp.server.mcpserver.exceptions import ToolError
            results=await asyncio.gather(*(server.call_tool('workflow',arg) for arg in cases), return_exceptions=True)
            self.assertEqual([isinstance(r,ToolError) for r in results],[False,True,True,False])
            self.assertIn('店铺',str(results[1]))
            self.assertIn('日期',str(results[2]))
            execute.assert_not_called()
            self.assertEqual(len(list(Path(tmp).rglob('report.json'))),2)

    async def test_cancel_one_then_all(self):
        reads = ConcurrentReads()
        stopped = asyncio.Event()

        async def worker(argv):
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        a, b = [asyncio.create_task(reads.run(worker, ['x'])) for _ in range(2)]
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        a.cancel()
        await asyncio.gather(a, return_exceptions=True)
        self.assertFalse(stopped.is_set())
        b.cancel()
        await asyncio.gather(b, return_exceptions=True)
        self.assertTrue(stopped.is_set())
        self.assertFalse(reads.pending)

    async def test_failure_is_not_cached(self):
        reads = ConcurrentReads()
        calls = []
        async def fail(argv):
            calls.append(argv)
            raise ValueError('failed')
        results = await asyncio.gather(*(reads.run(fail, ['x']) for _ in range(3)), return_exceptions=True)
        self.assertTrue(all(isinstance(r, ValueError) for r in results))
        with self.assertRaises(ValueError):
            await reads.run(fail, ['x'])
        self.assertEqual(len(calls), 2)

    async def test_mcp_calls(self):
        from tb import mcp_server
        from shopdate_workflows.mcp import install
        calls = []
        async def fake(argv, **kwargs):
            calls.append(tuple(argv))
            await asyncio.sleep(.02)
            return 0, 'ok', ''

        with patch.object(mcp_server, 'execute', fake), patch.object(mcp_server, 'build', mcp_server.build):
            install('jd')
            server = mcp_server.build()
            args = dict(store='jd:mall:1', command='shop-overview', args=['--date','2026-01-01'])
            async def check(name, inputs, count):
                calls.clear()
                results = await asyncio.gather(*(server.call_tool(name, arg) for arg in inputs))
                self.assertTrue(all(not r.is_error for r in results), str(results[0]))
                self.assertEqual(len(calls), count)
            await check('run', [args]*100, 1)
            await check('run', [args, dict(args,store='jd:mall:2'), dict(args,args=['--date','2026-01-02'])], 3)
            await check('run', [dict(args,command='after-sales-list',args=args['args']+['--all-pages'])]*2, 2)
            await check('run', [dict(args,command='product-items',args=args['args']+['--dimension',d]) for d in ['sku','spu']], 2)
            daily = dict(task='daily',store=args['store'],date='2026-01-01')
            await check('workflow', [daily]*3, 1)
            await check('workflow', [dict(daily,refresh=True)]*2, 2)

    async def test_overlapping_windows(self):
        from tb import mcp_server
        from shopdate_workflows.mcp import install
        calls = []

        async def fake(argv, **kwargs):
            calls.append(argv)
            await asyncio.sleep(.01)
            return 0, json.dumps(dict(platform='jd',store_key='jd:mall:1',date='2026-01-01',
                                      status='ok',workflow=argv[4],evidence={'path':'daily.json'})), ''

        with patch.object(mcp_server, 'execute', fake), patch.object(mcp_server, 'build', mcp_server.build):
            install('jd')
            server = mcp_server.build()
            daily = dict(task='daily',store='jd:mall:1',date='2026-01-01')
            weekly = dict(daily,task='weekly')
            await asyncio.gather(*(server.call_tool('workflow', x) for x in (weekly,daily,weekly,daily)))
            self.assertEqual(len(calls),2)
            self.assertEqual(calls[1][-2:],['--resume','daily.json'])
            await server.call_tool('workflow',weekly)
            self.assertNotIn('--resume',calls[-1])
            calls.clear()
            await asyncio.gather(*(server.call_tool('workflow', x) for x in
                (daily,dict(weekly,store='jd:mall:2'),dict(weekly,refresh=True))))
            self.assertEqual(len(calls),3)
            self.assertTrue(all('--resume' not in argv for argv in calls))

    async def test_two_daily_windows_feed_weekly(self):
        from tb import mcp_server
        from shopdate_workflows.mcp import install
        calls=[]
        async def fake(argv,**kwargs):
            calls.append(argv)
            await asyncio.sleep(.02)
            return 0,json.dumps(dict(platform='jd',store_key=argv[8],date=argv[6],
                       status='ok',workflow=argv[4],evidence={'path':argv[6]+'.json'})),''
        with patch.object(mcp_server,'execute',fake), patch.object(mcp_server,'build',mcp_server.build):
            install('jd')
            server=mcp_server.build()
            args=dict(task='daily',date='2026-01-14',store='jd:mall:1')
            cases=[args,dict(args,date='2026-01-13'),dict(args,task='weekly')]
            await asyncio.wait_for(asyncio.gather(*(server.call_tool('workflow',x) for x in cases)),3)
            self.assertEqual([a.count('--resume') for a in calls],[0,1,2])
            self.assertEqual(set(calls[-1][10::2]),{'2026-01-13.json','2026-01-14.json'})

    def test_ad_pagination_single_cursor(self):
        from shopdate_workflows.ad_source import merge_pages
        from shopdate_workflows.ad_source_live import Provider
        provider=Provider.__new__(Provider)
        from types import SimpleNamespace
        provider.ali=SimpleNamespace(REPORT_METRICS={'charge':None})
        provider._report=lambda body:body
        for kind in ('plan','item'):
            pages=[provider.page(kind,'2026-01-14',offset) for offset in (0,100,200)]
            self.assertEqual([p['offset'] for p in pages],[0,100,200])
            self.assertTrue(all(p['pageNo']==1 and p['pageSize']==100
                                and p['effectEqual']==15 for p in pages))
        first={'data':{'count':2,'list':[{'promotionId':1}]}}
        _,coverage=merge_pages([first,first],'promotionId')
        self.assertFalse(coverage['complete'])
        with self.assertRaisesRegex(ValueError,'官方总数'):
            merge_pages([first,{'data':{'count':3,'list':[]}}],'promotionId')

    def test_early_empty_page_never_saved(self):
        from shopdate_workflows.ad_source import acquire
        class Fake:
            def identity(self):
                return dict(loggedIn=True,uid='1')
            def switch(self,name):
                pass
            def scene(self,key,day):
                return dict(data=dict(list=[{}]))
            def page(self,kind,day,offset):
                rows=[dict(promotionId=i) for i in range(100)] if not offset else []
                return dict(info=dict(ok=True),data=dict(count=624,list=rows))
            def close(self):
                pass
        checkpoints=[]
        with self.assertRaisesRegex(ValueError,'提前空页'):
            acquire(Fake(),'sycm:account:1','2026-01-14',
                    save=lambda state:checkpoints.append(len(state['raw']['item_pages'])))
        self.assertEqual(max(checkpoints),1)

    def test_ad_overlap_resume_and_guardrails(self):
        from shopdate_workflows.ad_source import acquire, merge_pages
        from copy import deepcopy
        class Fake:
            def __init__(self):
                self.calls=[]
            def identity(self):
                return dict(loggedIn=True,uid='1')
            def switch(self,name):
                pass
            def scene(self,key,day):
                return dict(data=dict(list=[{}]))
            def page(self,kind,day,offset):
                self.calls.append((kind,offset))
                if kind=='plan':
                    raise RuntimeError('plan phase')
                rows=[dict(promotionId=i,memberId=1,charge=1.25,click=1,adPv=3,
                           alipayInshopAmt=2,alipayInshopNum=1) for i in range(offset,min(offset+100,324))]
                if offset==200:
                    return dict(info=dict(ok=True),data=dict(count=0,list=[]))
                if offset==199:
                    rows[0]['charge']+=1e-13
                return dict(info=dict(ok=True),data=dict(count=324,list=rows))
            def close(self):
                pass
        p=Fake()
        saved=[]
        def run(state):
            with self.assertRaisesRegex(RuntimeError,'plan phase'):
                acquire(p,'sycm:account:1','2026-01-14',state=state,
                        save=lambda s:saved.append(deepcopy(s)))
        run(None)
        self.assertEqual(p.calls,[('item',i) for i in (0,100,200,199,299)]+[('plan',0)])
        pages=saved[-1]['raw']['item_pages']
        self.assertEqual(len(pages[2]['data']['list']),100)
        rows,quality=merge_pages(pages,'promotionId')
        self.assertTrue(quality['complete'])
        self.assertEqual([r['promotionId'] for r in rows],list(range(324)))
        p.calls.clear()
        run(saved[-2])
        self.assertEqual(p.calls,[('item',299),('plan',0)])
        switched=Fake()
        switched.identity=lambda:dict(loggedIn=True,uid='2' if ('item',199) in switched.calls else '1')
        with self.assertRaisesRegex(ValueError,'账号身份'):
            acquire(switched,'sycm:account:1','2026-01-14')
        self.assertEqual(switched.calls[-1],('item',199))
        for field in ('memberId','promotionId','charge','click','alipayInshopAmt','alipayInshopNum','adPv'):
            damaged=deepcopy(pages)
            damaged[2]['data']['list'][0][field]+=1
            with self.assertRaisesRegex(ValueError,'边界'):
                merge_pages(damaged,'promotionId')

    def test_ad_recovery_rejects_invalid_responses(self):
        from shopdate_workflows.ad_source import page_ok, recover_empty_page
        for flag in ('errorCode','unlockUrl','redirectUrl','disableTime','lockSla'):
            self.assertFalse(page_ok({'info':{'ok':True,flag:1}}))
        for count,rows in [(624,[]),(624,[{}]),(623,[{},{}])]:
            with self.assertRaisesRegex(ValueError,'提前空页'):
                recover_empty_page(lambda i:dict(info=dict(ok=True),data=dict(count=count,list=rows)),
                                   200,624,'promotionId')

    def test_merge_checks_overlapping_days(self):
        from shopdate_workflows.reuse import merge_windows
        days = ['2026-01-01','2026-01-02','2026-01-03']
        store = 'sycm:account:1'
        def seed(dates):
            return dict(platform='symc',store_key=store,identity_verified=True,
                        rows=[dict(platform='symc',store_key=store,date=d,values={'uv':1}) for d in dates],
                        sources=[dict(date=d,command='home-table') for d in dates])
        a,b = seed(days[:2]),seed(days[1:])
        merged = merge_windows([a,b],'symc',store,days)
        self.assertEqual([row['date'] for row in merged['rows']],days)
        b['rows'][0]['values']['uv']=2
        with self.assertRaises(ValueError):
            merge_windows([a,b],'symc',store,days)
        b['identity_verified']=False
        with self.assertRaises(ValueError):
            merge_windows([b],'symc',store,days)

    def test_trend_anchor(self):
        from datetime import datetime
        from shopdate_workflows.focused import sales_rows
        from shopdate_workflows.metrics import CN, CORE, window
        store,day='sycm:account:1','2026-01-14'
        dates=window('symc',store,day,'weekly')
        stamps=[int(datetime.fromisoformat(d).replace(tzinfo=CN).timestamp()*1000) for d in dates]
        anchor={k:10 for k in CORE['symc']}
        anchor['userId']=11
        series={k:[v]*14 for k,v in anchor.items()}
        series['statDate']=stamps
        self.assertEqual(len(sales_rows(series,anchor,store,day)),14)
        for field,index,bad in [('uv',0,0),('payAmt',-1,9),('userId',1,12),
                                ('payRate',2,None),('statDate',0,stamps[1])]:
            broken={k:v[:] for k,v in series.items()}
            broken[field][index]=bad
            with self.assertRaises(ValueError):
                sales_rows(broken,anchor,store,day)

    def test_selective_recheck_never_splices_values(self):
        from shopdate_workflows.reuse import prepare_reuse
        days = ['2026-01-01','2026-01-02','2026-01-03']
        store = 'sycm:account:1'
        rows = [dict(platform='symc',store_key=store,date=d,values={'uv':v,'payAmt':42})
                for d,v in zip(days,[0,None,3])]
        seed = dict(platform='symc',store_key=store,identity_verified=True,rows=rows,
                    sources=[dict(date=d,command='home-table') for d in days])
        result = prepare_reuse(seed,'symc',store,days,retry_missing=['uv'])
        self.assertEqual(result['pending_dates'],[days[1]])
        self.assertEqual(result['rows'],[rows[0],rows[2]])
        self.assertEqual([s['date'] for s in result['sources']],result['reused_dates'])
        with self.assertRaises(ValueError):
            prepare_reuse(seed,'symc',store,days,retry_missing=['unknown'])
        with self.assertRaises(ValueError):
            prepare_reuse(seed,'symc',store,days,True,['uv'])
        self.assertEqual(prepare_reuse(seed,'symc',store,days,True)['pending_dates'],days)

    def test_ali_isolated(self):
        # Like the launcher, never import both tb packages in one interpreter.
        if '--ali' not in sys.argv:
            subprocess.run([sys.executable,'-B','-X','utf8',__file__,'--ali'],check=True)
            return
        from tb import mcp_server
        from shopdate_workflows.mcp import install
        calls = []
        async def fake(argv, **kwargs):
            calls.append(tuple(argv))
            await asyncio.sleep(.01)
            return 0, 'ok', ''

        from tb.core import accounts
        from io import StringIO
        current = dict(uid='42', nick='test', loggedIn=True, label='test')
        for scope, logged in [('taobao', True), ('taobao', False), ('1688', True)]:
            response = {'current': {scope: dict(current, loggedIn=logged)}, 'scopes': {}}
            with patch.object(accounts, '_ask', return_value=response), patch('sys.stdout', new_callable=StringIO) as out:
                accounts.cmd_list(None, None)
                self.assertEqual('sycm:account:42' in out.getvalue(), scope=='taobao' and logged)

        async def check():
            with patch.object(mcp_server, 'execute', fake):
                install('symc')
                server = mcp_server.build()
                args = dict(task='weekly', store='sycm:account:1',date='2026-01-01')
                results = await asyncio.gather(*(server.call_tool('workflow', arg)
                    for arg in [args, args, dict(args, store='sycm:account:2')]))
                self.assertTrue(all(not r.is_error for r in results))
                self.assertEqual(len(calls), 2)
                calls.clear()
                results = await asyncio.gather(*(server.call_tool('run',
                    dict(platform='sycm',command='home-table',args=['--date','2026-01-01'])) for _ in range(2)))
                self.assertTrue(all(not r.is_error for r in results))
                self.assertEqual(len(calls), 2)
                for task,extra in [('sales',{}),('item-traffic',{'item_id':'123'}),('ad-review',{})]:
                    calls.clear()
                    params=dict(args,task=task,**extra)
                    results=await asyncio.gather(*(server.call_tool('workflow', x) for x in
                        (params,params,dict(params,store='sycm:account:2'))))
                    self.assertTrue(all(not r.is_error for r in results))
                    self.assertEqual(len(calls),2)
        asyncio.run(check())

    def test_output_paths(self):
        from tb import mcp_server
        with tempfile.TemporaryDirectory() as tmp, patch.object(mcp_server, 'state_root', return_value=Path(tmp)):
            for char in 'ab':
                mcp_server.deliver('test',0,char*21000,'',slug='same')
            self.assertEqual({p.read_text() for p in Path(tmp).rglob('*.txt')},{'a'*21000,'b'*21000})


if __name__ == '__main__':
    if '--ali' in sys.argv:
        sys.path.insert(0, str(ROOT / 'components/ali'))
        unittest.main(argv=[__file__, 'ConcurrentTests.test_ali_isolated','ConcurrentTests.test_output_paths'])
    else:
        unittest.main()
