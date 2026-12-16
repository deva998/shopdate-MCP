"""Short-lived historical data shared by related questions in one MCP process."""
import asyncio
from datetime import date, datetime, timedelta, timezone
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
from weakref import WeakValueDictionary


def raw_home_window(platform, command, args, store):
    """Only the full raw table with explicit bounds has composable daily rows."""
    if not store or (platform, command) != ("sycm", "home-table") or len(args) != 5:
        return None
    tokens = iter(args)
    options = {}
    for token in tokens:
        if token == "--raw" and token not in options:
            options[token] = True
        elif token in ("--date", "--end-date") and token not in options:
            options[token] = next(tokens, None)
        else:
            return None
    if set(options) != {"--raw", "--date", "--end-date"}:
        return None
    try:
        start = date.fromisoformat(options["--date"])
        end = date.fromisoformat(options["--end-date"])
    except (TypeError, ValueError):
        return None
    count = (end - start).days + 1
    # Reuse only windows guaranteed accepted by the original source parser.
    if not 1 <= count <= 31:
        return None
    return [(start + timedelta(days=index)).isoformat() for index in range(count)]


def reusable(row):
    if not isinstance(row, dict):
        return False
    for field in ("payAmt", "netPaymentAmount", "uv", "payByrCnt", "payRate", "payPct"):
        metric = row.get(field)
        value = metric.get("value") if isinstance(metric, dict) else None
        if type(value) not in (int, float) or not math.isfinite(value):
            return False
    return True


def report_baseline(raw, target):
    """Run the published calculator on exactly the original report rows."""
    script = Path(__file__).resolve().parents[3] / "skills/shopdate-analysis/scripts/calc_metrics.py"
    with TemporaryDirectory(prefix="shopdate-baseline-") as folder:
        source = Path(folder) / "raw.json"
        source.write_text(raw,encoding="utf-8")
        calculation = subprocess.run(
            [sys.executable,"-B","-X","utf8",str(script),"sycm-home","--file",str(source),"--date",target],
            capture_output=True,check=True,timeout=5,encoding="utf-8")
    computed = json.loads(calculation.stdout)
    baseline = computed.get("vs_7d_median")
    if not baseline:
        return "前七个自然日数据未齐，保留基线缺口。"
    result = {"目标日":target, "历史窗口": [str(date.fromisoformat(target)-timedelta(days=7)),
                                         str(date.fromisoformat(target)-timedelta(days=1))],
              "前七日中位数": baseline}
    for key,label in (("vs_prev_day_lmdi","较前日"),("vs_same_weekday_lmdi","较上周同星期")):
        if key in computed:
            item = computed[key]
            result[label] = {"金额变化": item.get("delta_gmv"),
                            "分项贡献金额": {name: row["amount"] for name,row in item.get("contributions",{}).items()}}
    return "日检核算按原规则从原始值计算，请用于报告。金额单位为元。"+json.dumps(
        result,ensure_ascii=False,separators=(",",":"))


class HomeTableReuse:
    def __init__(self, ttl=120, max_rows=256):
        self.ttl = ttl
        self.max_rows = max_rows
        self.rows = {}
        # Locking by shop prevents two overlapping windows fetching the same day.
        self.locks = WeakValueDictionary()
        self.generation = 0

    def clear(self):
        self.generation += 1
        self.rows.clear()

    def _trim(self):
        if len(self.rows) > self.max_rows:
            ordered = sorted(self.rows, key=lambda key: self.rows[key][0])
            for key in ordered[:-self.max_rows]:
                del self.rows[key]

    def remember_workflow(self, store, payload, generation):
        if (generation != self.generation or payload.get("platform") != "symc"
                or payload.get("store_key") != store or payload.get("identity_verified") is not True):
            return
        verified = {row["date"] for row in payload.get("rows", []) if
                    row.get("store_key") == store and row.get("platform") == "symc"}
        now = datetime.now(timezone.utc)
        tick = time.monotonic()
        for source in payload.get("sources", []):
            day = source.get("date")
            raw = source.get("raw")
            if day not in verified or source.get("command") != "home-table":
                continue
            if not isinstance(raw,dict) or set(raw) != {day} or not reusable(raw[day]):
                continue
            try:
                age = (now - datetime.fromisoformat(source["request_timestamp"])).total_seconds()
            except (ValueError, KeyError, TypeError):
                continue
            stamp = tick - age
            if 0 <= age <= self.ttl and self.rows.get((store,day),(0,None))[0] <= stamp:
                self.rows[(store,day)] = stamp,raw[day]
        self._trim()

    async def query(self, store, days, fetch, refresh=False):
        lock = self.locks.setdefault(store, asyncio.Lock())
        async with lock:
            generation = self.generation
            now = time.monotonic()
            self.rows = {key: entry for key, entry in self.rows.items()
                         if now - entry[0] <= self.ttl}
            reused = {} if refresh else {day: self.rows[(store, day)][1]
                      for day in days if (store, day) in self.rows}
            missing = [day for day in days if day not in reused]
            groups = []
            for day in missing:
                if groups and (date.fromisoformat(day) - date.fromisoformat(groups[-1][-1])).days == 1:
                    groups[-1].append(day)
                else:
                    groups.append([day])
            fresh = {}
            fresh_at = {}
            diagnostics = []
            for group in groups:
                code, raw, stderr = await fetch(group[0], group[-1])
                if code:
                    return code, raw, stderr
                rows = json.loads(raw)["data"]
                if not isinstance(rows, dict) or list(sorted(rows)) != group:
                    raise ValueError("店铺概况的实际日期不完整，停止合并。")
                fresh.update(rows)
                fresh_at.update(dict.fromkeys(rows,time.monotonic()))
                diagnostics.append(stderr)
            if generation != self.generation:
                raise ValueError("取数期间账号操作已使快照失效，请重新查询。")
            for day, row in fresh.items():
                if reusable(row):
                    self.rows[(store, day)] = fresh_at[day], row
                else:
                    self.rows.pop((store, day), None)
            self._trim()
            output = {day: (fresh[day] if day in fresh else reused[day]) for day in days}
            if reused:
                diagnostics.append("使用同店已核验历史概况 " + "、".join(reused) +
                                   "，复用时来源距今不超过 " + str(self.ttl) + " 秒。")
            return 0, json.dumps({"data": output}, ensure_ascii=False), "\n".join(filter(None, diagnostics))
