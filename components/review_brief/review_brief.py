"""Synchronous summaries over the fixed v1.3.5 read commands."""

import asyncio
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import re
from statistics import median
import sys
import time
from uuid import uuid4


ROOT = Path(__file__).resolve().parent
RELEASE_ROOT = ROOT.parents[1]
ARTIFACTS = RELEASE_ROOT / ".local" / "reviews"
LIMIT = 5000
CHINA = timezone(timedelta(hours=8))
TM_ITEM_PAGES = (1, 2)
TM_ITEM_PAGE_SIZE = 20
JD_FIELDS = dict(zip(
    ("gmv", "uv", "buyers", "orders", "cvr", "aov", "refund"),
    (
        "jdr_sch_trade_deal_ord_ord_amt_sz_trade_deal_snapshot",
        "jdr_sch_traffic_enter_shop__browse_page_cnt_shop_last_src",
        "jdr_sch_user_deal_ord_user_cnt_sz_user_deal_snapshot",
        "jdr_sch_trade_deal_ord_ord_qtty_sz_trade_deal_snapshot",
        "fo_jdr_sch_shop_deal_rate",
        "fo_jdr_sch_trade_deal_ord_amt_user_sz_trade_deal_snapshot",
        "fo_jdr_sch_trade_cancel_refund_ord_amt",
    ),
))
TM_FIELDS = dict(zip(JD_FIELDS, ("payAmt", "uv", "payByrCnt", "subPayOrdSubCnt",
                                 "payRate", "payPct", "rfdSucAmt")))


def encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def number(value):
    if isinstance(value, dict):
        value = value.get("value")
    if type(value) in (int, float) and math.isfinite(value):
        return value
    return None


def delta(current, previous):
    return None if current is None or previous is None else round(current - previous, 2)


def percent(current, previous):
    return None if current is None or not previous else round((current / previous - 1) * 100, 4)


def metrics(daily, day, previous, baseline, fields):
    overview, counts = {}, {}
    for name, field in fields.items():
        current = daily.get(day, {}).get(field)
        prior = daily.get(previous, {}).get(field)
        values = [daily.get(day, {}).get(field) for day in baseline]
        usable = [value for value in values if value is not None]
        middle = median(usable) if len(usable) == 7 else None
        comparisons = (percent(current, prior), percent(current, middle))
        if name == "cvr":
            current, prior, middle = [round(value * 100, 4) if value is not None else None
                                      for value in (current, prior, middle)]
        else:
            current, prior, middle = [round(value, 2) if value is not None else None
                                      for value in (current, prior, middle)]
        overview[name] = [current, prior, comparisons[0], middle, comparisons[1]]
        counts[name] = len(usable)
    return overview, counts


def label(value):
    return str(value or "").encode("utf8")[:24].decode("utf8", errors="ignore")


def key(value):
    result = str(value) if type(value) in (int, str) else ""
    if not result or len(result) > 64 or any(ord(char) < 32 for char in result):
        raise ValueError("missing or invalid dimension id")
    return result


def normalized(rows, build):
    if not isinstance(rows, list):
        raise ValueError("unverified row collection")
    result = {}
    for row in rows:
        identifier, name, amount = build(row)
        identifier = key(identifier)
        if identifier in result:
            raise ValueError("duplicate dimension id")
        result[identifier] = (label(name), number(amount))
    return result


