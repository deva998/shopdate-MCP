"""Coordinate sources and calculation; no import of either platform's tb package."""
from datetime import datetime, timezone
from functools import lru_cache
import math
from pathlib import Path
import time
from uuid import uuid4
from .evidence import read_evidence, save_json, read_document
from .metrics import DEFINITIONS,analyze,window

ROOT=Path(__file__).resolve().parents[1]


@lru_cache(maxsize=1)
def calculator():
    from importlib.util import module_from_spec, spec_from_file_location
    path = Path(__file__).resolve().parents[3]/'skills/shopdate-analysis/scripts/calc_metrics.py'
    spec = spec_from_file_location('shopdate_calc_metrics',path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._full_lmdi_report


def attribution(report):
    from .metrics import JD_AMOUNT, JD_UV, JD_BUYERS
    metrics = {m['field']:m for m in report['metrics']}
    fields = (JD_AMOUNT, JD_UV, JD_BUYERS) if report['platform']=='jd' else ('payAmt','uv','payByrCnt')
    label = '当日对前日'
    if report['workflow']=='weekly':
        label = '最近七日对前七日，访客与买家按日加总，跨日未去重'
        sources = [metrics[fields[0]], metrics['daily_weighted_cvr']['denominator'],
                   metrics['daily_weighted_cvr']['numerator']]
    else:
        sources = [metrics[field] for field in fields]
    values = [m[k] for k in ('value','previous') for m in sources]
    if any(v is None or not math.isfinite(v) or v<=0 for v in values):
        return dict(status='unavailable',label=label,error='两期金额、访客和买家须齐全且为正值')
    g,u,b,g0,u0,b0 = values
    try:
        return calculator()(label,g,u,b,None,None,g0,u0,b0,None,None)
    except (ImportError, OSError, ArithmeticError, ValueError) as exc:
        return dict(status='unavailable',label=label,error=str(exc))


def markdown(report):
    lines=['# shopdate 基础'+('日报' if report['workflow']=='daily' else '周报'),'',
        f"平台：{report['platform']}；店铺：{report['store_key']}；目标日：{report['date']}",
        '范围：仅概况。商品、来源和经营原因由助手按需下钻。',
        '本期：'+'—'.join(report['current_period'])+'；对比：'+'—'.join(report['previous_period']), '']
    daily=report['workflow']=='daily'
    lines+=['| 指标 | 本期/当日 | 上期/前日 | 变化 |'+(' 七日中位数 | 较中位数 |' if daily else ''),
            '|---|---:|---:|---:|'+('---:|---:|' if daily else '')]
    def fmt(v,unit):
        if v is None:return '缺失/不可计算'
        return f'{v:.2%}' if unit=='fraction' else f'{v:,.2f}'
    for metric in report['metrics']:
        line='| '+metric['name']+' | '+fmt(metric['value'],metric['unit'])+\
            ' | '+fmt(metric['previous'],metric['unit'])+' | '+fmt(metric['relative_change'],'fraction')+' |'
        if daily:
            line+=' '+fmt(metric['median7'],metric['unit'])+' | '+fmt(metric['vs_median7'],'fraction')+' |'
        lines.append(line)
    lines+=['','口径：',*['- '+m['name']+'：'+m['definition'] for m in report['metrics']],
            '',*['- '+x for x in report['limitations']],
            '',f"证据：{report['evidence']['path']}",f"状态：{report['status']}（仅声明的基础概况范围）"]
    if report['quality']['missing_by_field']:
        names = {field:name for field,name,_,_ in DEFINITIONS[report['platform']]}
        lines+=['','## 指标缺口（不补零）']
        for field, days in report['quality']['missing_by_field'].items():
            lines.append(f"- {names.get(field,field)} · {field} · " + '、'.join(days))
    if report.get('attribution'):
        a = report['attribution']
        lines += ['', '## 金额变化分解（元）', a['label'], '仅作数学分解，经营原因需另行核实。']
        if 'contributions' in a:
            lines += [f"- {name} {item['amount']:+,.2f}" for name,item in a['contributions'].items()]
        else:
            lines.append(a['error'])
    if report.get('signals'):
        lines+=['','观测信号：',*['- '+s['observation'] for s in report['signals']],
            '', '助手按需下钻清单：',*['- '+r['purpose']+'；候选命令：'+', '.join(r['commands']) for r in report.get('drilldown_requests',[])]]
    return '\n'.join(lines)+'\n'


def run(platform,store,day,task,evidence_path=None,output_root=None,resume_path=None,refresh=False,retry_missing=()):
    started=time.perf_counter()
    window(platform,store,day,task)  # Reject wrong platform/shop/date before network or files.
    if retry_missing and (not resume_path or refresh or evidence_path):
        raise ValueError('补查缺失指标须提供续跑证据，不能与全量刷新或重放并用。')
    if evidence_path and (resume_path or refresh):
        raise ValueError('--evidence重放不能与--resume/--refresh混用。')
    base=Path(output_root).resolve() if output_root else ROOT/'data'/'workflows'
    folder=base/platform/store.replace(':','_')/day/task/(datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')+'-'+uuid4().hex[:8])
    folder.mkdir(parents=True,exist_ok=True)
    collection_tick=time.perf_counter()
    mode='replay' if evidence_path else 'refresh' if refresh else 'resume' if resume_path else 'fresh'
    if not evidence_path:
        evidence_path=folder/'evidence.json'
        # The CLI/MCP command itself is an isolated worker process. Do not spawn
        # grandchildren that could survive MCP cancellation of that process.
        from .source import collect
        try:
            paths=resume_path if isinstance(resume_path,list) else [resume_path] if resume_path else []
            seed=read_evidence(paths[0],platform,store) if paths else None
            if len(paths)>1:
                from .reuse import merge_windows
                seed=merge_windows([seed]+[read_evidence(p,platform,store) for p in paths[1:]],
                                   platform,store,window(platform,store,day,task))
            collect(platform,store,window(platform,store,day,task),evidence_path,seed=seed,refresh=refresh,retry_missing=retry_missing)
        except Exception as error:
            failure={'status':'failed','platform':platform,'store_key':store,'date':day,
                     'task':task,'error':str(error),'checkpoint':str(evidence_path),
                     'note':'未完成证据不可作为完整分析结果，未启动自动重试。'}
            save_json(folder/'failure.json',failure)
            raise RuntimeError(f"取数失败；诊断保存在 {folder/'failure.json'}：{error}") from error
    evidence_path=Path(evidence_path).resolve()
    document=read_document(evidence_path,platform,store)
    payload=document['payload']
    if payload.get('identity_verified') is not True:
        raise ValueError('证据未通过身份核验，禁止作为完整报告证据。')
    collection_ms=round((time.perf_counter()-collection_tick)*1000)
    calculation_tick=time.perf_counter()
    report=analyze(platform,store,day,task,payload['rows'])
    report['attribution']=attribution(report)
    report['collection']={'mode':mode,'retry_missing':list(retry_missing),'acquired_at':payload.get('acquired_at'),
        'overview_request_count':payload.get('overview_request_count') if mode!='replay' else 0,
        'reused_dates':payload.get('reused_dates',[]),'fresh_dates':payload.get('fresh_dates',[]),
        'cached_source_acquired_at':payload.get('cached_source_acquired_at'),
        'note':'概况请求数不含身份检查与辅助接口；复用日期保留原始来源时间，不代表全窗口刷新。'}
    report['evidence']={'path':str(evidence_path),'sha256':document['sha256']}
    if mode=='replay':
        report['collection'].update(reused_dates=[row['date'] for row in payload['rows']],fresh_dates=[])
    report['auxiliary']={'grow_factor':payload.get('grow_factor',{'status':'not_requested'})}
    report['timings']={'collection_ms':collection_ms,
        'calculation_ms':round((time.perf_counter()-calculation_tick)*1000),
        'total_ms':round((time.perf_counter()-started)*1000)}
    report['report_path']=str(folder/'report.json');report['markdown_path']=str(folder/'report.md')
    save_tick=time.perf_counter()
    save_json(folder/'report.json',report)
    (folder/'report.md').write_text(markdown(report),encoding='utf-8')
    report['timings']['save_ms']=round((time.perf_counter()-save_tick)*1000)
    report['timings']['total_ms']=round((time.perf_counter()-started)*1000)
    save_json(folder/'report.json',report)
    return {key:report[key] for key in ('status','platform','store_key','workflow','date',
        'coverage','quality','attribution','collection','signals','drilldown_requests','timings','report_path','markdown_path','evidence')}
