#!/usr/bin/env python3
"""电商多维经营精确归因计算脚本（纯 Python 标准库，零外部依赖，数据不出本机）。

支持子命令：
  lmdi          通用 GMV 三因子 LMDI 精确对数分解 + 客单二次拆解 + 加购率
  sycm-home     一键解析天猫 shopdate-symc 的 home-table JSON（8天趋势），计算前日环比、同星期 LMDI 和近7日中位数
  channel-diff  兼容京东(中文)与天猫(英文)流量来源 JSON，按可比引入成交差额排序
  category-diff 品类/商品明细 JSON，按成交额绝对偏差排序并计算贡献占比
"""
import argparse
import json
import math
import statistics
from datetime import date, timedelta
from pathlib import Path


def _scalar(value):
    if isinstance(value, dict):
        return _scalar(_pick(value, "value", "val", "cur", "current"))
    return value


def _num(value):
    value = _scalar(value)
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        number = float(value.replace(",", "").strip() if isinstance(value, str) else value)
    except (ValueError, OverflowError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _percent(value, *, unit="fraction", bounded=False):
    value = _scalar(value)
    if isinstance(value, str) and value.strip().endswith("%"):
        unit = "percent"
        value = value.strip()[:-1]
    number = _num(value)
    if number is None or unit not in ("fraction", "percent"):
        return None
    if bounded and number > (1 if unit == "fraction" else 100):
        return None
    return round(number * (100 if unit == "fraction" else 1), 2)


def _round(value, digits=2):
    return round(value, digits) if value is not None else None


def _ratio(numerator, denominator):
    return numerator / denominator if numerator is not None and denominator is not None and denominator > 0 else None


def _delta(current, baseline):
    return current - baseline if current is not None and baseline is not None else None


def _change(current, baseline, digits=2):
    ratio = _ratio(current, baseline)
    return round((ratio - 1) * 100, digits) if ratio is not None else None


def _pick(d: dict, *keys):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def lmdi_decompose(g1: float, g0: float, factors: list[tuple[str, float, float]]) -> dict:
    """LMDI (Logarithmic Mean Divisia Index) 加法分解，无残差、无交互项重复计算。"""
    dg = _delta(g1, g0)
    if not g1 or not g0 or any(not current or not baseline for _, current, baseline in factors):
        return {"status": "unavailable", "error": "成交额及全部因子须有同口径正值", "delta_gmv": _round(dg)}
    # The logarithmic mean tends to GMV when the two amounts are equal.
    same_gmv = abs(dg) < 1e-9
    mean = g0 if same_gmv else dg / (math.log1p(dg / g0) if abs(dg) < g0 / 2 else math.log(g1) - math.log(g0))
    contribs = {}
    for name, v1, v0 in factors:
        amt = mean * (math.log(v1) - math.log(v0))
        contribs[name] = {
            "current": round(v1, 4),
            "baseline": round(v0, 4),
            "pct_change": _change(v1, v0),
            "amount": round(amt, 2),
            "share_pct": None if same_gmv else round(amt / dg * 100, 1),
        }
    return {
        "current_gmv": round(g1, 2),
        "baseline_gmv": round(g0, 2),
        "delta_gmv": round(dg, 2),
        "pct_change": round((g1 / g0 - 1.0) * 100, 2),
        "contributions": contribs,
    }


def _full_lmdi_report(label: str, g1: float, u1: float, b1: float, q1: float | None, c1: float | None,
                      g0: float, u0: float, b0: float, q0: float | None, c0: float | None) -> dict:
    g1, u1, b1, q1, c1, g0, u0, b0, q0, c0 = map(_num, (g1, u1, b1, q1, c1, g0, u0, b0, q0, c0))
    cr1, cr0 = _ratio(b1, u1), _ratio(b0, u0)
    aov1, aov0 = _ratio(g1, b1), _ratio(g0, b0)
    res = lmdi_decompose(g1, g0, [("访客数(UV)", u1, u0), ("转化率(CR)", cr1, cr0), ("客单价(AOV)", aov1, aov0)])
    res["label"] = label
    cr_delta = _delta(cr1, cr0)
    res["cr_change_pp"] = _round(cr_delta * 100 if cr_delta is not None else None)
    if q1 and q0 and b1 and b0 and g1 and g0:
        upt1, upt0 = q1 / b1, q0 / b0
        asp1, asp0 = g1 / q1, g0 / q0
        res["aov_breakdown"] = {
            "连带率(件/人)": {"current": round(upt1, 2), "baseline": round(upt0, 2), "pct_change": _change(upt1, upt0)},
            "件单价(元/件)": {"current": round(asp1, 2), "baseline": round(asp0, 2), "pct_change": _change(asp1, asp0)},
        }
    r1, r0 = _percent(_ratio(c1, u1)), _percent(_ratio(c0, u0))
    if r1 is not None and r0 is not None:
        res["cart_signal"] = {
            "current_cart_users": c1,
            "baseline_cart_users": c0,
            "current_cart_rate_pct": r1,
            "baseline_cart_rate_pct": r0,
            "cart_rate_change_pp": round(r1 - r0, 2),
        }
    return res


def cmd_lmdi(args: argparse.Namespace) -> None:
    res = _full_lmdi_report(
        args.label, args.gmv1, args.uv1, args.buyers1, args.qty1, args.cart1,
        args.gmv0, args.uv0, args.buyers0, args.qty0, args.cart0,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def _find_dict_list(payload) -> list[dict]:
    if isinstance(payload, list):
        return [row for row in payload if isinstance(row, dict)]
    if isinstance(payload, dict):
        for key in ("rows", "records", "items", "data", "list", "preview"):
            value = payload.get(key)
            if isinstance(value, list):
                return _find_dict_list(value)
            if isinstance(value, dict) and key == "data":
                return _find_dict_list(value)
    return []


def _extract_rows_with_report(path_str: str) -> tuple[dict, list[dict]]:
    path = Path(path_str)
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict):
        return {}, _find_dict_list(payload)

    data = payload
    report_path = payload.get("report_path")
    if isinstance(report_path, str) and report_path:
        location = path.parent / report_path
        try:
            full = json.loads(location.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            data = {**payload, "coverage": "preview", "partial": True}
        else:
            identity = ("platform", "store_key", "date", "compare_date")
            conflict = isinstance(full, dict) and any(
                key in payload and key in full and payload[key] != full[key] for key in identity
            )
            if conflict or not isinstance(full, (dict, list)):
                data = {**payload, "coverage": "preview", "partial": True}
            elif isinstance(full, dict):
                data = {key: payload[key] for key in identity if key in payload} | full
            else:
                data = {key: payload[key] for key in identity if key in payload} | {"rows": full}
    elif "preview" in payload and not any(key in payload for key in ("rows", "records", "items", "data", "list")):
        data = {**payload, "coverage": "preview", "partial": True}
    return data, _find_dict_list(data)


def cmd_sycm_home(args: argparse.Namespace) -> None:
    """一键解析天猫 sycm home-table JSON（兼容 {"data": {"YYYY-MM-DD": {...}}} 字典格式与列表格式）。"""
    top, raw_rows = _extract_rows_with_report(args.file)
    # 优先检测真实天猫 sycm home-table 格式：{"data": {"2026-12-05": {...}, ...}}
    date_map = top.get("data") if isinstance(top, dict) and isinstance(top.get("data"), dict) else None
    if date_map and any(len(str(k)) >= 10 and str(k)[:4].isdigit() and "-" in str(k) for k in date_map.keys()):
        raw_rows = [{**(v if isinstance(v, dict) else {}), "date": str(k)[:10]} for k, v in date_map.items()]

    daily = {}
    duplicate_dates = set()
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        value = _pick(row, "date", "statDate", "theDate", "day", "dt")
        try:
            day = date.fromisoformat(str(value)[:10])
        except ValueError:
            continue
        if day in daily:
            duplicate_dates.add(day)
            continue
        pay = _num(_pick(row, "payAmt", "pay_amt", "gmv"))
        uv = _num(_pick(row, "uv", "shopUv"))
        buyers = _num(_pick(row, "payByrCnt", "pay_byr_cnt", "buyers"))
        spend = [_num(row.get(k)) for k in ("p4pExpendAmt", "cubeAmt", "feedCharge", "adStrategyAmt", "tkExpendAmt")]
        daily[day] = {
            "payAmt": pay, "netPay": _num(_pick(row, "netPaymentAmount", "netPayAmt")),
            "uv": uv, "buyers": buyers, "qty": _num(_pick(row, "payItmCnt", "pay_itm_cnt", "qty")),
            "cart": _num(_pick(row, "cartByrCnt", "cart_byr_cnt", "addCartByrCnt")),
            "rfdSucAmt": _num(_pick(row, "rfdSucAmt", "refundAmt")),
            "adSpend": sum(spend) if all(value is not None for value in spend) else None,
            "cr": _ratio(buyers, uv), "aov": _ratio(pay, buyers),
        }

    target = args.date or max(daily, default=None)
    if target is None or target not in daily or target in duplicate_dates:
        print(json.dumps({"status": "unavailable", "error": "目标日期缺失或重复", "target_date": str(target)}, ensure_ascii=False))
        return

    cur = daily[target]
    history = [target - timedelta(days=offset) for offset in range(1, 8)]
    out = {
        "target_date": target.isoformat(),
        "days_loaded": len(daily),
        "missing_baseline_dates": [str(day) for day in history if day not in daily or day in duplicate_dates],
        "target_metrics": {
            "payAmt": _round(cur["payAmt"]), "netPay": _round(cur["netPay"]),
            "uv": cur["uv"], "buyers": cur["buyers"], "qty": cur["qty"],
            "cr_pct": _percent(cur["cr"]), "aov": _round(cur["aov"]),
            "cart_users": cur["cart"], "cart_rate_pct": _percent(_ratio(cur["cart"], cur["uv"])),
            "rfdSucAmt": _round(cur["rfdSucAmt"]), "adSpend": _round(cur["adSpend"]),
            "ad_spend_to_pay_pct": _percent(_ratio(cur["adSpend"], cur["payAmt"])),
        },
    }

    fields = ("payAmt", "uv", "buyers", "qty", "cart")
    for day, key, label in ((history[0], "vs_prev_day_lmdi", "前日环比"),
                            (history[-1], "vs_same_weekday_lmdi", "上周同星期")):
        if day in daily and day not in duplicate_dates:
            out[key] = _full_lmdi_report(
                f"{target} vs {day}({label})", *(cur[field] for field in fields),
                *(daily[day][field] for field in fields),
            )

    if not out["missing_baseline_dates"]:
        medians = {}
        for field in ("payAmt", "uv", "cr", "aov"):
            values = [daily[day][field] for day in history]
            medians[field] = statistics.median(values) if all(value is not None for value in values) else None
        out["vs_7d_median"] = {
            "median_days": 7, "payAmt_med": _round(medians["payAmt"]),
            "payAmt_vs_med_pct": _change(cur["payAmt"], medians["payAmt"]),
            "uv_med": _round(medians["uv"], 1), "uv_vs_med_pct": _change(cur["uv"], medians["uv"]),
            "cr_med_pct": _percent(medians["cr"]), "aov_med": _round(medians["aov"]),
        }
    print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))