def rows_for(platform, group, report, dated, store):
    if platform == "jd":
        if report.get("date") != dated or (report.get("store_key") or
                                           report.get("store", {}).get("store_key")) != store:
            raise ValueError("JD row scope mismatch")
        if group == "channels":
            if report.get("channel") != "app":
                raise ValueError("JD channel scope mismatch")
            return normalized(report["rows"], lambda row: (
                row["source_id"], row.get("name"), row["metrics"]["引入成交金额"]))
        if group == "categories":
            return normalized(report["results"][0]["result"]["rows"], lambda row: (
                row["INDSECCATID"], row.get("SecondName") or row.get("CategoryName"), row["OrdAmt"]))
        return normalized(report["items"], lambda row: (
            row["spu_id"], row.get("name"), row["metrics"]["成交金额"]))
    if group == "channels":
        if report["request"]["params"]["dateRange"] != f"{dated}|{dated}":
            raise ValueError("SYCM channel window mismatch")
        rows = report["summary"]["rows"]
        level = min((row["pageLevel"] for row in rows), default=None)
        return normalized([row for row in rows if row["pageLevel"] == level],
                          lambda row: (row["pageId"], row.get("pageName"), row.get("payAmt")))
    if group == "categories":
        if report["request"]["params"]["dateRange"] != f"{dated}|{dated}":
            raise ValueError("SYCM category window mismatch")
        if report.get("status") != "ok":
            raise ValueError("SYCM category response failed")
        rows = report["raw"]["data"]["levelOneCategoryBOList"]
        return normalized(rows, lambda row: (row["cateId"], row.get("cateName"), row.get("payAmt")))
    if report.get("code") not in (0, "0", 200, "200"):
        raise ValueError("SYCM item response failed")
    rows = report["data"]["data"]
    sellers = {key(unbox(row["sellerId"])) for row in rows}
    if len(sellers) > 1:
        raise ValueError("SYCM item response mixes sellers")
    for row in rows:
        official_day = unbox(row["statDate"])
        if isinstance(official_day, int) and official_day >= 10**12:
            official_day = datetime.fromtimestamp(official_day / 1000, CHINA).date().isoformat()
        if str(official_day).replace("-", "") != dated.replace("-", ""):
            raise ValueError("SYCM item window mismatch")
    return normalized(rows, lambda row: (unbox(row["itemId"]), row["item"].get("title"), row.get("payAmt")))


def unbox(value):
    return value.get("value") if isinstance(value, dict) else value


def paired(current, previous, *, growth=False, count=5):
    rows = [
        [identifier, name, round(value, 2), previous.get(identifier, (None, None))[1],
         delta(value, previous.get(identifier, (None, None))[1])]
        for identifier, (name, value) in current.items() if value is not None
    ]
    if growth:
        rows = [row for row in rows if row[4] is not None]
    return sorted(rows, key=lambda row: (-(abs(row[4]) if growth else row[2]), row[0]))[:count]


def ads_rows(payload, day, previous):
    if (payload.get("startTime"), payload.get("endTime")) != (previous, day):
        raise ValueError("ad window mismatch")
    result, gaps = [], []
    for scene, label in (("keyword", "关键词推广"), ("crowd", "人群推广"), ("wholesite", "全站推广")):
        source = payload["scenes"].get(scene, {})
        rows = source.get("list")
        if source.get("status") == "error" or not isinstance(rows, list):
            error = clean_failure_detail(str(source.get("error") or "未返回分日列表"))
            gaps.append(["ads", "missing_scene_points", f"{label}：{previous[5:]}、{day[5:]}，{error}"])
            continue
        mapped = {}
        for row in rows:
            value = str(row.get("thedate")).replace("-", "")
            if value in mapped:
                raise ValueError("duplicate ad window")
            mapped[value] = row
        current, prior = [mapped.get(value.replace("-", ""), {}) for value in (day, previous)]
        missing_days = [value[5:] for value in (previous, day) if value.replace("-", "") not in mapped]
        if missing_days:
            gaps.append(["ads", "missing_scene_points", f"{label}：{'、'.join(missing_days)} 缺分日记录"])
        for value in (previous, day):
            observed = mapped.get(value.replace("-", ""))
            if observed is None:
                continue
            missing_fields = [title for field, title in (("charge", "花费"), ("roi", "ROI"))
                              if number(observed.get(field)) is None]
            if missing_fields:
                gaps.append(["ads", "missing_scene_points", f"{label}：{value[5:]} 缺{'、'.join(missing_fields)}"])
        cost, prior_cost, roi, prior_roi = [number(row.get(field)) for field in ("charge", "roi")
                                           for row in (current, prior)]
        if any(value is not None for value in (cost, prior_cost, roi, prior_roi)):
            result.append([scene, cost, prior_cost, delta(cost, prior_cost), roi, prior_roi, delta(roi, prior_roi)])
    return result, gaps


@dataclass(frozen=True)
class Step:
    group: str
    command: str
    args: tuple
    seconds: int
    date: str = ""


