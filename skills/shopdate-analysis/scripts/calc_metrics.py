#!/usr/bin/env python3
"""电商多维经营精确归因计算脚本（纯 Python 标准库，零外部依赖，数据不出本机）。

支持子命令：
  lmdi          通用 GMV 三因子 LMDI 精确对数分解 + 客单二次拆解 + 加购率
  sycm-home     一键解析天猫 shopdate-symc 的 home-table JSON（8天趋势），0.1 秒出前日环比 + 同星期 LMDI + 近7日中位数 + 推广/退款扫雷
  channel-diff  兼容京东(中文)与天猫(英文)流量来源 JSON，按引入成交绝对偏差排序并计算贡献占比
  category-diff 品类/商品明细 JSON，按成交额绝对偏差排序并计算贡献占比
"""
import argparse
import json
import math
import statistics
from pathlib import Path


def _num(v) -> float:
    if v is None:
        return 0.0
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, dict):
        for k in ("value", "val", "cur", "current"):
            if k in v and v[k] is not None:
                return _num(v[k])
        return 0.0
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except Exception:
        return 0.0


def _pick(d: dict, *keys):
    for k in keys:
        if k in d and d[k] is not None:
            return d[k]
    return None


def lmdi_decompose(g1: float, g0: float, factors: list[tuple[str, float, float]]) -> dict:
    """LMDI (Logarithmic Mean Divisia Index) 加法分解，无残差、无交互项重复计算。"""
    dg = g1 - g0
    if g1 <= 0 or g0 <= 0:
        return {"error": "GMV 必须大于 0 才能执行 LMDI 分解", "delta_gmv": round(dg, 2)}
    if abs(g1 - g0) < 1e-9:
        return {
            "current_gmv": round(g1, 2),
            "baseline_gmv": round(g0, 2),
            "delta_gmv": 0.0,
            "pct_change": 0.0,
            "contributions": {name: {"amount": 0.0, "share_pct": 0.0} for name, _, _ in factors},
        }
    L = dg / math.log(g1 / g0)
    contribs = {}
    for name, v1, v0 in factors:
        if v1 <= 0 or v0 <= 0:
            contribs[name] = {"amount": None, "share_pct": None, "note": "因子值 <= 0 无法对数分解"}
            continue
        amt = L * math.log(v1 / v0)
        contribs[name] = {
            "current": round(v1, 4),
            "baseline": round(v0, 4),
            "pct_change": round((v1 / v0 - 1.0) * 100, 2),
            "amount": round(amt, 2),
            "share_pct": round((amt / dg) * 100, 1),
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
    cr1 = b1 / u1 if u1 > 0 else 0.0
    cr0 = b0 / u0 if u0 > 0 else 0.0
    aov1 = g1 / b1 if b1 > 0 else 0.0
    aov0 = g0 / b0 if b0 > 0 else 0.0
    res = lmdi_decompose(g1, g0, [("访客数(UV)", u1, u0), ("转化率(CR)", cr1, cr0), ("客单价(AOV)", aov1, aov0)])
    res["label"] = label
    res["cr_change_pp"] = round((cr1 - cr0) * 100, 2)
    if q1 and q0 and b1 > 0 and b0 > 0:
        upt1, upt0 = q1 / b1, q0 / b0
        asp1, asp0 = g1 / q1, g0 / q0
        res["aov_breakdown"] = {
            "连带率(件/人)": {"current": round(upt1, 2), "baseline": round(upt0, 2), "pct_change": round((upt1 / upt0 - 1) * 100, 2)},
            "件单价(元/件)": {"current": round(asp1, 2), "baseline": round(asp0, 2), "pct_change": round((asp1 / asp0 - 1) * 100, 2)},
        }
    if c1 is not None and c0 is not None and u1 > 0 and u0 > 0:
        r1, r0 = c1 / u1 * 100, c0 / u0 * 100
        res["cart_signal"] = {
            "current_cart_users": int(c1),
            "baseline_cart_users": int(c0),
            "current_cart_rate_pct": round(r1, 2),
            "baseline_cart_rate_pct": round(r0, 2),
            "cart_rate_change_pp": round(r1 - r0, 2),
        }
    return res


def cmd_lmdi(args: argparse.Namespace) -> None:
    res = _full_lmdi_report(
        args.label, args.gmv1, args.uv1, args.buyers1, args.qty1, args.cart1,
        args.gmv0, args.uv0, args.buyers0, args.qty0, args.cart0,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))


def _find_dict_list(obj) -> list[dict]:
    if isinstance(obj, list) and obj and isinstance(obj[0], dict):
        return obj
    if isinstance(obj, dict):
        for key in ("rows", "records", "items", "data", "list", "preview"):
            if key in obj:
                found = _find_dict_list(obj[key])
                if found:
                    return found
        for v in obj.values():
            if isinstance(v, (dict, list)):
                found = _find_dict_list(v)
                if found:
                    return found
    return []


