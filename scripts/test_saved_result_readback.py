"""Readback and store binding regressions. No browser or store calls."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from io import StringIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import sys

ROOT = Path(__file__).resolve().parents[1]


if __name__ != "__main__":
    class ReadbackSubprocessTests(unittest.TestCase):
        def test_ali_readback_and_binding(self):
            import subprocess
            subprocess.run([sys.executable, "-B", __file__], check=True)
else:
    sys.path[:0] = [str(ROOT / "components/ali"), str(ROOT / "components/jd")]
    from mcp.server.mcpserver.exceptions import ToolError
    from shopdate_workflows.mcp import install
    from tb import mcp_server, verified_reads
    from tb.core import accounts, modules, transport
    from tb.platforms.sycm import cli

    STORE = "sycm:account:123"

    class ReadbackTests(unittest.IsolatedAsyncioTestCase):
        async def test_today_home_table_rechecks_identity_on_every_call(self):
            from shopdate_workflows.concurrent_reads import ConcurrentReads
            from tb.home_table_reuse import HomeTableReuse

            today = datetime.now(timezone(timedelta(hours=8))).date()
            yesterday = today - timedelta(days=1)
            dates = [day.isoformat() for day in (yesterday, today)]
            active_uid = "123"
            checks = []
            reads = []
            cache = HomeTableReuse()

            def account_check(server, action):
                self.assertFalse(server.closed)
                checks.append(active_uid)
                return {"current": {"taobao": {"loggedIn": True, "uid": active_uid}}}

            def acquire():
                bridge = SimpleNamespace(closed=False)
                bridge.stop = lambda: setattr(bridge, "closed", True)
                return SimpleNamespace(client=SimpleNamespace(_bridge_server=bridge))

            def collect(_):
                reads.append(1)
                fields = {key: {"value": len(reads)} for key in
                          ("payAmt", "netPaymentAmount", "uv", "payByrCnt", "payRate", "payPct")}
                print(json.dumps({"data": {day: fields for day in dates}}))

            async def execute(argv):
                self.assertEqual(argv[3:7], ["verified-read", "sycm", STORE, "home-table"])
                with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
                    code = verified_reads.main(argv[4:])
                return code, out.getvalue(), err.getvalue()

            parser = SimpleNamespace(parse_args=lambda _: SimpleNamespace(func=collect))
            with patch.object(mcp_server, "execute", execute), \
                 patch.object(cli, "load_taobao_cookies", side_effect=acquire), \
                 patch.object(cli, "build_parser", return_value=parser), \
                 patch.object(accounts, "_ask", side_effect=account_check), \
                 patch.object(modules, "enabled", return_value=["sycm"]):
                server = mcp_server.build(shared_reads=ConcurrentReads(), overview_cache=cache)
                request = {"platform": "sycm", "store": STORE, "command": "home-table",
                           "args": ["--date", dates[0], "--end-date", dates[1], "--raw"]}
                for number in (1, 2):
                    result = await server.call_tool("run", request)
                    data, _ = json.JSONDecoder().raw_decode(result.content[0].text.split("\n", 1)[1])
                    self.assertEqual(data["data"][dates[1]]["payAmt"]["value"], number)
                self.assertEqual(checks, ["123"] * 4)
                self.assertFalse(cache.rows)
                active_uid = "456"
                with self.assertRaisesRegex(ToolError, "登录身份与指定 store_key 不符"):
                    await server.call_tool("run", request)
                self.assertEqual(checks, ["123"] * 4 + ["456"])
                self.assertEqual(len(reads), 2)

        async def test_large_text_only_advertises_text_pagination(self):
            payload = "成交走势 12345\n" * 3000

            async def execute(_argv):
                return 0, payload, ""

            with TemporaryDirectory() as temp, patch.object(mcp_server, "state_root", return_value=Path(temp)), \
                 patch.object(mcp_server, "execute", execute), patch.object(mcp_server, "build", mcp_server.build):
                install("symc")
                server = mcp_server.build()
                result = await server.call_tool("run", {"platform": "sycm", "command": "home-table"})
                text = result.content[0].text
                self.assertTrue("按字符分页回读" in text)
                self.assertNotIn("review_view", text)
                token = re.search(r"result_id='([a-f0-9]+)'", text)[1]
                with self.assertRaisesRegex(ToolError, "文本结果仅支持字符偏移"):
                    await server.call_tool("read_result", {"result_id": token, "review_view": "sales"})
                first = await server.call_tool("read_result", {"result_id": token, "limit": 1})
                page = json.loads(first.content[0].text)
                saved_bytes = next(Path(temp).glob("mcp-output/*.txt")).read_bytes().decode("utf-8")
                self.assertEqual(saved_bytes.replace("\r\n", "\n"), payload.strip())
                self.assertEqual(page["data"], saved_bytes[:100])
                following = await server.call_tool("read_result", {"result_id": token, "limit": 1,
                                                                    "offset": page["next_offset"]})
                self.assertEqual(json.loads(following.content[0].text)["data"], saved_bytes[100:200])

        async def test_refund_head_and_remaining_views_do_not_overlap(self):
            rows = [{"itemId": str(i), "itemName": "款" * 1200, "itemCaseEndSucAmt": i} for i in range(20)]

            async def execute(_argv):
                return 0, json.dumps({"data": {"dataSource": rows, "count": 4996}}, ensure_ascii=False), ""

            with TemporaryDirectory() as temp, patch.object(mcp_server, "state_root", return_value=Path(temp)), \
                 patch.object(mcp_server, "execute", execute), patch.object(mcp_server, "build", mcp_server.build):
                install("symc")
                server = mcp_server.build()
                result = await server.call_tool("run", {"platform": "sycm", "command": "refund-item-list"})
                token = re.search(r"result_id='([a-f0-9]+)'", result.content[0].text)[1]

                async def read(name, **params):
                    result = await server.call_tool("read_result", {"result_id": token, "review_view": name, **params})
                    return json.loads(result.content[0].text)

                first = await read("top_reasons", limit=2)
                self.assertEqual(first["next_offset"], 2)
                last = await read("top_reasons", offset=first["next_offset"], limit=100)
                self.assertIsNone(last["next_offset"])
                self.assertEqual(last["total"], 4)
                self.assertEqual([r["itemId"] for r in first["data"] + last["data"]], ["0", "1", "2", "3"])
                self.assertEqual((await read("top_reasons", offset=4))["data"], [])
                with self.assertRaisesRegex(ToolError, "视图起点"):
                    await read("remaining_items", offset=0)
                rest = []
                page = await read("remaining_items")
                while True:
                    rest.extend(r["itemId"] for r in page["data"])
                    offset = page["next_offset"]
                    if offset is None:
                        break
                    page = await read("remaining_items", offset=offset)
                self.assertEqual(rest, [str(i) for i in range(4, 20)])
                self.assertEqual((await read("official_total"))["data"], 4996)

        async def test_normal_run_advertises_review_views_with_full_pagination(self):
            import re
            rows = [{"itemId": {"value": str(n)}, "payAmt": n, "payItmCnt": n,
                     "wide_extra": "z" * 1200} for n in range(23)]
            data = {"data": {"recordCount": 900, "data": rows}}
            calls = []

            async def execute(argv):
                calls.append(argv)
                return 0, json.dumps(data), ""

            with TemporaryDirectory() as temp, patch.object(mcp_server, "state_root", return_value=Path(temp)), \
                 patch.object(mcp_server, "execute", execute), patch.object(mcp_server, "build", mcp_server.build):
                install("symc")
                server = mcp_server.build()
                result = await server.call_tool("run", {"platform": "sycm", "command": "item-list"})
                text = result.content[0].text
                self.assertIn("可用视图：items、official_total", text)
                ref = re.search(r"result_id='([a-f0-9]+)'",text)[1]
                async def view(name, **kwargs):
                    result = await server.call_tool("read_result", {"result_id": ref, "review_view": name, **kwargs})
                    return json.loads(result.content[0].text)
                first = await view("items")
                self.assertEqual(first["next_offset"], 20)
                last = await view("items", offset=first["next_offset"])
                self.assertIsNone(last["next_offset"])
                self.assertEqual(first["data"]+last["data"],
                                 [{k:v for k,v in row.items() if k != "wide_extra"} for row in rows])
                self.assertEqual((await view("official_total"))["data"], 900)
                with self.assertRaises(ToolError):
                    await view("items", key_path=["data"])
                self.assertEqual(len(calls), 1)

        async def test_readback_pages_without_executing_again(self):
            import re
            calls = []
            data = {"data": {"one": {"payAmt": 4, "large": "a" * 25000},
                             "two": {"large": "b" * 500},
                             "three": {"payAmt": 0}}}

            async def execute(argv):
                calls.append(argv)
                return 0, json.dumps(data), ""

            with TemporaryDirectory() as temp, patch.object(mcp_server, "state_root", return_value=Path(temp)), \
                 patch.object(mcp_server, "execute", execute), patch.object(mcp_server, "build", mcp_server.build):
                install("symc")
                server = mcp_server.build()
                result = await server.call_tool("run", {"platform": "sycm", "command": "shop-source-tree"})
                ref = re.search(r"result_id='([a-f0-9]+)'", result.content[0].text)[1]
                unfiltered = await server.call_tool("read_result", {"result_id": ref, "key_path": ["data"]})
                self.assertEqual(json.loads(unfiltered.content[0].text)["oversized_items"],
                                 [{"key_path": ["data", "one"], "keys": ["payAmt", "large"]}])
                args = {"result_id": ref, "key_path": ["data"], "fields": ["payAmt"], "limit": 2}
                first = await server.call_tool("read_result", args)
                value = json.loads(first.content[0].text)
                self.assertEqual(value, {"offset": 0, "total": 3, "next_offset": 2,
                                         "data": {"one": {"payAmt": 4}, "two": {}}})
                second = await server.call_tool("read_result", {**args, "offset": 2})
                self.assertEqual(json.loads(second.content[0].text)["data"], {"three": {"payAmt": 0}})
                for target in (server, mcp_server.build()):
                    with self.assertRaises(ToolError):
                        await target.call_tool("read_result", {**args, "result_id": "../secrets.json"})
                with self.assertRaises(ToolError):
                    await mcp_server.build().call_tool("read_result", args)
                next(Path(temp).glob("mcp-output/*.json")).write_text("changed", encoding="utf8")
                with self.assertRaises(ToolError):
                    await server.call_tool("read_result", args)
                self.assertEqual(len(calls), 1)

        async def test_bound_commands_never_share_results(self):
            calls = []

            async def execute(argv):
                calls.append(argv)
                await asyncio.sleep(.01)
                return 0, "ok", ""

            from shopdate_workflows.concurrent_reads import ConcurrentReads
            with patch.object(mcp_server, "execute", execute):
                server = mcp_server.build(shared_reads=ConcurrentReads())
                for platform, command, args in [
                    ("sycm", "shop-source-tree", ["--date", "2026-12-14"]),
                    ("sycm", "traffic-overview", ["--date", "2026-12-14"]),
                    ("sycm", "traffic-trend", ["--date", "2026-12-14"]),
                    ("sycm", "business-query", ["--date", "2026-12-14", "--report", "refund-close-overview"]),
                    ("sycm", "module-query", ["--date", "2026-12-14", "--report", "member-mainData-1"]),
                    ("sycm", "item-sku-list", ["--date", "2026-12-14", "--item-id", "123"]),
                    ("alimama", "scene-daily", ["--date", "2026-12-14", "--window", "15"]),
                ]:
                    request = {"platform": platform, "command": command, "args": args, "store": STORE}
                    await asyncio.gather(*(server.call_tool("run", request) for _ in range(2)))
                    self.assertEqual(calls[-1][-len(args)-4:], ["verified-read", platform, STORE, command, *args])
                await server.call_tool("run", {"platform": "sycm", "command": "market-catalog", "store": STORE})
                self.assertEqual(calls[-1][-2:], ["sycm", "market-catalog"])
                self.assertEqual(len(calls), 15)
                with self.assertRaises(ToolError):
                    await server.call_tool("run", {**request, "args": [*args, "--out=sample.json"]})

        def test_identity_checked_before_and_after_handler_releases_bridge(self):
            bridge_state = SimpleNamespace(closed=False)
            bridge_state.stop = lambda: setattr(bridge_state, "closed", True)
            client = SimpleNamespace(_bridge_server=bridge_state)

            def collect(_):
                print("should not leave the buffered result")
                transport.release(client)

            before = {"current": {"taobao": {"loggedIn": True, "uid": "123"}}}
            after = {"current": {"taobao": {"loggedIn": True, "uid": "other"}}}

            def check(server, action):
                self.assertFalse(server.closed)
                return identities.pop(0)

            parser = SimpleNamespace(parse_args=lambda _: SimpleNamespace(func=collect))
            for matched in (False, True):
                client._bridge_server = bridge_state
                bridge_state.closed = False
                identities = [before, before if matched else after]
                with patch.object(accounts, "_ask", side_effect=check), \
                     patch.object(cli, "build_parser", return_value=parser), \
                     patch.object(cli, "load_taobao_cookies", return_value=SimpleNamespace(client=client)), \
                     patch.object(modules, "enabled", return_value=["sycm"]), redirect_stdout(StringIO()) as out, \
                     redirect_stderr(StringIO()):
                    code = verified_reads.main(["sycm", STORE, "shop-source-tree", "--date", "2026-12-14"])
                self.assertTrue(bridge_state.closed)
                self.assertEqual(code, 0 if matched else 1)
                self.assertEqual(bool(out.getvalue()), matched)
                self.assertEqual(identities, [])

    unittest.main()
