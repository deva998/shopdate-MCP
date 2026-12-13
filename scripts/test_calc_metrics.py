import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "skills/shopdate-analysis/scripts/calc_metrics.py"


def run(*args):
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-B", str(SCRIPT), *args],
        check=True, capture_output=True, encoding="utf-8",
    )
    return json.loads(result.stdout)


def report(command, payload, *args):
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "report.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return run(command, "--file", str(path), *args)


class MetricsTests(unittest.TestCase):
    def test_home_uses_exact_calendar_dates_and_preserves_missing_fields(self):
        report_days = {f"2026-12-{day:02}": {"payAmt": 100, "uv": 100, "payByrCnt": 10}
                       for day in (3, 4, 6, 7, 8, 9, 10, 12)}
        result = report("sycm-home", {"data": report_days})
        self.assertEqual(result["target_date"], "2026-12-12")
        self.assertIsNone(result["target_metrics"]["rfdSucAmt"])
        self.assertNotIn("vs_prev_day_lmdi", result)
        self.assertNotIn("vs_same_weekday_lmdi", result)
        self.assertNotIn("vs_7d_median", result)

    def test_channel_percent_and_missing_baseline(self):
        result = report("channel-diff", {
            "partial": True, "rows": [{"name": "A", "payAmt": 100, "payRate": "0.5%"}],
        })
        row = result["channels_sorted_by_gmv_diff"][0]
        self.assertEqual(row["cr_cur_pct"], 0.5)
        self.assertIsNone(row["gmv_diff"])
        self.assertIsNone(result["net_gmv_diff"])

    def test_flat_gmv_keeps_offsetting_factors(self):
        result = run("lmdi", "--gmv1", "100", "--uv1", "200", "--buyers1", "10",
                     "--gmv0", "100", "--uv0", "100", "--buyers0", "10")
        factors = list(result["contributions"].values())
        self.assertEqual([f["amount"] for f in factors], [69.31, -69.31, 0.0])
        self.assertTrue(all(f["share_pct"] is None for f in factors))

    def test_explicit_zero_baseline_differs_from_missing(self):
        result = report("category-diff", {"complete": True, "rows": [
            {"name": "A", "payAmt": 100, "payAmtPrev": 0},
            {"name": "B", "payAmt": 200},
        ]})
        self.assertEqual(result["categories"][0]["diff"], 100)
        self.assertIsNone(result["categories"][1]["diff"])
        self.assertIsNone(result["net_diff"])


    def test_home_never_substitutes_a_more_recent_day_or_duplicate_baseline(self):
        rows = [{"date": day, "payAmt": 100, "uv": 100, "payByrCnt": 10}
                for day in ("2026-12-05", "2026-12-05", "2026-12-11", "2026-12-12", "2026-12-13")]
        result = report("sycm-home", {"rows": rows}, "--date", "2026-12-12")
        self.assertEqual(result["target_date"], "2026-12-12")
        self.assertIn("vs_prev_day_lmdi", result)
        self.assertNotIn("vs_same_weekday_lmdi", result)
        self.assertIn("2026-12-05", result["missing_baseline_dates"])

    def test_complete_additive_nonduplicate_items_can_be_totaled(self):
        result = report("category-diff", {"complete": True, "additive": True, "rows": [
            {"itemId": "1", "payAmt": 90, "payAmtPrev": 120},
            {"itemId": "2", "payAmt": 50, "payAmtPrev": 40},
        ]})
        self.assertEqual(result["net_diff"], -20)
        self.assertEqual([row["id"] for row in result["categories"]], ["1", "2"])

    def test_zero_and_invalid_inputs_block_partial_attribution(self):
        result = run("lmdi", "--gmv1", "100", "--uv1", "0", "--buyers1", "10",
                     "--gmv0", "80", "--uv0", "100", "--buyers0", "10")
        self.assertEqual(result["status"], "unavailable")
        self.assertNotIn("contributions", result)


if __name__ == "__main__":
    unittest.main()
