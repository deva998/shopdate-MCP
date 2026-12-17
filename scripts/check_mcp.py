"""Standard MCP handshake plus help calls only; never invokes doctor or run."""
import asyncio
import json
import os
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]


async def check(review_brief_only=False):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    release=json.loads((ROOT/'release-info.json').read_text(encoding='utf-8'))
    manifest=json.loads((ROOT/'extension/manifest.json').read_text(encoding='utf-8'))
    results=[]
    for route in (('review-brief',) if review_brief_only else ('jd','symc','review-brief')):
        params=StdioServerParameters(command=sys.executable,
            args=['-B',str(ROOT/'shopdate.py'),route,'mcp'],cwd=str(ROOT),
            env={**os.environ,'PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'})
        async with stdio_client(params) as (reader,writer):
            async with ClientSession(reader,writer) as session:
                init=await session.initialize()
                assert init.server_info.version==release['package_version']
                tools=await session.list_tools()
                names=[x.name for x in tools.tools]
                if route=='review-brief':
                    assert set(names)=={'jd_review_brief','tmall_review_brief'}
                    assert all(tool.annotations and tool.annotations.read_only_hint for tool in tools.tools)
                    results.append({'route':route,'server':init.server_info.name,'tools':names,
                                    'mcp_version':init.server_info.version,'business_requests':0})
                    continue
                assert '不使用 Computer Use' in init.instructions
                assert {'doctor','commands','run','guide','workflow','workflow_catalog'}<=set(names)
                shengyijing={'shengyijing_item_metrics','shengyijing_article_sales'}
                assert shengyijing.intersection(names)==(shengyijing if route=='symc' else set())
                assert all(tool.annotations and tool.annotations.read_only_hint for tool in tools.tools
                           if tool.name in shengyijing)
                platforms=['jd'] if route=='jd' else ['sycm','alimama']
                for platform in platforms:
                    result=await session.call_tool('commands',{'platform':platform})
                    assert not result.is_error,(route,platform)
                result=await session.call_tool('guide',{})
                assert not result.is_error
                result=await session.call_tool('workflow_catalog',{})
                assert not result.is_error
                scenarios=json.loads(result.content[0].text)['modules']
                single_product=next(row for row in scenarios if row['id']=='single_product')
                guide=await session.call_tool('guide',{'topic':single_product['guide_topic']})
                assert not guide.is_error
                assert single_product['completion'] in guide.content[0].text
                product_help=await session.call_tool('commands',{
                    'platform':single_product['command_platform'],'command':single_product['commands'][0]})
                assert not product_help.is_error
                option='--product-id' if route=='jd' else '--track'
                assert option in product_help.content[0].text
                results.append({'route':route,'server':init.server_info.name,'tools':names,
                    'mcp_version':init.server_info.version,'bundled_extension_version':manifest['version'],
                    'help_platforms':platforms,'business_requests':0})
    print(json.dumps({'status':'passed','results':results},ensure_ascii=False,indent=2))


if __name__=='__main__':
    sys.dont_write_bytecode=True
    asyncio.run(check('--review-brief-only' in sys.argv[1:]))
