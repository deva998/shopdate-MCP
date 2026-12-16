"""Official leaf sales and exact-ID joins for the ad review workflow."""
from datetime import datetime, timezone
from .metrics import CN, numeric
from .ad_review import total,reconciled

RANK='/cc/item/view/top.json'
PRICE='/cc/item/price/info.json'


def scalar(value):
    return value.get('value') if isinstance(value,dict) else value


def identifier(value):
    value=scalar(value)
    return str(value) if type(value) in (int,str) and str(value).isdigit() and int(value)>0 else None


def valid_mapping(mapping):
    path=mapping.get('path')
    return bool(identifier(mapping.get('cateId')) and isinstance(path,list) and path
                and all(isinstance(name,str) and name.strip() for name in path))


def expand_sales(state, categories, provider, day, check, save, *, fetch_missing=True):
    """Preserve the macro tree in evidence. Use a complete official root-to-leaf
    projection for incomplete roots, never distribute a residual among leaves."""
    from tb.platforms.sycm.business_queries import paginate,page_data
    sales=state['raw']['sales']
    snapshots=sales.setdefault('leaf_reports',{})
    result=[]
    unresolved=[]
    for node in sales['categories']['data']:
        root=str(scalar(node['cateId']))
        branch=[r for r in categories if r['path'][0]==root]
        parent=branch[0]
        def incomplete(row):
            kids=row.get('children') or []
            if not kids:
                return row.get('isLeaf')!='Y'
            amounts=[{'sales':scalar(c.get('payAmt'))} for c in kids]
            return not reconciled(total(amounts,'sales'),scalar(row.get('payAmt'))) or any(incomplete(c) for c in kids)
        if not incomplete(node):
            result.extend(branch)
            continue
        if root not in snapshots:
            if not fetch_missing:
                unresolved.append(root)
                result.extend(branch)
                continue
            def fetch(page):
                response=provider.leaf_page(day,root,page)
                check()
                return response
            snapshot=paginate(fetch,'cateId',20)
            if not snapshot['complete']:
                raise ValueError('叶类目分页不完整，停止合并：'+root+' '+snapshot['stop_reason'])
            snapshots[root]=dict(day=day,root=root,pages=snapshot['raw_pages'])
            save(state)
        snap=snapshots[root]
        if (snap['day'],snap['root'])!=(day,root):
            raise ValueError('叶类目统计日期或一级类目冲突')
        leaves=[]
        counts=set()
        for response in snap['pages']:
            rows,count=page_data(response)
            counts.add(count)
            for row in rows:
                code=identifier(row.get('cateId'))
                name=row.get('cateName')
                if not code or not isinstance(name,str) or not name or code==root:
                    raise ValueError('销售叶类目编号或名称异常')
                leaves.append(dict(id=code,path=[root,code],names=[parent['names'][0],name],
                                   sales=numeric(row.get('payAmt')),source='sales-category-leaf'))
        if counts!={len(leaves)} or len(set(x['id'] for x in leaves))!=len(leaves):
            raise ValueError('销售叶类目数量或唯一性异常')
        if not leaves and parent['sales']==0 and all(c['sales']==0 for c in branch):
            # The official list is empty and every observed amount is zero.
            # Keep the root control without inventing a leaf or assigning sales.
            result.append(dict(parent,empty_leaf_set=True))
        elif leaves and reconciled(total(leaves,'sales'),parent['sales']):
            result.extend([parent,*leaves])
        else:
            unresolved.append(root)
            result.extend(branch)
    if len(set(x['id'] for x in result))!=len(result):
        raise ValueError('官方销售叶类目跨一级类目重复')
    state['unresolved_leaf_roots']=unresolved
    return result


def rank_candidates(response,day,pending,catalog):
    if response.get('code')!=0 or not isinstance(response.get('data',{}).get('data'),list):
        raise ValueError('商品排行响应异常')
    candidates={}
    for row in response['data']['data']:
        iid=identifier(row.get('itemId'))
        if iid not in pending:
            continue
        item=row.get('item') or {}
        stamp=scalar(row.get('statDate'))
        if numeric(stamp) is None or datetime.fromtimestamp(numeric(stamp)/1000,CN).date().isoformat()!=day:
            raise ValueError('商品排行日期不符')
        cid=identifier(row.get('cateId'))
        root=identifier(row.get('cateLevel1Id'))
        if (iid!=identifier(item.get('itemId')) or not cid or cid!=identifier(item.get('categoryId'))
                or not root or not scalar(row.get('sellerId')) or scalar(row['sellerId'])!=item.get('userId')):
            continue
        category=catalog.get(cid)
        if not category or category['path'][0]!=root or len(category['path'])<2:
            continue
        path=category['names'][:]
        mid=identifier(row.get('cateLevel2Id'))
        if mid and mid!=cid:
            parent=catalog.get(mid)
            if not parent or parent['path'][0]!=root:
                continue
            path=[path[0],parent['names'][-1],path[-1]]
        if iid in candidates:
            raise ValueError('商品排行出现重复商品ID')
        candidates[iid]=dict(cateId=cid,path=path,observed_at=datetime.now(timezone.utc).isoformat(),
                             source=RANK,reused=False,day=day,root=root)
    return candidates


def map_ranked(state,provider,day,targets,catalog,check,save,limit):
    scan=state.setdefault('rank_scan',{'page':1,'low_yield':0})
    pool=scan.setdefault('candidates',{})
    remaining=set(targets)-pool.keys()
    start=scan['page']
    # Stop when three consecutive pages yield fewer than two new exact matches.
    while (len(targets)-len(remaining)<limit and scan['page']-start<30
           and len(remaining)>=5 and scan['low_yield']<3 and scan['page']<=100):
        response=provider.ranked_items(day,scan['page'])
        check()
        hits=rank_candidates(response,day,remaining,catalog)
        for match in hits.values():
            match['page']=scan['page']
        pool.update(hits)
        remaining.difference_update(hits)
        scan['low_yield']=scan['low_yield']+1 if len(hits)<2 else 0
        if len(response['data']['data'])<20:
            scan['low_yield']=3
        scan['page']+=1
        save(state)
    selected=[iid for iid in targets if iid in pool][:limit]
    state['mappings'].update({iid:pool.pop(iid) for iid in selected})
    if selected:save(state)
    return len(selected)
