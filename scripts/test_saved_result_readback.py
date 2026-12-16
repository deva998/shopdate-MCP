"""Readback and store binding regressions. No browser or store calls."""
import asyncio
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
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
