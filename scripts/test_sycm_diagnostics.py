"""Run Alibaba report regressions in its own interpreter, as the launcher does."""
import subprocess
import sys
import unittest
from pathlib import Path


if __name__ != "__main__":
    class AlibabaReportTests(unittest.TestCase):
        def test_report_regressions_in_alibaba_process(self):
            result = subprocess.run(
                [sys.executable, "-B", "-X", "utf8", str(Path(__file__).resolve())],
                capture_output=True, encoding="utf-8",
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
else:
    import json
    import tempfile
    from datetime import date

    from openpyxl import load_workbook

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "components/ali"))
    from tb.platforms.sycm.report import build, collect, render

    def input_data():
        return {
            "meta": {"item_id": "900000000002", "title": "Private name", "days": 2,
                     "end": "2026-12-14", "generated": "2026-12-15 09:00",
                     "periods": {"对比周期": ["2026-12-11", "2026-12-12"], "分析周期": ["2026-12-13", "2026-12-14"]}},
            "daily": [{"d": "2026-12-11", "amt": 13, "uv": 10, "byr": 2},
                      {"d": "2026-12-12", "amt": 17, "uv": 11, "byr": 2},
                      {"d": "2026-12-14", "amt": None, "uv": 8}],
            "halves": {"对比周期": {"source": "按日相加（访客、买家没有去重）", "amt": 30},
                       "分析周期": {"source": "按日相加（访客、买家没有去重）", "amt": 0, "uv": 8}},
            "flow": {}, "bench": [], "errors": [],
        }

    def analysis_data():
        return {"verdict": "继续检查", "wounds": [{"title": "覆盖", "points": ["补足日期"]}],
                "causes": [{"title": "待查", "evidence": ["数据缺口"], "actions": ["核对日期"]}],
                "plan": {"days": 7, "phases": [{"from": 1, "to": 7, "targets": {"uv": 1.2, "cv": .14, "aov": 1.1}}],
                         "actions": [{"phase": 1, "what": "核对缺失日期"}]}}

    class ReportRegressionTests(unittest.TestCase):
        def test_missing_day_and_metric_do_not_become_zero(self):
            rows = [{"d": "2026-12-12", "amt": 100, "uv": 10},
                    {"d": "2026-12-14", "amt": None, "uv": 8}]
            summary = collect.sum_days(rows, "2026-12-12", "2026-12-14")
            self.assertIsNone(summary["amt"])
            self.assertIsNone(summary["rfdRate"])
            self.assertEqual(summary["observed_amount"], 100)
            self.assertEqual(summary["coverage"]["missing_dates"], ["2026-12-13"])
            days = collect.fetch_series(lambda *_: rows, None, date(2026, 12, 14), date(2026, 12, 12))
            self.assertEqual(days, rows)

        def test_official_zero_and_complete_range_are_retained(self):
            day = "2026-12-14"
            summary = collect.sum_days([{"d": day, "amt": 100, "rfd": 0, "byr": 0, "uv": 12}], day, day)
            self.assertEqual(summary["amt"], 100)
            self.assertEqual(summary["cv"], 0)
            self.assertEqual(summary["rfdRate"], 0)

        def test_legacy_fallback_and_public_exports(self):
            data, analysis = input_data(), analysis_data()
            view = build.view(data, analysis)
            self.assertIsNone(view["halves"]["分析周期"]["amt"])
            self.assertIsNone(view["plan"]["final_gmv"])
            self.assertIsNone(view["total"]["rfdRate"])
            self.assertTrue(any("2026-12-13" in gap["message"] for gap in view["errors"]))
            with tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                d_path = root / "example.data.json"
                a_path = root / "example.analysis.json"
                d_path.write_text(json.dumps(data), encoding="utf-8")
                a_path.write_text(json.dumps(analysis), encoding="utf-8")
                out = render.write_html(str(a_path), mask=True)
                self.assertEqual(out.parents[1].name, "share")
                self.assertEqual({p.name for p in out.parent.iterdir()}, {"report.html", "report.xlsx"})
                self.assertEqual(len(list((root / "private").glob("*.mapping.txt"))), 1)
                html = out.read_text(encoding="utf-8")
                self.assertNotIn(data["meta"]["item_id"], html)
                self.assertNotIn(data["meta"]["title"], html)
                self.assertNotIn("observed_amount", html)
                book = load_workbook(out.with_suffix(".xlsx"))
                try:
                    self.assertIsNone(book["执行跟踪"]["D2"].value)
                    self.assertIn('D2=""', book["执行跟踪"]["J2"].value)
                finally:
                    book.close()

    unittest.main()
