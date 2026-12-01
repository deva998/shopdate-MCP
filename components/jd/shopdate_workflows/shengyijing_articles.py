"""Download the original 生意经 SKU export and aggregate by ARTICLE."""

import base64
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import io
from pathlib import Path
import re
from urllib.parse import urljoin
from uuid import uuid4

from .shengyijing import BEIJING, LAUNCH, ORIGIN, MetricsPage, verify_store


FIELDS = ('销售额', '销售量', '退款额', '退货量')
EXPORT_ROOT = Path(__file__).resolve().parents[3] / '.local' / 'shengyijing-exports'


def summarize_export(raw: bytes, day: str, article: str, limit: int) -> dict:
    try:
        text = raw.decode('utf-8-sig')
    except UnicodeDecodeError:
        text = raw.decode('gb18030')
    reader = csv.DictReader(io.StringIO(text, newline=''))
    headers = reader.fieldnames or []
    if not {'SKU编码', '日期', *FIELDS}.issubset(headers) or len(headers) != len(set(headers)):
        raise ValueError('生意经按商家编码导出缺少必需字段或字段重复。')

    totals = {}
    rows = unmapped_rows = 0
    for rows, row in enumerate(reader, start=1):
        if None in row or None in row.values():
            raise ValueError(f'生意经导出第 {reader.line_num} 行的列数异常。')
        if row['日期'].strip() not in (day, f'{day}-{day}'):
            raise ValueError(f'生意经导出第 {reader.line_num} 行的日期与查询日期不一致。')
        code = row['SKU编码'].strip()
        wrapped = re.fullmatch(r'="(.*)"', code)
        if wrapped:
            code = wrapped[1].strip()
        if len(code) < 10:
            unmapped_rows += 1
            continue
        key = code[:10]
        amounts = totals.setdefault(key, dict.fromkeys(FIELDS, Decimal(0)))
        for field in FIELDS:
            try:
                value = Decimal(row[field].strip().replace(',', ''))
                if not value.is_finite():
                    raise InvalidOperation
            except InvalidOperation as error:
                raise ValueError(f'生意经导出第 {reader.line_num} 行的「{field}」不是有效数字。') from error
            amounts[field] += value

    keys = sorted(totals, key=lambda key: (-totals[key]['销售额'], key))
    ranks = {key: rank for rank, key in enumerate(keys, start=1)}
    selected = ([article] if article in totals else []) if article else keys[:limit]
    return {
        'coverage': 'partial' if unmapped_rows else 'complete',
        'rows': rows,
        'unmapped_rows': unmapped_rows,
        'article_count': len(keys),
        'sort_by': '销售额',
        'matched_article': article in totals if article else None,
        'articles': [{'ARTICLE': key, **totals[key], 'rank': ranks[key]} for key in selected],
    }


def verified_export_url(html: str, store: str, day: str) -> str:
    page = MetricsPage(html)
    verify_store(page, ' '.join(''.join(page.text).split()), store)
    expected = f'{ORIGIN}/download.php?type=baobeiskuouteridtrans&dd={day}'
    if expected not in {urljoin(LAUNCH, link) for link in page.links}:
        raise ValueError('生意经宝贝指标总览未提供今天的「按商家编码」导出链接。')
    return expected


def export_url_for_date(html: str, store: str, today: date, target: date) -> str:
    url = verified_export_url(html, store, today.strftime('%Y%m%d'))
    return f"{url.rsplit('=', 1)[0]}={target:%Y%m%d}"


def read_article_sales(store: str, article: str, limit: int, report_date: str = '') -> dict:
    from tb.core.bridge import BridgeServer, version_tuple
    from tb.platforms.sycm.platform import SYCM

    store, article = store.strip(), article.strip()
    if not store:
        raise ValueError('请填写页面右上角「切换」前的完整店铺显示名。')
    if article and len(article) != 10:
        raise ValueError('ARTICLE 必须为 SKU 编码的前 10 位。')
    if not 1 <= limit <= 100:
        raise ValueError('排行榜条数必须在 1 至 100 之间。')
    today = datetime.now(BEIJING).date()
    if report_date and not re.fullmatch(r'\d{4}-\d{2}-\d{2}', report_date):
        raise ValueError('查询日期格式为 YYYY-MM-DD。')
    target = date.fromisoformat(report_date) if report_date else today
    if target > today:
        raise ValueError('查询日期不得晚于北京时间今天。')
    day = target.strftime('%Y%m%d')
    bridge = BridgeServer(SYCM)

    def read(url: str, field: str):
        response = bridge.submit({'launch': LAUNCH, 'url': url, 'method': 'GET'}, timeout=55)
        if response.get('error'):
            version = bridge.extension_version or '未知'
            if '插件拒绝' in response['error'] and version_tuple(version) < (0, 9, 69):
                raise ValueError(f'当前应答的数据桥为 {version}，请在 Chrome 重新加载 0.9.69 或以上版本。')
            raise ValueError(response['error'])
        if response.get('status') != 200 or response.get('landed') != url or not isinstance(response.get(field), str):
            raise ValueError('生意经导出响应与请求不符。')
        return response[field]

    try:
        bridge.start()
        url = export_url_for_date(read(LAUNCH, 'text'), store, today, target)
        raw = base64.b64decode(read(url, 'export_base64'), validate=True)
        fetched_at = datetime.now(BEIJING)
        verified_export_url(read(LAUNCH, 'text'), store, today.strftime('%Y%m%d'))
    finally:
        bridge.stop()
    if datetime.now(BEIJING).date() != today:
        raise ValueError('查询期间跨过北京时间午夜，请重新查询。')

    result = summarize_export(raw, day, article, limit)
    EXPORT_ROOT.mkdir(parents=True, exist_ok=True)
    export_path = EXPORT_ROOT / f'SYJ_{day}_按商家编码_{uuid4().hex[:12]}.csv'
    with export_path.open('xb') as output:
        output.write(raw)
    return {
        'source': '生意经 / 宝贝分析 / 宝贝指标总览 / 下载SKU销量 / 按商家编码',
        'source_url': url, 'store': store, 'date': target.isoformat(),
        'fetched_at': fetched_at.isoformat(timespec='seconds'), 'export_path': str(export_path), **result,
    }
