"""Explicit, identity-bounded overview reuse; no automatic cache search."""
from copy import deepcopy
from datetime import date
from .metrics import DEFINITIONS, numeric


def check_missing_fields(platform, fields):
    allowed={field for field,*_ in DEFINITIONS[platform]}
    if set(fields)-allowed:
        raise ValueError('补查指标必须来自该平台概况字段。')


def prepare_reuse(payload,platform,store,dates,refresh=False,retry_missing=()):
    if payload.get('platform')!=platform or payload.get('store_key')!=store:
        raise ValueError('续跑证据平台或店铺不符。')
    if not dates or sorted(set(dates))!=dates:
        raise ValueError('目标窗口日期必须连续、唯一且升序。')
    check_missing_fields(platform,retry_missing)
    if refresh and retry_missing:
        raise ValueError('全量刷新不能与缺失指标补查并用。')
    if refresh:
        return {'rows':[],'sources':[],'reused_dates':[],'pending_dates':list(dates)}
    rows=payload.get('rows',[]);sources=payload.get('sources',[])
    row_dates=[r.get('date') for r in rows];source_dates=[r.get('date') for r in sources]
    if len(set(row_dates))!=len(row_dates) or len(set(source_dates))!=len(source_dates):
        raise ValueError('续跑证据存在重复日期，禁止自动覆盖。')
    command='shop-overview' if platform=='jd' else 'home-table'
    by_source={s['date']:s for s in sources}
    for row in rows:
        day=row['date']
        if date.fromisoformat(day).isoformat()!=day or row.get('platform')!=platform or row.get('store_key')!=store:
            raise ValueError('续跑日期、平台或店铺不一致。')
        if day not in by_source or by_source[day].get('command')!=command:
            raise ValueError('续跑来源不是同口径店铺日概况。')
    verified=set(row_dates) if payload.get('identity_verified') is True else set(payload.get('verified_dates',[]))
    if not verified or not verified.issubset(set(row_dates)):
        raise ValueError('检查点未保存可核验的日期身份，禁止复用。')
    by_row={r['date']:r for r in rows}
    # Refresh a whole day, never splice fields from two acquisition times.
    selected=[day for day in dates if day in verified and all(
        numeric(by_row[day]['values'].get(field)) is not None for field in retry_missing)]
    return {'rows':[deepcopy(by_row[d]) for d in selected],
            'sources':[deepcopy(by_source[d]) for d in selected],
            'reused_dates':selected,'pending_dates':[d for d in dates if d not in selected]}


def merge_windows(seeds, platform, store, dates):
    """Only combine complete snapshots agreeing on every shared daily value."""
    by_date = {}
    for seed in seeds:
        if seed.get('identity_verified') is not True:
            raise ValueError('合并窗口需已完成身份核验的概况。')
        part = prepare_reuse(seed,platform,store,dates)
        for row,source in zip(part['rows'],part['sources']):
            day = row['date']
            if day in by_date and by_date[day][0]!=row:
                raise ValueError('同日概况发生变化，停止合并，请刷新。')
            by_date.setdefault(day,(row,source))
    return dict(platform=platform,store_key=store,identity_verified=True,
                rows=[r for r,_ in by_date.values()],sources=[s for _,s in by_date.values()],
                acquired_at=min((s.get('acquired_at') for s in seeds if s.get('acquired_at')),default=None))
