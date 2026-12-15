"""Extend each existing service in its own process; never edit upstream SYCM."""
from pathlib import Path
import sys
from .metrics import window

ROOT=Path(__file__).resolve().parents[1]


def install(platform):
    from tb import mcp_server as upstream
    from mcp.types import ToolAnnotations
    from mcp.server.mcpserver.exceptions import ToolError
    original=upstream.build

    def build():
        from .catalog import catalog,scenario
        server=original(item_scenario=scenario(platform,'single_product')) if platform=='symc' else original()

        if platform == 'symc':
            @server.tool(description='生意经单款宝贝指标分析。按商品 ID 只读查询销售、退款退货和老客指标。store 填生意经右上角「切换」前的完整店铺显示名。默认今天，历史日期用 YYYY-MM-DD，可填起止日期。',
                         annotations=ToolAnnotations(read_only_hint=True,destructive_hint=False,open_world_hint=True))
            async def shengyijing_item_metrics(item_id: str, store: str, start_date: str = '', end_date: str = '') -> str:
                import asyncio
                import json
                from tb.core.bridge import BridgeError
                from .shengyijing import read_item
                try:
                    result = await asyncio.to_thread(read_item, item_id, store, start_date, end_date)
                except (ValueError, BridgeError) as error:
                    raise ToolError(str(error)) from error
                return json.dumps(result, ensure_ascii=False)

            @server.tool(description='生意经导出全店 SKU 销量（按商家编码），保存原始 CSV，并按 SKU 编码前 10 位汇总 ARTICLE。report_date 默认为北京时间今天，可传 YYYY-MM-DD 查询历史单日。默认按销售额返回前 10 名；用 article 查询指定 ARTICLE。store 填生意经右上角「切换」前的完整店铺显示名。',
                         annotations=ToolAnnotations(read_only_hint=True,destructive_hint=False,open_world_hint=True))
            async def shengyijing_article_sales(store: str, article: str = '', limit: int = 10, report_date: str = '') -> str:
                import asyncio
                import json
                from tb.core.bridge import BridgeError
                from .shengyijing_articles import read_article_sales
                try:
                    result = await asyncio.to_thread(read_article_sales, store, article, limit, report_date)
                except (ValueError, BridgeError, OSError) as error:
                    raise ToolError(str(error)) from error
                return json.dumps(result, ensure_ascii=False, default=str)

        @server.tool(description='本平台方案B模块目录：实施方式、验收要求、排除范围；不取业务数据，不代表所有数据域完整。',
            annotations=ToolAnnotations(read_only_hint=True,destructive_hint=False,open_world_hint=False))
        async def workflow_catalog()->str:
            import json
            return json.dumps(catalog(platform),ensure_ascii=False)

        @server.tool(description=(f'{platform}只读工作流。task=daily或weekly；symc另支持ad-review：无证据则新取数，evidence_path为离线重放，'
            'date为北京时间完整历史日，store必须为对应精确store_key。'
            '统一日期身份校验、七日基线/两周加权比较与JSON/Markdown证据；'
            '广告复盘固定计算渠道、官方类目、SOB、广告费率，保留分页和身份缺口。'
            '基础任务可用resume_path显式复用已核验日期；refresh=true重新取完整窗口。'
            '广告新取渠道/商品/计划和销售，按category_limit分批匹配官方类目，未完成返回next_call。'
            '基础日报不自动采集商品、来源、订单、库存明细，不代替经营原因判断。'),
            annotations=ToolAnnotations(read_only_hint=True,destructive_hint=False,open_world_hint=True))
        async def workflow(task:str,date:str,store:str,evidence_path:str='',resume_path:str='',refresh:bool=False,
                           category_evidence_path:str='',category_limit:int=20)->str:
            try:
                if task=='ad-review':
                    if platform!='symc':raise ValueError('京东广告暂缓接入，不能运行ad-review。')
                    window(platform,store,date,'daily')
                    if evidence_path and (resume_path or refresh or category_evidence_path):raise ValueError('广告重放不能与新取数参数混用。')
                    if not 0<=category_limit<=100:raise ValueError('每批类目查询数应为0至100。')
                else:
                    window(platform,store,date,task)
                    if category_evidence_path:raise ValueError('类目缓存仅适用于广告任务。')
                    if evidence_path and (resume_path or refresh):raise ValueError('证据重放不能与续跑或刷新混用。')
            except ValueError as error:
                raise ToolError(str(error)) from error
            argv=[sys.executable,str(ROOT/'shopdate_cli.py'),platform,'workflow',task,
                  '--date',date,'--store',store]
            if evidence_path:argv+=['--evidence',evidence_path]
            if resume_path:argv+=['--resume',resume_path]
            if refresh:argv+=['--refresh']
            if category_evidence_path:argv+=['--category-evidence',category_evidence_path]
            if task=='ad-review':argv+=['--category-limit',str(category_limit)]
            code,out,err=await upstream.execute(argv,timeout=480)
            return upstream.deliver('shopdate-cli '+platform+' workflow '+task,
                                    code,out,err,slug=platform+'-workflow-'+task)
        return server
    upstream.build=build
