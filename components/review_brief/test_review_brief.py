import asyncio
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import review_brief as brief


DAY = "2026-12-14"
STORE = "sycm:account:123"


class ReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.addCleanup(patch.stopall)
        patch.object(brief, "ARTIFACTS", Path(self.folder.name)).start()

    async def test_one_in_flight_and_no_retry_after_validation(self):
        names = []
        active = 0
        started, release = asyncio.Event(), asyncio.Event()

        async def source(platform, store, step, budget):
            nonlocal active
            active += 1
            self.assertEqual(active, 1)
            try:
                names.append(step.command)
                if step.command == "identity":
                    started.set()
                    await release.wait()
                    return {"store_key": store}, None
                if step.command == "home-table":
                    return {"data": {brief.next_day(DAY, -i): {"payAmt": {"value": 100 if i else 160}}
                                     for i in range(8)}}, None
                return None, "validation"
            finally:
                active -= 1

        review = brief.Review(source)
        task = asyncio.create_task(review.collect("symc", STORE, DAY))
        await started.wait()
        busy = json.loads(await review.collect("symc", STORE, DAY))
        self.assertEqual(busy["gaps"], [["identity", "busy"]])
        release.set()
        result = json.loads(await task)
        self.assertEqual(result["overview"]["gmv"], [160, 100, 60, 100, 60])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(names.count("shop-source-tree"), 2)
        self.assertEqual(names.count("scene-daily"), 1)
        self.assertNotIn("refund-origin-analysis", names)
        with Path(result["raw_artifacts"]["bundle"]).open(encoding="utf8") as file:
            self.assertEqual(json.load(file)["summary"]["gaps"], result["gaps"])

    async def test_timeout_keeps_overview_and_does_not_start_unconfirmed_work(self):
        names = []

        async def source(platform, store, step, budget):
            names.append(step.command)
            if step.command == "identity":
                return {"store_key": store}, None
            if step.command == "home-table":
                return {"data": {DAY: {"payAmt": 160}}}, None
            raise TimeoutError

        review = brief.Review(source)
        result = json.loads(await review.collect("symc", STORE, DAY))
        self.assertEqual(result["overview"]["gmv"], [160, None, None, None, None])
        self.assertEqual(names, ["identity", "home-table", "shop-source-tree"])
        self.assertIn(["channels." + DAY, "timeout_unconfirmed"], result["gaps"])
        self.assertIn(["ads", "not_started"], result["gaps"])
        blocked = json.loads(await review.collect("symc", STORE, DAY))
        self.assertEqual(blocked["gaps"], [["identity", "prior_unconfirmed"]])

    async def test_source_error_keeps_code_and_native_reason_in_gap(self):
        detail = "商品表请求的指标列表为空，请检查商智商品明细的指标设置"

        async def source(platform, store, step, budget):
            if step.command == "identity":
                return {"store_key": store}, None
            if step.command == "home-table":
                return {"data": {DAY: {"payAmt": 160}}}, None
            return None, brief.SourceFailure("source_error", detail)

        result = json.loads(await brief.Review(source).collect("symc", STORE, DAY))
        self.assertIn(["channels." + DAY, "source_error", detail], result["gaps"])

    def test_failure_reason_sanitizes_secrets_and_distinguishes_claimed_jobs(self):
        stderr = "Traceback (most recent call last):\nValueError: 指标列表为空 https://example.test?a=b token=secret"
        self.assertEqual(brief.source_detail(stderr), "指标列表为空 [链接] [凭据已隐藏]")
        self.assertEqual(
            brief.source_detail("[bridge 10:00:00] 插件取走任务 https://example.test", deadline=True),
            "浏览器插件已领取任务，截止时仍未返回页面结果",
        )

    async def test_identity_mismatch_cannot_collect(self):
        async def source(platform, store, step, budget):
            self.assertEqual(step.command, "identity")
            return {"store_key": "sycm:account:456"}, None

        result = json.loads(await brief.Review(source).collect("symc", STORE, DAY))
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("overview", result)

    def test_five_kilobyte_limit_for_large_summary(self):
        row = ["x" * 64, "汉" * 150, 999999999.99, 888888888.88, 111111111.11]
        summary = {
            "overview": {"gmv": [100, 80, 25, 50, 100]},
            "drivers": {"channels": {"rows": [deepcopy(row) for _ in range(5)]},
                        "categories": {"rows": [deepcopy(row) for _ in range(5)]},
                        "refund": {"items": [deepcopy(row) for _ in range(3)]}},
            "items": {"top": [deepcopy(row) for _ in range(10)]},
            "raw_artifacts": {"bundle": "review.json"},
            "gaps": [["categories", "missing"] for _ in range(250)],
        }
        encoded = brief.bounded(summary)
        self.assertLessEqual(len(encoded.encode("utf8")), 5000)
        self.assertTrue(brief.fits_message_limit(encoded))
        self.assertEqual(json.loads(encoded)["overview"]["gmv"][0], 100)
        self.assertEqual(json.loads(encoded)["raw_artifacts"]["bundle"], "review.json")

    def test_sycm_daily_item_timestamp_uses_beijing_date(self):
        row = {"sellerId": {"value": "999"}, "statDate": {"value": 1797177600000},
               "itemId": {"value": "456"}, "item": {"title": "毛呢围巾"}, "payAmt": {"value": 123.45}}
        report = {"code": 0, "data": {"data": [row]}}
        self.assertEqual(brief.rows_for("symc", "items", report, DAY, STORE),
                         {"456": ("毛呢围巾", 123.45)})
        with self.assertRaisesRegex(ValueError, "window mismatch"):
            brief.rows_for("symc", "items", report, "2026-12-13", STORE)

    def test_sycm_category_response_uses_official_first_level_rows(self):
        report = {"status": "ok", "request": {"params": {"dateRange": f"{DAY}|{DAY}"}},
                  "raw": {"data": {"levelOneCategoryBOList": [{"cateId": 12, "cateName": "女装", "payAmt": 99}]}}}
        self.assertEqual(brief.rows_for("symc", "categories", report, DAY, STORE), {"12": ("女装", 99)})

    async def test_fixed_two_pages_both_days_and_second_page_match(self):
        visited = []

        async def source(platform, store, step, budget):
            if step.command == "identity":
                return {"store_key": store}, None
            if step.command == "home-table":
                return {"data": {DAY: {"payAmt": 100}}}, None
            if step.command != "item-list":
                return None, "validation"
            _, day, _, page, _, limit, flag = step.args
            self.assertEqual((limit, flag), ("20", "--raw"))
            visited.append((day, page))
            start = 1 if page == "1" else 21
            rows = [{"sellerId": {"value": "999"}, "statDate": {"value": day},
                     "itemId": {"value": str(item)}, "item": {"title": "商品"},
                     "payAmt": {"value": item + (20 if day == DAY else 0)}}
                    for item in range(start, start + 20)]
            return {"code": 0, "data": {"data": rows}}, None

        data = json.loads(await brief.Review(source).collect("symc", STORE, DAY, ["21"]))
        self.assertEqual(visited, [(DAY, "1"), (DAY, "2"), ("2026-12-13", "1"), ("2026-12-13", "2")])
        self.assertEqual(data["items"]["pages"], {"page_size": 20, "current": [20, 20], "previous": [20, 20]})
        self.assertEqual(data["items"]["watch"], [["21", 41, 21, 20]])
        self.assertEqual(data["items"]["top"][0], ["40", "商品", 60, 40, 20])

    def test_jd_spu_uses_one_query_per_day_without_a_page_argument(self):
        dates = [brief.next_day(DAY, -offset) for offset in range(8)]
        items = [step for step in brief.plan("jd", dates, set(dates)) if step.group == "items"]
        self.assertEqual(
            [step.args for step in items],
            [("--date", day, "--dimension", "spu") for day in dates[:2]],
        )

    def test_ad_gaps_name_missing_dates_and_metrics(self):
        day, previous = "2026-12-16", "2026-12-15"
        point = {"thedate": day, "charge": 0, "roi": 0}
        response = {"startTime": previous, "endTime": day, "scenes": {
            "keyword": {"list": [point, {"thedate": previous, "charge": 7}]},
            "crowd": {"list": [], "totalData": None, "status": "no_rows"},
            "wholesite": {"list": None, "status": "error", "error": "场景服务暂不可用"},
        }}
        rows, gaps = brief.ads_rows(response, day, previous)
        self.assertEqual(rows, [["keyword", 0, 7, -7, 0, None, None]])
        self.assertEqual(gaps, [
            ["ads", "missing_scene_points", "关键词推广：12-15 缺ROI"],
            ["ads", "missing_scene_points", "人群推广：12-15、12-16 缺分日记录"],
            ["ads", "missing_scene_points", "全站推广：12-15、12-16，场景服务暂不可用"],
        ])


if __name__ == "__main__":
    unittest.main()