def plan(platform, dates, observed=None):
    day, prior = dates[:2]
    if platform == "jd":
        if observed is None:
            return [Step("overview", "shop-overview", ("--date", value), 6, value) for value in dates[::2]]
        missing = [value for value in dates if value not in observed]
        bundles = [
            ("channels", "traffic-sources", ("--source-level", "1"), 8),
            ("categories", "category-analysis", ("--category-type", "shop", "--period", "day"), 8),
            ("items", "product-items", ("--dimension", "spu"), 9),
        ]
        return [
            Step(group, command, ("--date", value, *options), limit, value)
            for group, command, options, limit in bundles for value in (day, prior)
        ] + [Step("overview", "shop-overview", ("--date", value), 6, value) for value in missing]
    if observed is None:
        return [Step("overview", "home-table", ("--date", dates[-1], "--end-date", day, "--raw"), 30)]
    bundles = [
        ("channels", "shop-source-tree", (), 7),
        ("categories", "business-query", ("--report", "sales-category-structure", "--period", "day"), 7),
    ]
    return [
        Step(group, command, ("--date", value, *options), limit, value)
        for group, command, options, limit in bundles for value in (day, prior)
    ] + [
        Step("items", "item-list", ("--date", value, "--page", str(page), "--limit",
                                    str(TM_ITEM_PAGE_SIZE), "--raw"), 7, value)
        for value in (day, prior) for page in TM_ITEM_PAGES
    ] + [
        Step("refund_items", "refund-item-list", ("--date", day, "--limit", "10", "--raw"), 7, day),
        Step("ads", "scene-daily", ("--date", prior, "--end-date", day, "--window", "15", "--raw"), 18),
    ]


def load_json(path):
    return json.loads(path.read_text("utf8"))


@dataclass(frozen=True)
class SourceFailure:
    code: str
    detail: str


class SourceDeadline(TimeoutError):
    def __init__(self, detail):
        self.detail = detail
        super().__init__(detail)


def clean_failure_detail(text):
    text = re.sub(r"https?://[^\s，。；]+", "[链接]", text)
    text = re.sub(
        r"""(?i)\b(?:authorization|cookie|token|password|secret|api[_-]?key)\s*["']?\s*[:=].*$""",
        "[凭据已隐藏]", text,
    )
    return " ".join(text.split())[:220]


def source_detail(stderr, *, deadline=False):
    lines = [line.strip() for line in stderr.splitlines() if line.strip()]
    if deadline:
        # A stopped worker may only have reached the bridge, with no native error yet.
        for line in reversed(lines):
            if "收到插件结果" in line and " error=" in line:
                reason = line.split(" error=", 1)[1].split(" 内容长度=", 1)[0]
                if reason and reason != "None":
                    return clean_failure_detail(reason)
        if any("插件取走任务" in line for line in lines):
            return "浏览器插件已领取任务，截止时仍未返回页面结果"
        if any("接收面板版本" in line for line in lines):
            return "浏览器插件已连接，截止时尚未领取任务"
        if any("正在用浏览器插件" in line for line in lines):
            return "底层日志显示正在等待数据桥锁"
        if any("派发任务" in line for line in lines):
            return "底层已派发任务，截止时尚未确认浏览器插件连接"
    for line in reversed(lines):
        if line.startswith(("[bridge ", "Traceback", "File ", "目标报表", "… ")):
            continue
        if re.fullmatch(r"[\^~\s]+", line):
            continue
        return clean_failure_detail(re.sub(r"^(?:[\w.]+(?:Error|Exception):\s*|[✗❌]\s*)", "", line))
    return ""


