"""Read 生意经 single-item metrics through the shopdate extension."""

from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import re
from urllib.parse import parse_qs, urlencode, urlsplit


ORIGIN = 'https://f0.shengejing.com'
LAUNCH = ORIGIN + '/index.php?tab=12'
BEIJING = timezone(timedelta(hours=8))


def item_url(item_id: str, start_date: str, end_date: str, *, today: date) -> str:
    if not re.fullmatch(r'[1-9][0-9]{0,19}', item_id):
        raise ValueError('商品 ID 必须为数字。')
    params = dict(tab='12', func='bbtrans', iid=item_id, dd=today.strftime('%Y%m%d'),
                  ds='today', someday='', somedayrange1='', somedayrange2='', ddrange1='')
    if start_date or end_date:
        if not start_date:
            raise ValueError('请同时提供起始日期。')
        if any(not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day) for day in (start_date, end_date or start_date)):
            raise ValueError('日期格式为 YYYY-MM-DD。')
        start = date.fromisoformat(start_date)
        end = date.fromisoformat(end_date or start_date)
        if not start <= end <= today or (end - start).days >= 366:
            raise ValueError('日期须按起止顺序、不得晚于今天，跨度最多一年。')
        if (start, end) != (today, today):
            first, last = start.strftime('%Y%m%d'), end.strftime('%Y%m%d')
            params.update(dd=f'{first}-{last}', ds='', somedayrange1=start.isoformat(),
                          somedayrange2=end.isoformat(), ddrange1=first)
    return ORIGIN + '/index.php?' + urlencode(params)


class MetricsPage(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.tables = []
        self.stack = []
        self.text = []
        self.dates = {}
        self.links = []
        self.hidden = None
        self.feed(html)
        self.close()

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ('script', 'style'):
            self.hidden = tag
        if tag == 'input' and attrs.get('name') in ('somedayrange1', 'somedayrange2'):
            self.dates.setdefault(attrs['name'], set()).add(attrs.get('value', '').strip())
        if tag == 'a' and attrs.get('href'):
            self.links.append(attrs['href'])
        if tag == 'table':
            rows = []
            self.tables.append(rows)
            self.stack.append((rows, [], []))
        if self.stack:
            rows, row, cell = self.stack[-1]
            if tag == 'tr':
                row.clear()
            if tag in ('td', 'th'):
                cell.clear()

    def handle_data(self, data):
        if not self.hidden:
            self.text.append(data)
            if self.stack:
                self.stack[-1][2].append(data)

    def handle_endtag(self, tag):
        if tag == self.hidden:
            self.hidden = None
        if self.stack:
            rows, row, cell = self.stack[-1]
            if tag in ('td', 'th'):
                row.append(' '.join(''.join(cell).split()))
                cell.clear()
            if tag == 'tr' and row:
                rows.append(tuple(row))
            if tag == 'table':
                self.stack.pop()


def metric_table(tables, label, columns, aliases):
    candidates = []
    for rows in tables:
        values = {}
        has_header = False
        for row in rows:
            if len(row) != len(columns) + 1:
                continue
            key, *cells = row
            if tuple(cells) == columns:
                has_header = True
                continue
            key = aliases.get(key.strip(' ├└─│┌┬┐'))
            if key and has_header:
                if key in values:
                    raise ValueError(f'{label}表有重复行。')
                values[key] = dict(zip(columns, (value if value not in ('', '-', '--', '—') else None for value in cells)))
        if values.keys() == set(aliases.values()):
            candidates.append(values)
    if len(candidates) != 1:
        raise ValueError(f'无法唯一识别生意经「{label}」指标表，请核对详情页或登录状态。')
    return candidates[0]


def verify_store(page: MetricsPage, text: str, expected_store: str) -> None:
    if '手机扫码登录' in text or '安全验证' in text:
        raise ValueError('生意经需要登录或安全验证，请在官方页面处理。')
    stores = {match[1].strip() for table in page.tables for row in table for cell in row
              if (match := re.match(r'^([^()（）|]+)[(（]\s*切换\s*[)）]\s*\|', cell))}
    if stores != {expected_store}:
        raise ValueError('生意经页面店铺与预期店铺不一致或无法核实。')


def parse_item_page(html: str, url: str, expected_store: str) -> dict:
    page = MetricsPage(html)
    text = ' '.join(''.join(page.text).split())
    verify_store(page, text, expected_store)
    query = parse_qs(urlsplit(url).query)
    today_heading = re.search(r'指标分析\s*[(（]\s*今天\s*[)）]', text)
    if query.get('ds') == ['today']:
        if not today_heading:
            raise ValueError('生意经页面日期与请求的今天不一致。')
    else:
        if today_heading:
            raise ValueError('生意经仍显示今天，无法核实起止日期。')
        for field in ('somedayrange1', 'somedayrange2'):
            if page.dates.get(field) != set(query[field]):
                raise ValueError('生意经页面起止日期无法核实。')

    sales_columns = ('销售额', '销量', '订单数')
    return {
        '销售': metric_table(page.tables, '销售', sales_columns, {'全部': '全部', 'PC': 'PC', '无线': '无线'}),
        '退款退货': metric_table(page.tables, '退款退货', ('退款额', '退款率', '退货量', '退货率'),
                                   {'全部': '全部', '发货前': '发货前', '发货后': '发货后'}),
        '老客': metric_table(page.tables, '老客', sales_columns,
                             {'老客-近半年': '近半年', '老客-近一年': '近一年'}),
    }


def read_item(item_id: str, store: str, start_date: str, end_date: str) -> dict:
    from tb.core.bridge import BridgeServer, version_tuple
    from tb.platforms.sycm.platform import SYCM

    if not store.strip():
        raise ValueError('请填写页面右上角「切换」前的完整店铺显示名。')
    now = datetime.now(BEIJING)
    url = item_url(item_id, start_date, end_date, today=now.date())
    bridge = BridgeServer(SYCM)
    try:
        bridge.start()
        response = bridge.submit({'launch': LAUNCH, 'url': url, 'method': 'GET'}, timeout=40)
    finally:
        bridge.stop()
    if response.get('error'):
        if '插件拒绝' in response['error']:
            loaded_version = bridge.extension_version or '未知'
            if version_tuple(loaded_version) < (0, 9, 69):
                raise ValueError(f'当前应答的数据桥为 {loaded_version}，请在 Chrome 重新加载 0.9.69 或以上版本。')
        raise ValueError(response['error'])
    if response.get('status') != 200 or response.get('landed') != url or not isinstance(response.get('text'), str):
        raise ValueError('未收到与商品及日期对应的生意经详情页。')
    metrics = parse_item_page(response['text'], url, store.strip())
    end = end_date or start_date or now.date().isoformat()
    fetched_at = datetime.now(BEIJING)
    if end == now.date().isoformat() and fetched_at.date() != now.date():
        raise ValueError('查询期间跨过北京时间午夜，请重新查询。')
    return {
        'source': '生意经 / 宝贝分析 / 单款宝贝指标 / 指标分析',
        'source_url': url,
        'item_id': item_id,
        'store': store.strip(),
        'start_date': start_date or end,
        'end_date': end,
        'includes_today': end == now.date().isoformat(),
        'fetched_at': fetched_at.isoformat(timespec='seconds'),
        'returning_customer_update': '隔日更新',
        **metrics,
    }