def _extract_rows_with_report(path_str: str) -> tuple[dict, list[dict]]:
    p = Path(path_str)
    data = json.loads(p.read_text(encoding="utf-8"))
    rows = _find_dict_list(data)
    if isinstance(data, dict):
        rp = data.get("report_path")
        if rp and Path(rp).is_file():
            try:
                full = json.loads(Path(rp).read_text(encoding="utf-8"))
                full_rows = _find_dict_list(full)
                if len(full_rows) >= len(rows):
                    rows = full_rows
            except Exception:
                pass
    return (data if isinstance(data, dict) else {}), rows


def cmd_sycm_home(args: argparse.Namespace) -> None:
    """一键解析天猫 sycm home-table JSON（兼容 {"data": {"YYYY-MM-DD": {...}}} 字典格式与列表格式）。"""
    top, raw_rows = _extract_rows_with_report(args.file)
    # 优先检测真实天猫 sycm home-table 格式：{"data": {"2026-12-05": {...}, ...}}
    date_map = top.get("data") if isinstance(top, dict) and isinstance(top.get("data"), dict) else None
    if date_map and any(len(str(k)) >= 10 and str(k)[:4].isdigit() and "-" in str(k) for k in date_map.keys()):
        raw_rows = [{"date": str(k)[:10], **(v if isinstance(v, dict) else {})} for k, v in date_map.items()]

    daily = []
    for r in raw_rows:
        dt = str(_pick(r, "date", "statDate", "theDate", "day", "dt") or "")[:10]
        pay = _num(_pick(r, "payAmt", "pay_amt", "gmv"))
        uv = _num(_pick(r, "uv", "shopUv"))
        buyers = _num(_pick(r, "payByrCnt", "pay_byr_cnt", "buyers"))
        qty = _num(_pick(r, "payItmCnt", "pay_itm_cnt", "qty"))
        cart = _num(_pick(r, "cartByrCnt", "cart_byr_cnt", "addCartByrCnt"))
        net_pay = _num(_pick(r, "netPaymentAmount", "netPayAmt"))
        rfd = _num(_pick(r, "rfdSucAmt", "refundAmt"))
        ad_spend = sum(_num(r.get(k)) for k in ("p4pExpendAmt", "cubeAmt", "feedCharge", "adStrategyAmt", "tkExpendAmt"))
        if dt and (pay > 0 or uv > 0):
            daily.append({
                "date": dt, "payAmt": pay, "netPay": net_pay, "uv": uv, "buyers": buyers,
                "qty": qty, "cart": cart, "rfdSucAmt": rfd, "adSpend": round(ad_spend, 2),
                "cr": buyers / uv if uv > 0 else 0.0,
                "aov": pay / buyers if buyers > 0 else 0.0,
            })
    daily.sort(key=lambda x: x["date"])
    if not daily:
        print(json.dumps({"error": "未在 JSON 中找到包含 date 与 payAmt/uv 的每日记录"}, ensure_ascii=False, indent=2))
        return

    cur = daily[-1]
    out: dict = {
        "target_date": cur["date"],
        "days_loaded": len(daily),
        "target_metrics": {
            "payAmt": round(cur["payAmt"], 2),
            "netPay": round(cur["netPay"], 2),
            "uv": int(cur["uv"]),
            "buyers": int(cur["buyers"]),
            "qty": int(cur["qty"]),
            "cr_pct": round(cur["cr"] * 100, 2),
            "aov": round(cur["aov"], 2),
            "cart_users": int(cur["cart"]),
            "cart_rate_pct": round(cur["cart"] / cur["uv"] * 100, 2) if cur["uv"] > 0 else 0.0,
            "rfdSucAmt": round(cur["rfdSucAmt"], 2),
            "adSpend": cur["adSpend"],
            "ad_spend_to_pay_pct": round(cur["adSpend"] / cur["payAmt"] * 100, 2) if cur["payAmt"] > 0 else 0.0,
        },
    }

    if len(daily) >= 2:
        prev = daily[-2]
        out["vs_prev_day_lmdi"] = _full_lmdi_report(
            f"{cur['date']} vs {prev['date']}(前日环比)",
            cur["payAmt"], cur["uv"], cur["buyers"], cur["qty"] or None, cur["cart"],
            prev["payAmt"], prev["uv"], prev["buyers"], prev["qty"] or None, prev["cart"],
        )

    if len(daily) >= 8:
        w_prev = daily[-8]
        out["vs_same_weekday_lmdi"] = _full_lmdi_report(
            f"{cur['date']} vs {w_prev['date']}(上周同星期)",
            cur["payAmt"], cur["uv"], cur["buyers"], cur["qty"] or None, cur["cart"],
            w_prev["payAmt"], w_prev["uv"], w_prev["buyers"], w_prev["qty"] or None, w_prev["cart"],
        )

    hist = daily[:-1][-7:]
    if hist:
        med_pay = statistics.median(x["payAmt"] for x in hist)
        med_uv = statistics.median(x["uv"] for x in hist)
        med_cr = statistics.median(x["cr"] for x in hist)
        med_aov = statistics.median(x["aov"] for x in hist)
        out["vs_7d_median"] = {
            "median_days": len(hist),
            "payAmt_med": round(med_pay, 2),
            "payAmt_vs_med_pct": round((cur["payAmt"] / med_pay - 1) * 100, 2) if med_pay > 0 else None,
            "uv_med": round(med_uv, 1),
            "uv_vs_med_pct": round((cur["uv"] / med_uv - 1) * 100, 2) if med_uv > 0 else None,
            "cr_med_pct": round(med_cr * 100, 2),
            "aov_med": round(med_aov, 2),
        }

    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_channel_diff(args: argparse.Namespace) -> None:
    data, rows = _extract_rows_with_report(args.file)
    parsed = []
    for r in rows:
        ms = r.get("metrics") if isinstance(r.get("metrics"), dict) else None
        if ms is not None:
            # 京东 shopdate-jd traffic-sources 结构
            uv_obj = ms.get("引入商详访客数") or {}
            gmv_obj = ms.get("引入成交金额") or {}
            cr_obj = ms.get("引入成交转化率") or {}
            u1, u0 = _num(uv_obj.get("value")), _num(uv_obj.get("previous"))
            g1, g0 = _num(gmv_obj.get("value")), _num(gmv_obj.get("previous"))
            c1, c0 = cr_obj.get("value"), cr_obj.get("previous")
            name = r.get("name") or r.get("source_id") or "未知"
        else:
            # 天猫 sycm / 通用扁平结构
            name = _pick(r, "name", "pageName", "flowName", "srcName", "channel", "source_name") or "未知"
            u1 = _num(_pick(r, "uv", "shopUv", "uvCur", "curUv"))
            u0 = _num(_pick(r, "uvPrev", "prevUv", "compareUv"))
            g1 = _num(_pick(r, "payAmt", "gmv", "payAmtCur", "curPayAmt"))
            g0 = _num(_pick(r, "payAmtPrev", "prevPayAmt", "comparePayAmt"))
            c1 = _pick(r, "payRate", "cr", "payRateCur")
            c0 = _pick(r, "payRatePrev", "prevPayRate")

        parsed.append({
            "channel": name,
            "uv_cur": int(u1),
            "uv_prev": int(u0),
            "uv_diff": int(u1 - u0),
            "uv_pct": round((u1 / u0 - 1) * 100, 1) if u0 > 0 else None,
            "gmv_cur": round(g1, 2),
            "gmv_prev": round(g0, 2),
            "gmv_diff": round(g1 - g0, 2),
            "gmv_pct": round((g1 / g0 - 1) * 100, 1) if g0 > 0 else None,
            "uv_value": round(g1 / u1, 2) if u1 > 0 else 0.0,
            "cr_cur_pct": round(_num(c1) * (100 if _num(c1) <= 1 else 1), 2) if c1 is not None else None,
            "cr_prev_pct": round(_num(c0) * (100 if _num(c0) <= 1 else 1), 2) if c0 is not None else None,
        })

    parsed.sort(key=lambda x: x["gmv_diff"])
    total_neg = sum(x["gmv_diff"] for x in parsed if x["gmv_diff"] < 0)
    total_pos = sum(x["gmv_diff"] for x in parsed if x["gmv_diff"] > 0)
    net_diff = sum(x["gmv_diff"] for x in parsed)
    top_drag_sum = sum(x["gmv_diff"] for x in parsed[:3] if x["gmv_diff"] < 0)

    out = {
        "date": data.get("date"),
        "compare_date": data.get("compare_date"),
        "channel_count": len(parsed),
        "net_gmv_diff": round(net_diff, 2),
        "total_negative_diff": round(total_neg, 2),
        "total_positive_diff": round(total_pos, 2),
        "top3_drag_share_of_negative_pct": round((top_drag_sum / total_neg) * 100, 1) if total_neg < 0 else 0.0,
        "channels_sorted_by_gmv_diff": parsed,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))


def cmd_category_diff(args: argparse.Namespace) -> None:
    _, rows = _extract_rows_with_report(args.file)
    parsed = []
    for r in rows:
        name = _pick(r, "name", "category", "cat_name", "cateName", "itemTitle", "title") or "未知"
        cur = _num(_pick(r, "current", "value", "gmv", "payAmt"))
        prev = _num(_pick(r, "previous", "baseline", "payAmtPrev"))
        diff = cur - prev
        parsed.append({
            "name": name,
            "current": round(cur, 2),
            "previous": round(prev, 2),
            "diff": round(diff, 2),
            "pct_change": round((cur / prev - 1) * 100, 1) if prev > 0 else None,
        })
    parsed.sort(key=lambda x: x["diff"])
    net = sum(x["diff"] for x in parsed)
    for x in parsed:
        x["share_of_net_pct"] = round((x["diff"] / net) * 100, 1) if abs(net) > 1e-6 else 0.0
    print(json.dumps({"net_diff": round(net, 2), "categories": parsed[:30]}, ensure_ascii=False, indent=2))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)

    p1 = sub.add_parser("lmdi", help="通用 GMV 三因子 LMDI 精确分解")
    p1.add_argument("--label", default="目标日 vs 基线日")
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
