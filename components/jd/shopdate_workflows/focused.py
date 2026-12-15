"""Read-only SYCM views with their own evidence, never a full overview seed."""
from datetime import datetime
from uuid import uuid4
import sys
from .metrics import CN, CORE, analyze, numeric, window
from .source import ROOT, current_symc, verify_symc_identity
from .runner import attribution
from .evidence import write_evidence


def sales_rows(series, anchor, store, day):
    dates = window('symc',store,day,'weekly')
    stamps = series.get('statDate')
    fields = CORE['symc']
    if not isinstance(stamps,list) or any(not isinstance(series.get(k),list)
            or len(series[k])!=len(stamps) for k in [*fields,'userId']):
        raise ValueError('趋势字段长度不一致，改用完整概况。')
    owner = anchor.get('userId')
    if type(owner) not in (int,str) or not str(owner).isdigit() or int(owner)<=0:
        raise ValueError('日概况缺少店铺标识。')
    rows = []
    for i,stamp in enumerate(stamps):
        if type(stamp)!=int or stamp%86400000!=57600000:
            raise ValueError('趋势时间不是北京时间零点。')
        date = datetime.fromtimestamp(stamp/1000,CN).date().isoformat()
        if date not in dates:
            continue
        if str(series['userId'][i])!=str(owner):
            raise ValueError('趋势和日概况的店铺标识不一致。')
        values = {k:numeric(series[k][i]) for k in fields}
        # The trend endpoint sometimes encodes null as 0. Never infer which.
        if any(v is None or v<=0 for v in values.values()):
            raise ValueError('趋势核心指标缺失或非正，须改用完整概况核验。')
        if date==day and any(v!=numeric(anchor.get(k)) for k,v in values.items()):
            raise ValueError('目标日趋势与日概况不一致，已停止归因。')
        rows.append(dict(platform='symc',store_key=store,date=date,values=values))
    if [r['date'] for r in rows]!=dates:
        raise ValueError('趋势日期缺失、重复或错序。')
    return rows


def focused(store, day, task, item_id):
    window('symc',store,day,'weekly')
    if task not in ('sales','item-traffic') or (task=='sales' and item_id) or (
            task=='item-traffic' and not (item_id.isascii() and item_id.isdigit())):
        raise ValueError('商品来源联查须指定数字商品 ID，销售归因不接受商品 ID。')
    sys.path.insert(0,str(ROOT.parent/'ali'))
    from tb.platforms.sycm import cli
    from tb.core import transport
    result = dict(platform='symc',store_key=store,date=day,workflow=task)
    try:
        cookies = cli.load_taobao_cookies()
        server = getattr(cookies.client,'_bridge_server',None)
        if server is None:
            raise ValueError('需要已连接的账号数据桥。')
        def check():
            verify_symc_identity(current_symc(server),store)
        check()
        if task=='sales':
            from .source import symc_rows
            table = cli.fetch_home_table(day,day,cookies=cookies)
            check()
            if list(table)!=[day]:
                raise ValueError('日概况日期不符。')
            anchor = symc_rows(table,store)[0]['values']
            response = cli._fetch_order_portal('/portal/coreIndex/new/trend/v3.json',
                                                date_value=day,cookies=cookies)
            check()
            series = cli._content_data_or_error(response).get('self') or {}
            rows = sales_rows(series,anchor,store,day)
            payload = dict(sales_rows=rows,anchor=table,commands=['home-table','home-trend'])
            result.update(status='ok',scope='仅销售核心六指标，非完整概况，不含推广、退款和增长因子')
            for kind,n in [('daily',7),('weekly',14)]:
                report = analyze('symc',store,day,kind,rows[-n:])
                result[kind] = dict(current_period=report['current_period'],
                                    previous_period=report['previous_period'],attribution=attribution(report))
            result['current'] = rows[-1]['values']
        else:
            from tb.platforms.sycm.item import fetch_item_preset
            raw = cli.fetch_preset('item-list',start_date=day,end_date=day,
                                   extra={'keyword':item_id},cookies=cookies)
            check()
            items = [r for r in raw['data']['data'] if str(cli._value_of(r.get('itemId')))==item_id]
            if len(items)!=1:
                raise ValueError('商品查询未唯一匹配目标 ID，停止联查。')
            flow = fetch_item_preset('item-flow-source',item_id=item_id,start_date=day,end_date=day,
                                     page_no=1,page_size=20,cookies=cookies)
            check()
            tree = flow.get('data')
            if not isinstance(tree,list):
                raise ValueError('来源树结构异常。')
            payload = dict(raw_item=items[0],traffic=flow,commands=['item-list','item-flow-source'])
            result.update(status='partial',item_id=item_id,scope='单商品和来源树首屏，不声明全量',
                          root_count=len(tree),item={k:cli._value_of(items[0].get(k))
                          for k in ('payAmt','itmUv','payByrCnt','payRate')})
    finally:
        if cli._CLIENT is not None:
            transport.release(cli._CLIENT)
            cli._CLIENT=None
    path = ROOT/'data'/'workflows'/'symc'/store.replace(':','_')/day/task/uuid4().hex/'evidence.json'
    doc = write_evidence(path,dict(**result,**payload,identity_verified=True,
                                   acquired_at=datetime.now(CN).isoformat()))
    result['evidence'] = dict(path=str(path),sha256=doc['sha256'])
    return result