def _comparison_coverage(data, rows, delta_key, *, unique_ids=True):
    comparable = sum(row[delta_key] is not None for row in rows)
    complete = (
        not data.get("partial") and data.get("complete") is not False
        and data.get("complete_for_request") is not False
        and data.get("coverage") not in ("sample_only", "preview")
        and (data.get("complete") is True or data.get("complete_for_request") is True)
    )
    return {
        "reported": data.get("coverage"),
        "source_complete_for_request": complete,
        "rows": len(rows),
        "comparable_rows": comparable,
        "all_rows_comparable": bool(rows) and comparable == len(rows) and unique_ids,
    }


def _sort_diffs(rows, key):
    rows.sort(key=lambda row: (row[key] is None, row[key] if row[key] is not None else 0))


def cmd_channel_diff(args: argparse.Namespace) -> None:
    data, rows = _extract_rows_with_report(args.file)
    parsed = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        metrics = row.get("metrics")
        if isinstance(metrics, dict):
            metrics = {key: value for key, value in metrics.items() if isinstance(value, dict)}
            uv = metrics.get("引入商详访客数", {})
            gmv = metrics.get("引入成交金额", {})
            cr = metrics.get("引入成交转化率", {})
            u1, u0 = _num(uv.get("value")), _num(uv.get("previous"))
            g1, g0 = _num(gmv.get("value")), _num(gmv.get("previous"))
            c1 = _percent(cr.get("value"), unit=cr.get("unit", "fraction"), bounded=True)
            c0 = _percent(cr.get("previous"), unit=cr.get("unit", "fraction"), bounded=True)
            name = row.get("name") or row.get("source_id")
        else:
            name = _pick(row, "name", "pageName", "flowName", "srcName", "channel", "source_name")
            u1 = _num(_pick(row, "uv", "shopUv", "uvCur", "curUv"))
            u0 = _num(_pick(row, "uvPrev", "prevUv", "compareUv"))
            g1 = _num(_pick(row, "payAmt", "gmv", "payAmtCur", "curPayAmt"))
            g0 = _num(_pick(row, "payAmtPrev", "prevPayAmt", "comparePayAmt"))
            c1 = _percent(_pick(row, "payRate", "cr", "payRateCur"), bounded=True)
            c0 = _percent(_pick(row, "payRatePrev", "prevPayRate"), bounded=True)

        parsed.append({
            "channel": name or "未知", "uv_cur": u1, "uv_prev": u0,
            "uv_diff": _delta(u1, u0), "uv_pct": _change(u1, u0, 1),
            "gmv_cur": _round(g1), "gmv_prev": _round(g0),
            "gmv_diff": _round(_delta(g1, g0)), "gmv_pct": _change(g1, g0, 1),
            "uv_value": _round(_ratio(g1, u1)), "cr_cur_pct": c1, "cr_prev_pct": c0,
        })

    _sort_diffs(parsed, "gmv_diff")
    coverage = _comparison_coverage(data, parsed, "gmv_diff")
    net = negative = positive = top3_share = None
    if coverage["source_complete_for_request"] and coverage["all_rows_comparable"] and data.get("additive") is True:
        deltas = [row["gmv_diff"] for row in parsed]
        drags = [amount for amount in deltas if amount < 0]
        net = round(sum(deltas), 2)
        negative = round(sum(drags), 2)
        positive = round(sum(amount for amount in deltas if amount > 0), 2)
        top3_share = round(sum(drags[:3]) / negative * 100, 1) if negative else None
    out = {
        "date": data.get("date"), "compare_date": data.get("compare_date"),
        "channel_count": len(parsed), "coverage": coverage, "net_gmv_diff": net,
        "total_negative_diff": negative, "total_positive_diff": positive,
        "top3_drag_share_of_negative_pct": top3_share,
        "channels_sorted_by_gmv_diff": parsed,
        "note": "渠道引入成交可能重叠。只有覆盖完整且来源确认可加总时才计算合计。",
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))


