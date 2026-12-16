"""Review projections for existing Shopdate results, independent of dates and stores."""
from dataclasses import dataclass


@dataclass(frozen=True)
class View:
    path: tuple[str, ...]
    limit: int
    fields: tuple[str, ...] = ()
    offset: int = 0
    end_offset: int | None = None


VIEWS = {
    "sycm-home-table": {
        "sales": View(("data",), 8, ("payAmt", "uv", "payByrCnt", "payRate", "payCr", "payItmCnt",
                                     "payOrdCnt", "sucRefundAmt", "refundSucAmt", "mbrPayAmt", "payPct", "payPerByr")),
        "refund_and_audience": View(("data",), 8, ("rfdSucAmt", "payShopRfdAmt", "cartByrCnt", "payOldByrCnt",
                                                  "olderPayAmt", "p4pExpendAmt", "tkExpendAmt", "admCostFamtQzt")),
    },
    "sycm-cate-list": {
        "categories": View(("data",), 25, ("cateName", "cateId", "isLeaf", "payAmt", "payItmCnt", "uv")),
    },
    "sycm-item-list": {
        "items": View(("data", "data"), 20, ("itemId", "payAmt", "payItmCnt")),
        "official_total": View(("data", "recordCount"), 1),
    },
    "sycm-refund-item-list": {
        "top_reasons": View(("data", "dataSource"), 4, end_offset=4),
        "remaining_items": View(("data", "dataSource"), 20,
                                ("itemId", "itemName", "itemCaseEndSucAmt", "itemCaseEndSucCnt"), offset=4),
        "official_total": View(("data", "count"), 1),
    },
    "sycm-shop-source-tree": {
        "sources": View(("summary", "rows"), 60, ("pageId", "pageName", "pageLevel", "uv", "payAmt")),
    },
    "jd-traffic-sources": {
        "sources": View(("preview",), 10),
    },
    "jd-category-analysis": {
        "categories": View(("results", "0", "result", "rows"), 50,
                           ("CategoryName", "SecondName", "INDSECCATID", "OrdAmt", "OrdAmt_HB", "UV")),
    },
    "jd-industry-options": {
        "categories": View(("result", "rows", "0", "dimVals"), 30, ("label", "value")),
    },
    "jd-industry-shops": {
        "comparison_scope": View(("query_scope",), 10),
        "shops": View(("result", "rows"), 10, ("shopName", "rank", "cmp_rank", "shopId", "tag",
                                              "jdr_sch_trade_deal_ord_ord_amt_sz_trade_deal_snapshot")),
    },
    "jd-daily-check-full": {
        "terminals": View(("structure", "terminal_comparison"), 35),
        "products": View(("structure", "products"), 35),
        "sources": View(("structure", "source_layers"), 35),
    },
    "jd-product-diagnosis-full": {
        "sku_comparison": View(("items",), 20,
                               ("sku_id", "color", "size", "total_stock_now", "current", "previous", "amount_change")),
    },
}