async def command(platform, store, step, budget):
    env = {**os.environ, "TB_STATE_ROOT": str(Path(os.environ.get("SHOPDATE_STATE_ROOT", RELEASE_ROOT / ".local" / "state")) / platform),
           "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    if platform == "jd" and step.command == "product-items":
        env["JD_DEBUG"] = "1"
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-B", str(ROOT / "source_worker.py"), platform, store, step.command, *step.args,
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=env,
    )
    communication = asyncio.create_task(child.communicate())
    try:
        output, error = await asyncio.wait_for(asyncio.shield(communication), budget)
    except (TimeoutError, asyncio.CancelledError) as exc:
        if child.returncode is None:
            try:
                child.kill()
            except ProcessLookupError:
                pass
        _, error = await asyncio.wait_for(asyncio.shield(communication), 2)
        if isinstance(exc, TimeoutError):
            detail = source_detail(error.decode("utf8", errors="replace"), deadline=True)
            raise SourceDeadline(detail or "子项到达时限，底层尚未返回错误详情") from exc
        raise
    if child.returncode:
        detail = error.decode("utf8", errors="replace")
        code = "validation" if re.search(r"605|验证码|滑块|captcha", detail, re.I) else "source_error"
        if re.search(r"身份.*不符|identity.*mismatch", detail, re.I):
            code = "identity_mismatch"
        if "indicators_unverified" in detail:
            code = "indicators_unverified"
        return None, SourceFailure(code, source_detail(detail))
    try:
        payload = json.loads(output)
    except ValueError:
        return None, "format_error"
    return payload, None


def jd_evidence(payload):
    """Only hydrate source paths emitted by the isolated release."""
    proof = {}
    for name in ("report_path", "evidence_path"):
        if name in payload:
            path = Path(payload[name]).resolve()
            if not path.is_relative_to((RELEASE_ROOT / "components" / "jd").resolve()):
                raise ValueError("unexpected result path")
            proof[name] = load_json(path)
            raw = path.with_name("response.json")
            if name == "report_path" and raw.is_file():
                proof["response"] = load_json(raw)
    return proof


def add_overview(platform, payload, requested, dates, daily):
    fields = JD_FIELDS if platform == "jd" else TM_FIELDS
    if platform == "jd":
        if payload.get("date") != requested or payload.get("compare_date") != next_day(requested, -1):
            raise ValueError("JD overview window mismatch")
        by_field = {row["field"]: row for row in payload["metrics"]}
        for day, field in ((requested, "value"), (payload["compare_date"], "previous")):
            if day not in dates:
                continue
            target = daily.setdefault(day, {})
            for metric in fields.values():
                value = number(by_field.get(metric, {}).get(field))
                if value is not None and (field == "value" or metric not in target):
                    target[metric] = value
    else:
        table = payload["data"]
        if not isinstance(table, dict) or set(table) - set(dates):
            raise ValueError("SYCM overview window mismatch")
        for day, row in table.items():
            daily[day] = {field: number(row.get(field)) for field in fields.values()}


def next_day(value, offset):
    return (date.fromisoformat(value) + timedelta(days=offset)).isoformat()


def fits_message_limit(text):
    # MCP carries the compact JSON as a text block. Reserve space for its envelope.
    return len(encode(text).encode("utf8")) <= LIMIT - 128


def bounded(result):
    encoded = encode(result)
    if fits_message_limit(encoded):
        return encoded
    result["gaps"].append(["summary", "labels_shortened"])
    for section in (*[result["drivers"][name]["rows"] for name in ("channels", "categories")],
                    result["drivers"]["refund"]["items"], result["items"]["top"]):
        for row in section:
            row[1] = ""
    encoded = encode(result)
    if fits_message_limit(encoded):
        return encoded
    result["gaps"] = [["summary", "see_raw_gap_list"]]
    if not fits_message_limit(encode(result)):
        for group in ("channels", "categories"):
            result["drivers"][group]["rows"] = []
        result["drivers"]["refund"]["items"] = []
        result["items"]["top"] = []
        result["gaps"].append(["detail", "see_raw_summary"])
    encoded = encode(result)
    if fits_message_limit(encoded):
        return encoded
    return encode({"schema": 1, "status": "partial", "store_key": result["store_key"], "date": result["date"],
                   "gaps": [["summary", "see_raw_summary"]], "raw_artifacts": result["raw_artifacts"]})


