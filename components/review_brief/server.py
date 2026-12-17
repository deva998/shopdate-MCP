"""Isolated MCP entry for the two historical review briefs."""

import json
from pathlib import Path

from mcp.server import MCPServer
from mcp.types import ToolAnnotations

from review_brief import Review


release = json.loads((Path(__file__).resolve().parents[2] / "release-info.json").read_text("utf8"))
mcp = MCPServer(name="shopdate-review-brief", version=release["package_version"])
review = Review()
read_only = ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=True)


@mcp.tool(annotations=read_only, structured_output=False)
async def jd_review_brief(store_key: str, date: str, watch_items: list[str] | None = None) -> str:
    """京东完整日标准复盘。精确 jd:mall 店铺键，日期 YYYY-MM-DD。可传最多 3 个 SPU ID。返回成交、渠道、品类、商品、退款及证据缺口。"""
    return await review.collect("jd", store_key, date, watch_items)


@mcp.tool(annotations=read_only, structured_output=False)
async def tmall_review_brief(store_key: str, date: str, watch_items: list[str] | None = None) -> str:
    """天猫完整日标准复盘。精确 sycm:account 店铺键，日期 YYYY-MM-DD。可传最多 3 个商品 ID。返回支付、渠道、品类、商品、退款、万相台及证据缺口。"""
    return await review.collect("symc", store_key, date, watch_items)


if __name__ == "__main__":
    mcp.run()