def cmd_category_diff(args: argparse.Namespace) -> None:
    data, rows = _extract_rows_with_report(args.file)
    parsed = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        name = _pick(row, "name", "category", "cat_name", "cateName", "itemTitle", "title")
        row_id = _pick(row, "id", "item_id", "itemId", "sku_id", "skuId", "spu_id", "spuId", "category_id", "cateId")
        cur = _num(_pick(row, "current", "value", "gmv", "payAmt"))
        prev = _num(_pick(row, "previous", "baseline", "payAmtPrev"))
        parsed.append({
            "id": str(row_id) if row_id is not None else None,
            "name": name or "未知", "current": _round(cur), "previous": _round(prev),
            "diff": _round(_delta(cur, prev)), "pct_change": _change(cur, prev, 1),
        })
    _sort_diffs(parsed, "diff")
    ids = [row["id"] for row in parsed if row["id"] is not None]
    coverage = _comparison_coverage(data, parsed, "diff", unique_ids=len(ids) == len(set(ids)) == len(parsed))
    net = None
    if coverage["source_complete_for_request"] and coverage["all_rows_comparable"] and data.get("additive") is True:
        net = round(sum(row["diff"] for row in parsed), 2)
    for row in parsed:
        row["share_of_net_pct"] = round(row["diff"] / net * 100, 1) if net else None
    print(json.dumps({"net_diff": net, "coverage": coverage, "categories": parsed[:30]},
                     ensure_ascii=False, indent=2, allow_nan=False))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("lmdi", help="通用 GMV 三因子 LMDI 精确分解")
    p1.add_argument("--label", default="目标日对比基线日")
    p1.add_argument("--gmv1", type=float, required=True)
    p1.add_argument("--uv1", type=float, required=True)
    p1.add_argument("--buyers1", type=float, required=True)
    p1.add_argument("--qty1", type=float, default=None)
    p1.add_argument("--cart1", type=float, default=None)
    p1.add_argument("--gmv0", type=float, required=True)
    p1.add_argument("--uv0", type=float, required=True)
    p1.add_argument("--buyers0", type=float, required=True)
    p1.add_argument("--qty0", type=float, default=None)
    p1.add_argument("--cart0", type=float, default=None)
    p1.set_defaults(func=cmd_lmdi)

    p_sycm = sub.add_parser("sycm-home", help="一键解析天猫 sycm home-table 多日 JSON 并输出 LMDI 与中位数对比")
    p_sycm.add_argument("--file", required=True)
    p_sycm.add_argument("--date", type=date.fromisoformat, help="按目标日计算，默认使用文件内最新日期")
    p_sycm.set_defaults(func=cmd_sycm_home)

    p2 = sub.add_parser("channel-diff", help="解析流量来源 JSON（兼容京东/天猫）按绝对偏差排序")
    p2.add_argument("--file", required=True)
    p2.set_defaults(func=cmd_channel_diff)

    p3 = sub.add_parser("category-diff", help="品类/商品绝对偏差与贡献占比计算")
    p3.add_argument("--file", required=True)
    p3.set_defaults(func=cmd_category_diff)

    args = parser.parse_args()
    args.func(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