class Review:
    def __init__(self, run=command):
        self.run = run
        self.active = set()
        self.unconfirmed = set()

    async def collect(self, platform, store, day, watch_items=None):
        pattern = r"jd:mall:[0-9]{1,22}" if platform == "jd" else r"sycm:account:[0-9]{1,22}"
        if not re.fullmatch(pattern, store):
            raise ValueError("需要平台精确店铺键")
        if date.fromisoformat(day).isoformat() != day or day >= datetime.now(CHINA).date().isoformat():
            raise ValueError("仅支持北京时间完整历史日")
        watch_items = watch_items or []
        if len(watch_items) > 3 or len(set(watch_items)) != len(watch_items) or any(
            not re.fullmatch(r"[0-9]{1,22}", item) for item in watch_items
        ):
            raise ValueError("最多三个不同的官方商品 ID")
        if platform in self.active or platform in self.unconfirmed:
            code = "busy" if platform in self.active else "prior_unconfirmed"
            return encode({"schema": 1, "status": "unavailable", "store_key": store, "date": day,
                           "gaps": [["identity", code]], "raw_artifacts": {}})
        self.active.add(platform)
        try:
            return await self._collect(platform, store, day, watch_items)
        finally:
            self.active.remove(platform)

    async def _collect(self, platform, store, day, watch_items):
        start = time.monotonic()
        dates = [next_day(day, -offset) for offset in range(8)]
        prior = dates[1]
        gaps, raw, daily, rows, item_pages = [], {}, {}, {}, {}
        identity_ok = False
        ads, refund_items = [], []

        async def read(step):
            name = f"{step.group}{('.' + step.date) if step.date else ''}"
            if step.command == "item-list":
                name += ".page" + step.args[3]
            remaining = 85 - (time.monotonic() - start)
            if remaining < 1 or platform in self.unconfirmed:
                gaps.append([name, "not_started"])
                return None
            try:
                payload, error = await self.run(platform, store, step, min(remaining, step.seconds))
            except TimeoutError as exc:
                # Killing the worker cannot prove a browser request already dispatched is gone.
                self.unconfirmed.add(platform)
                payload, error = None, SourceFailure(
                    "timeout_unconfirmed", getattr(exc, "detail", "")
                )
            except asyncio.CancelledError:
                self.unconfirmed.add(platform)
                raise
            if error:
                failure = error if isinstance(error, SourceFailure) else SourceFailure(error, "")
                gap = [name, failure.code]
                if failure.detail:
                    gap.append(failure.detail)
                gaps.append(gap)
                if failure.code == "identity_mismatch":
                    self.unconfirmed.add(platform)
                return None
            if not isinstance(payload, (dict, list)):
                gaps.append([name, "format_error"])
                return None
            return payload

        identity = await read(Step("identity", "identity", (), 8))
        if platform == "jd":
            stores = identity.get("stores", []) if isinstance(identity, dict) else identity
            identity_ok = any(item.get("store_key") == store for item in stores or [])
        else:
            identity_ok = bool(identity and identity.get("store_key") == store)
        if not identity_ok:
            return encode({"schema": 1, "status": "unavailable", "store_key": store, "date": day,
                           "gaps": gaps or [["identity", "identity_mismatch"]], "raw_artifacts": {}})

        async def apply(step):
            nonlocal ads, refund_items
            payload = await read(step)
            if payload is None:
                return
            group, dated = step.group, step.date
            evidence = {}
            try:
                if platform == "jd":
                    actual = payload.get("store_key") or (payload.get("identity") or payload.get("store") or {}).get("store_key")
                    if actual != store:
                        raise ValueError("JD report store mismatch")
                    evidence = jd_evidence(payload)
                if group == "overview":
                    add_overview(platform, payload, dated, dates, daily)
                elif group == "ads":
                    ads, scene_gaps = ads_rows(payload, day, prior)
                    gaps.extend(scene_gaps)
                elif group == "refund_items":
                    if payload.get("code") not in (0, "0", 200, "200") or not payload.get("success"):
                        raise ValueError("unverified refund item response")
                    refund_items = sorted(
                        [[key(row["itemId"]), label(row.get("itemName")), number(row.get("itemCaseEndSucAmt")),
                          number(row.get("itemCaseEndSucCnt"))]
                         for row in payload["data"]["dataSource"] if number(row.get("itemCaseEndSucAmt")) is not None],
                        key=lambda row: (-row[2], row[0]),
                    )[:3]
                elif group == "items" and platform != "jd":
                    page = int(step.args[3])
                    page_rows = rows_for(platform, group, payload, dated, store)
                    current = rows.setdefault((group, dated), {})
                    overlap = current.keys() & page_rows.keys()
                    if overlap:
                        gaps.append([f"items.{dated}.page{page}", "overlapping_ids"])
                    current.update({identifier: value for identifier, value in page_rows.items() if identifier not in overlap})
                    count = len(page_rows)
                    item_pages.setdefault(dated, {})[page] = count
                    if count != TM_ITEM_PAGE_SIZE:
                        gaps.append([f"items.{dated}.page{page}", "unexpected_row_count"])
                else:
                    rows[group, dated] = rows_for(platform, group, evidence.get("report_path", payload), dated, store)
            except (KeyError, ValueError, TypeError, IndexError, AttributeError) as error:
                gaps.append([f"{group}{('.' + dated) if dated else ''}", "scope_unverified"])
                if platform != "jd" and group == "categories":
                    raw.setdefault(group, {})[dated] = {"diagnostic": str(error), "result": payload}
                return
            raw.setdefault(group, {})
            source_record = {"command": step.command, "args": step.args, "result": payload, **evidence}
            if step.command == "item-list":
                raw[group].setdefault(dated, {})[step.args[3]] = source_record
            else:
                raw[group][dated or day] = source_record

        for step in plan(platform, dates):
            await apply(step)
        for step in plan(platform, dates, daily):
            await apply(step)
        fields = JD_FIELDS if platform == "jd" else TM_FIELDS
        overview, counts = metrics(daily, day, prior, dates[1:], fields)
        if any(None in value[:2] for value in overview.values()):
            gaps.append(["overview", "missing_metrics"])
        if any(value < 7 for value in counts.values()):
            gaps.append(["overview", "incomplete_median"])
        drivers = {}
        for group in ("channels", "categories"):
            current, previous = [rows.get((group, source_day), {}) for source_day in (day, prior)]
            scope = ("app_level_1" if platform == "jd" else "returned_tree_roots") if group == "channels" else "returned_category_rows"
            values = paired(current, previous, growth=True)
            if current and previous and not values:
                gaps.append([group, "no_comparable_rows"])
            drivers[group] = {"scope": scope, "rows": values}
        drivers["ads"] = {"window_days": 15, "rows": ads} if platform != "jd" else None
        drivers["refund"] = {"basis": "jd_trade_refund" if platform == "jd" else "completed_event",
                             "metrics": overview.pop("refund"), "items": refund_items}
        current, previous = [rows.get(("items", source_day), {}) for source_day in (day, prior)]
        if platform != "jd" and current and previous:
            sellers = [
                {key(unbox(row["sellerId"])) for page in raw["items"][source_day].values()
                 for row in page["result"]["data"]["data"]}
                for source_day in (day, prior)
            ]
            if sellers[0] != sellers[1]:
                previous = {}
                gaps.append(["items", "different_seller"])
        watch = []
        for item in watch_items:
            now, then = current.get(item, (None, None))[1], previous.get(item, (None, None))[1]
            watch.append([item, now, then, delta(now, then)])
            if now is None or then is None:
                gaps.append(["watch_items", "missing_period:" + item])
        artifact = ARTIFACTS / f"{uuid4().hex}.json"
        result = {
            "schema": 1, "status": "unavailable" if overview["gmv"][0] is None else ("partial" if gaps else "complete"),
            "store_key": store, "date": day, "previous": prior, "baseline_n": counts,
            "elapsed_ms": round((time.monotonic() - start) * 1000), "overview": overview, "drivers": drivers,
            "items": {"scope": "returned_rank_sample", "top": paired(current, previous, count=10), "watch": watch},
            "gaps": gaps, "raw_artifacts": {"bundle": str(artifact)},
        }
        if platform != "jd":
            result["items"]["pages"] = {
                "page_size": TM_ITEM_PAGE_SIZE,
                "current": [item_pages.get(day, {}).get(page) for page in TM_ITEM_PAGES],
                "previous": [item_pages.get(prior, {}).get(page) for page in TM_ITEM_PAGES],
            }
        ARTIFACTS.mkdir(parents=True, exist_ok=True)
        artifact.write_text(encode({"identity": store, "date": day, "sources": raw, "summary": result}), "utf8")
        return bounded(result)
