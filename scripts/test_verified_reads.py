"""Offline regression coverage for the Ali store-bound read path."""
import asyncio
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]

if __name__ != "__main__":
    class VerifiedReadSubprocessTests(unittest.TestCase):
        def test_ali_store_bound_reads(self):
            subprocess.run([sys.executable, "-B", __file__], check=True)
else:
    sys.path[:0] = [str(ROOT / "components/ali"), str(ROOT / "components/jd")]
    from tb import mcp_server
    from tb.verified_reads import historical_read, main
    from tb.platforms.sycm import cli
    from tb.core import accounts, bridge, modules, transport
    from shopdate_workflows.concurrent_reads import ConcurrentReads
    from tb.home_table_reuse import HomeTableReuse, report_baseline
    from tb.bridge_queue import BridgeQueue
    from datetime import date, datetime, timedelta, timezone
    import json

    ARGS = ["--date", "2026-01-14", "--end-date", "2026-01-14", "--raw"]
    STORE = "sycm:account:1"

    class VerifiedReadsTests(unittest.IsolatedAsyncioTestCase):
        async def test_share_only_the_exact_store_date_and_query(self):
            invocations = []

            async def execute(argv):
                invocations.append(tuple(argv))
                await asyncio.sleep(.015)
                return 0, "sample", ""

            with patch.object(mcp_server, "execute", execute):
                server = mcp_server.build(shared_reads=ConcurrentReads())
                bound = dict(platform="sycm", store=STORE, command="home-table", args=[*ARGS, "--no-crc"])
                independent = [
                    dict(bound, store="sycm:account:2"),
                    dict(bound, args=["--date", "2026-01-13", *ARGS[2:], "--no-crc"]),
                    dict(bound, args=[*ARGS, "--fields", "payAmt"]),
                ]
                responses = await asyncio.gather(
                    *(server.call_tool("run", args) for args in [bound, bound, bound, *independent]))
                self.assertTrue(all(not result.is_error for result in responses))
                self.assertEqual(len(invocations), 4)
                await server.call_tool("run", bound)
                self.assertEqual(len(invocations), 5)

        async def test_home_table_reuses_only_matching_store_and_days(self):
            calls = []
            async def execute(argv):
                args = list(argv)
                shop = args[5]
                start = date.fromisoformat(args[args.index('--date')+1])
                end = date.fromisoformat(args[args.index('--end-date')+1])
                calls.append((shop,start.day,end.day))
                row = {field:{"value": 0} for field in
                       ("payAmt","netPaymentAmount","uv","payByrCnt","payRate","payPct")}
                return 0,json.dumps({"data":{(start+timedelta(days=i)).isoformat():row
                                for i in range((end-start).days+1)}}),""
            with patch.object(mcp_server,"execute",execute):
                server = mcp_server.build(shared_reads=ConcurrentReads())
                async def call(start,end,store=STORE,refresh=False):
                    result=await server.call_tool("run",dict(platform="sycm",command="home-table",store=store,
                        args=["--date",f"2026-01-{start:02}","--end-date",f"2026-01-{end:02}","--raw"],
                        refresh=refresh))
                    self.assertFalse(result.is_error,result)
                    return result.content[0].text
                await call(12,14)
                out = await call(13,15)
                self.assertIn("使用同店已核验历史概况",out)
                await call(13,14)
                await call(13,14,"sycm:account:2")
                await call(13,14,refresh=True)
                self.assertEqual(calls,[(STORE,12,14),(STORE,15,15),("sycm:account:2",13,14),(STORE,13,14)])

        async def test_workflow_snapshot_feeds_ordinary_raw_home_table(self):
            from shopdate_workflows.evidence import write_evidence
            from shopdate_workflows.mcp import install
            from tempfile import TemporaryDirectory
            day = "2026-01-14"
            stamp = datetime.now(timezone.utc).isoformat()
            values = {field:{"value":0} for field in
                      ("payAmt","netPaymentAmount","uv","payByrCnt","payRate","payPct")}
            with TemporaryDirectory() as tmp, patch.object(mcp_server,"build",mcp_server.build):
                evidence = Path(tmp)/"evidence.json"
                doc = write_evidence(evidence,{
                    "platform":"symc","store_key":STORE,"identity_verified":True,
                    "rows":[{"platform":"symc","store_key":STORE,"date":day}],
                    "sources":[{"date":day,"command":"home-table","raw":{day:values},
                                "request_timestamp":stamp}]})
                calls=[]
                async def execute(argv,**kwargs):
                    calls.append(argv)
                    return 0,json.dumps({"status":"ok","date":day,"platform":"symc","store_key":STORE,
                             "workflow":"daily","evidence":{"path":str(evidence),"sha256":doc["sha256"]}}),""
                with patch.object(mcp_server,"execute",execute):
                    install("symc")
                    server=mcp_server.build()
                    await server.call_tool("workflow",dict(date=day,store=STORE,task="daily"))
                    result=await server.call_tool("run",dict(platform="sycm",store=STORE,command="home-table",args=ARGS))
                    self.assertIn("使用同店已核验历史概况",result.content[0].text)
                    self.assertEqual(len(calls),1)

        def test_home_report_calculation_excludes_target_day(self):
            start=date(2026,1,7)
            rows={}
            for i,amount in enumerate([10,20,30,40,50,60,70,900]):
                rows[(start+timedelta(days=i)).isoformat()]={"payAmt":{"value":amount},
                       "uv":{"value":100+i},"payByrCnt":{"value":10+i}}
            text=report_baseline(json.dumps({"data":rows}),"2026-01-14")
            proof=json.loads(text[text.index("{"):])
            self.assertEqual(proof["历史窗口"],["2026-01-07","2026-01-13"])
            self.assertEqual(proof["前七日中位数"]["payAmt_med"],40)
            self.assertAlmostEqual(sum(proof["较前日"]["分项贡献金额"].values()),830,places=1)

        async def test_failed_window_is_shared_and_can_be_retried(self):
            calls = []
            async def execute(argv):
                calls.append(argv)
                await asyncio.sleep(.02)
                return 1,"","upstream failed"
            with patch.object(mcp_server,"execute",execute):
                server=mcp_server.build(shared_reads=ConcurrentReads())
                args=dict(platform="sycm",store=STORE,command="home-table",args=ARGS)
                async def call():
                    from mcp.server.mcpserver.exceptions import ToolError
                    with self.assertRaisesRegex(ToolError,"upstream failed"):
                        await server.call_tool("run",args)
                await asyncio.gather(call(),call(),call())
                self.assertEqual(len(calls),1)
                await call()
                self.assertEqual(len(calls),2)

        async def test_partial_rows_and_expired_rows_are_fetched_again(self):
            cache = HomeTableReuse(ttl=0)
            calls = []
            async def fetch(start,end):
                calls.append(start)
                return 0,json.dumps({"data":{start:{}}}),""
            for _ in range(2):
                await cache.query(STORE,["2026-01-14"],fetch)
            self.assertEqual(len(calls),2)
            self.assertFalse(cache.rows)

        async def test_queue_priorities_and_cancelled_waiter(self):
            queue = BridgeQueue()
            order = []
            async def work(label,priority):
                async with queue.reserve(priority,1):
                    order.append(label)
            async with queue.reserve(1,1):
                jobs=[asyncio.create_task(work(*item)) for item in
                      [("slow",2),("fast",0),("abandoned",0),("switch",-1),("after",0)]]
                await asyncio.sleep(0)
                jobs[2].cancel()
                await asyncio.gather(jobs[2],return_exceptions=True)
            await asyncio.gather(*(job for job in jobs if not job.cancelled()))
            self.assertEqual(order,["fast","slow","switch","after"])
            self.assertIsNone(queue.active)

        def test_identity_changed_withholds_result_and_releases(self):
            client = SimpleNamespace(_bridge_server=object())
            response = lambda uid: {"current":{"taobao":{"loggedIn":True,"uid":uid}}}
            for second,expected in ((1,0),(2,1)):
                with self.subTest(uid=second), patch.object(modules,"enabled",return_value=["sycm"]), \
                     patch.object(cli,"load_taobao_cookies",return_value=SimpleNamespace(client=client)), \
                     patch.object(cli,"cmd_home_table",side_effect=lambda _: print("sample merchant data")), \
                     patch.object(accounts,"_ask",side_effect=[response(1),response(second)]), \
                     patch.object(transport,"release") as close, redirect_stdout(StringIO()) as text:
                    self.assertEqual(main(["sycm",STORE,"home-table",*ARGS]),expected)
                    close.assert_called_once_with(client)
                    self.assertEqual("sample merchant data" in text.getvalue(), second==1)
            self.assertFalse(historical_read("sycm","home-table",ARGS[:-3]))

        def test_queue_wait_happens_before_opening_listener(self):
            server = bridge.BridgeServer(SimpleNamespace())
            self.assertIsNone(getattr(server, "socket", None))
            with patch.object(bridge,"BridgeLock") as lock, patch.object(server,"_open_listener") as bind:
                lock.return_value.acquire.side_effect=bridge.BridgeError("busy")
                with self.assertRaises(bridge.BridgeError):
                    server.start()
                bind.assert_not_called()
                lock.return_value.release.assert_called_once()

    unittest.main()
