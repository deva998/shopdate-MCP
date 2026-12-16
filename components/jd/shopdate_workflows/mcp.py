"""Extend each existing service in its own process; never edit upstream SYCM."""
from pathlib import Path
import sys
import asyncio
import json
from .metrics import window
from .reuse import check_missing_fields
from .concurrent_reads import ConcurrentReads

ROOT=Path(__file__).resolve().parents[1]


def install(platform):
    from tb import mcp_server as upstream
    from mcp.types import ToolAnnotations
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver.exceptions import ToolError
    from .saved_results import SavedResults
    original=upstream.build
    def build():
        saved=SavedResults()

        def deliver(title, code, out, err, *, slug):
            registered = []

            def register(path):
                token = saved.register(path, slug)
                if token:
                    registered.append(token)
                return token

            result = upstream.deliver(title, code, out, err, slug=slug, save_result=register)
            if registered:
                result += saved.review_hint(registered[0])
            if platform != "jd" or slug not in {"jd-daily-check", "jd-weekly-review", "jd-product-diagnosis"}:
                return result
            try:
                payload = json.loads(out)
                report = payload.get("report", payload)
                path = Path(report["report_path"]).resolve()
                root = (upstream.ROOT / "data" / "jd").resolve()
                if path.name == "report.json" and path.is_relative_to(root):
                    result_id = saved.register(path, slug + "-full")
                    if result_id:
                        result += f"\n完整京东报告可用同一 MCP 的 read_result(result_id='{result_id}') 回读。"
                        result += saved.review_hint(result_id)
            except (KeyError, TypeError, ValueError, AttributeError, OSError):
                pass
            return result

        from .catalog import catalog,scenario
        reads = ConcurrentReads()
        overview_cache = None
        if platform=='symc':
            from tb.home_table_reuse import HomeTableReuse
            overview_cache = HomeTableReuse()
            server = original(item_scenario=scenario(platform,'single_product'), shared_reads=reads,
                              overview_cache=overview_cache, render=deliver)
        else:
            server = original(render=deliver)

        @server.tool(description="回读已返回的结果编号，无需重新取数。常规复盘按原结果提示直接传 review_view，同一视图只读一次，按 next_offset 续页。自定义 JSON 仍可用 key_path 和 fields。oversized_items 提示未返回的大项和路径。",
                     annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
        async def read_result(result_id: str, key_path: list[str] | None = None,
                              offset: int | None = None, limit: int | None = None,
                              fields: list[str] | None = None, review_view: str = "") -> dict:
            if review_view:
                if key_path or fields:
                    raise ToolError("复盘视图已固定路径和字段，请勿与 key_path 或 fields 混用。")
                return await asyncio.to_thread(saved.read_review, result_id, review_view, offset, limit)
            return await asyncio.to_thread(saved.read, result_id, key_path or [],
                                           0 if offset is None else offset,
                                           20 if limit is None else limit, fields or [])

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
            + ('天猫仅需销售变化时优先 task=sales，一次返回当日对前日和最近七日对前七日归因，缺失或非正值改用完整概况。'
               '天猫 task=item-traffic 加 item_id 联查单商品和来源首屏。两项均只接受新查询，不用于补齐完整概况。'
               if platform=='symc' else '') +
            '基础概况返回金额变化的访客、转化率、客单价三因素分解，周比较按日加总，缺失或非正值不分解。'
            '统一日期身份校验、七日基线/两周加权比较与JSON/Markdown证据；'
            '广告复盘固定计算渠道、官方类目、SOB、广告费率，保留分页和身份缺口。'
            '跨平台请同时发起独立调用，先展示已返回模块的范围和缺口；同店重叠日期的基础任务可复用正在执行的概况。'
            '基础任务可用resume_path显式复用已核验日期；refresh=true重新取完整窗口。'
            '续跑时可给 retry_missing 传 quality.missing_by_field 中的字段码列表，缺失日期整日重取一次，仍缺失则保留缺口。'
            '广告复盘按一级类目核验官方叶级销售。category_limit 控制每批新匹配商品数，先按商品 ID 批量核对，再逐条补查。未完成沿用 next_call 续跑。'
            '基础日报不自动采集商品、来源、订单、库存明细，不代替经营原因判断。'
            '完整复盘按需补取上述模块，大结果优先使用各结果提供的 review_view，只在有 next_offset 时续页。'),
            annotations=ToolAnnotations(read_only_hint=True,destructive_hint=False,open_world_hint=True))
        async def workflow(task:str,date:str,store:str,evidence_path:str='',resume_path:str='',refresh:bool=False,
                           category_evidence_path:str='',category_limit:int=20,retry_missing:list[str]|None=None,item_id:str='',ctx:Context=None)->str:
            try:
                if retry_missing:
                    if task=='ad-review' or not resume_path or refresh or evidence_path:
                        raise ValueError('指标补查只支持提供 resume_path 的基础日报或周报。')
                    check_missing_fields(platform,retry_missing)
                if item_id and task!='item-traffic':
                    raise ValueError('仅商品来源联查可传商品 ID。')
                if task in ('sales','item-traffic'):
                    window(platform,store,date,'weekly')
                    if platform!='symc' or any((resume_path,evidence_path,category_evidence_path,refresh)):
                        raise ValueError('仅支持天猫独立只读查询。')
                    if task=='item-traffic' and not (item_id.isascii() and item_id.isdigit()):
                        raise ValueError('需要数字商品 ID。')
                elif task=='ad-review':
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
            if item_id:argv+=['--item-id',item_id]
            if evidence_path:argv+=['--evidence',evidence_path]
            if resume_path:argv+=['--resume',resume_path]
            for field in dict.fromkeys(retry_missing or []):argv+=['--retry-missing',field]
            if refresh:argv+=['--refresh']
            if category_evidence_path:argv+=['--category-evidence',category_evidence_path]
            if task=='ad-review':argv+=['--category-limit',str(category_limit)]
            async def progress(step, message):
                if ctx is None:
                    return
                try:
                    await ctx.report_progress(step, 2, f'{platform} {task} · {message}')
                except (ValueError, OSError):
                    # Direct in-process calls can lack a notification channel.
                    pass

            async def overlap(command, timeout):
                dates = set(window(platform,store,date,task))
                candidates = []
                for other, pending in reads.predecessors(command, timeout=timeout):
                    if (len(other)!=9 or other[:4]!=tuple(command[:4]) or other[4] not in ('daily','weekly')
                            or other[8]!=store):
                        continue
                    covered = dates.intersection(window(platform,store,other[6],other[4]))
                    if covered:
                        candidates.append((covered,other,pending))

                async def join(other, pending):
                    if pending.done():
                        return pending.result()
                    return await reads.run(upstream.execute, list(other), timeout=timeout)

                selected = []
                for covered,other,pending in sorted(candidates,key=lambda x:-len(x[0])):
                    if dates.intersection(covered):
                        selected.append((other,pending))
                        dates -= covered
                if selected:
                    results = await asyncio.gather(*(join(*pair) for pair in selected))
                    for (other,_),(code,raw,error) in zip(selected,results):
                        if code:
                            return code, '', '关联取数失败，未重复请求。' + error
                        prior = json.loads(raw)
                        if (prior.get('platform'),prior.get('store_key'),prior.get('date'),
                            prior.get('workflow')) != (platform,store,other[6],other[4]):
                            raise ToolError('关联数据的店铺、日期或任务不符，已停止共享。')
                        if prior.get('status')=='ok':
                            command = [*command,'--resume',prior['evidence']['path']]
                return await upstream.execute(command,timeout=timeout)

            generation = overview_cache.generation if overview_cache is not None else None
            await progress(0, '已校验店铺参数和日期')
            if evidence_path:
                await progress(1, '正在校验本地证据并重算，无需等待数据桥')
                # Replay never enters the browser or changes process-wide configuration.
                from .runner import run
                try:
                    if task=='ad-review':
                        from .ad_runner import run_ads
                        result = await asyncio.to_thread(run_ads, store, date, evidence_path)
                    else:
                        result = await asyncio.to_thread(run, platform, store, date, task, evidence_path)
                except (ValueError, OSError, KeyError, TypeError) as error:
                    raise ToolError(str(error)) from error
                code,out,err = 0,json.dumps(result,ensure_ascii=False),''
            elif task in ('daily', 'weekly') and not (refresh or resume_path):
                if task == 'weekly':
                    await asyncio.sleep(0)
                if reads.active(argv,timeout=480):
                    await progress(1, '相同查询正在取数，等待共享结果')
                elif any(other[8]==store and other[4] in ('daily','weekly') and
                         set(window(platform,store,other[6],other[4])).intersection(window(platform,store,date,task))
                         for other,_ in reads.predecessors(argv,timeout=480) if len(other)==9):
                    await progress(1, '发现同店重叠日期，等待核验并补取其余日期')
                code,out,err = await reads.run(overlap, argv, timeout=480)
            elif task in ('sales','item-traffic','ad-review') and not (refresh or resume_path or category_evidence_path):
                await progress(1, '相同请求共享本次结果' if reads.active(argv,timeout=480)
                               else '开始只读查询，结果按模块独立返回')
                code,out,err = await reads.run(upstream.execute, argv, timeout=480)
            else:
                code,out,err = await upstream.execute(argv,timeout=480)
            if not code:
                if overview_cache is not None and not evidence_path and task in ('daily','weekly'):
                    from .evidence import read_document
                    try:
                        result = json.loads(out)
                        if result.get('status') == 'ok' and result.get('date') == date and result.get('workflow') == task:
                            evidence = result['evidence']
                            document = read_document(evidence['path'],platform,store)
                            if document['sha256'] == evidence['sha256']:
                                overview_cache.remember_workflow(store,document['payload'],generation)
                    except (ValueError, OSError, KeyError, TypeError, AttributeError):
                        pass  # No usable data to share. Keep the official report itself.
                await progress(2, '本模块已返回，请核对覆盖范围和指标缺口')
            return deliver('shopdate-cli '+platform+' workflow '+task,
                                    code,out,err,slug=platform+'-workflow-'+task)
        return server
    upstream.build=build
