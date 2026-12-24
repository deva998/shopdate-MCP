const {test} = require('node:test');
const assert = require('node:assert/strict');
const vm = require('node:vm');
const fs = require('node:fs');
const path = require('node:path');

const source = fs.readFileSync(path.join(__dirname, '../extension/background.js'), 'utf8');
const worker = source.slice(source.indexOf('async function silentWorkerFetch'), source.indexOf('async function runInPage(job)'));
const dispatcher = source.slice(source.indexOf('async function runInPageInner'), source.indexOf('\nasync function ', source.indexOf('async function runInPageInner') + 1));
const launch = 'https://sycm.taobao.com/';
const request = {launch, url: launch + 'test.json', method: 'GET'};

test('Shengyijing permits only the registered overview, item and merchant code export reads', () => {
  const guards = source.slice(source.indexOf('const TOKENS'), source.indexOf('function sycmMtopReadAllowed'));
  const context = vm.createContext({URL});
  vm.runInContext(guards, context);
  const origin = 'https://f0.shengejing.com';
  const launch = origin + '/index.php?tab=12';
  const url = origin + '/download.php?type=baobeiskuouteridtrans&dd=20261130';
  const item = launch + '&func=bbtrans&iid=123&dd=20261201&ds=today&someday=&somedayrange1=&somedayrange2=&ddrange1=';
  const job = {id: 'fixture', launch, url, method: 'GET'};
  for (const target of [launch, item, url]) assert.equal(context.allowed({...job, url: target}), true);
  for (const changes of [
    {method: 'POST'}, {cookie: 'a'}, {body: ''}, {url: item.replace('bbtrans', 'edit')},
    {url: url + '&iid=1'}, {url: url.replace('baobeiskuouteridtrans', 'baobeiskutrans')},
    {url: url.replace(origin, 'https://example.com')},
  ]) assert.equal(context.allowed({...job, ...changes}), false);
});

test('popup renders and refreshes only the supported Alibaba account scope', async () => {
  const html = fs.readFileSync(path.join(__dirname, '../extension/popup.html'), 'utf8');
  assert.match(html, /<details id="usage">/);
  assert.ok(html.indexOf('id="accounts"') < html.indexOf('id="accounts-check"'));
  assert.ok(html.indexOf('id="accounts-check"') < html.indexOf('id="usage"'));
  const popup = fs.readFileSync(path.join(__dirname, '../extension/popup.js'), 'utf8');
  const scopeSetup = popup.slice(popup.indexOf('// ---- 账号切换 ----'), popup.indexOf('const accMsg'));
  const render = popup.slice(popup.indexOf('async function renderAccounts()'), popup.indexOf("document.getElementById('accounts-check').addEventListener"));
  const requested = [];
  const shops = {
    taobao: {label: '淘宝/天猫', loggedIn: false},
    '1688': {label: '1688', loggedIn: false},
  };
  const node = () => ({children: [], append(...children) {this.children.push(...children);},
    set textContent(value) {this.children = []; this.text = value;}});
  const accounts = node();
  const context = vm.createContext({
    document: {createElement: node, getElementById: id => id === 'accounts' ? accounts : node()},
    askBg: async () => ({ok: {current: shops, scopes: {taobao: [], '1688': []}}}),
    loginStates: {taobao: {state: 'offline'}},
    checking: false, renderBridgeStatus() {}, renderJD: async () => {},
    accMsg: message => assert.fail(message),
    loadLoginState: (scope, force) => requested.push({scope, force}),
    accountState: state => state || {state: 'offline'}, statusDot: node,
    button: text => ({text}),
  });
  vm.runInContext(scopeSetup + render, context);
  await context.renderAccounts();
  assert.deepEqual(accounts.children.map(section => section.children[0].text), ['淘宝/天猫账号']);
  assert.equal(accounts.children[0].children.at(-1).children[0].text, '去登录');
  assert.equal(accounts.children[0].children.at(-1).children[1].text, '打开生参');
  shops.taobao = {label: '淘宝/天猫', loggedIn: true, uid: '123', nick: '测试店铺'};
  await context.renderAccounts();
  assert.equal(accounts.children[0].children.at(-2).children[0].text, '添加账号');
  await context.checkAccounts();
  assert.ok(requested.some(entry => entry.scope === 'taobao' && entry.force));
  assert.ok(requested.every(entry => entry.scope === 'taobao'));
});

function fixture(response) {
  const calls = {background: 0, page: 0, rulesRemoved: 0};
  const context = vm.createContext({
    URL, Date, AbortSignal, silentRuleSeq: 19000,
    SITES: {[launch]: {}}, hostOf: url => new URL(url).hostname,
    isLoginPage: url => url.includes('login.taobao.com'),
    findExistingSiteTab: async () => null,
    launchTab: async () => ({id: 42}), pageFetch() {},
    fetch: async () => {
      calls.background++;
      if (response instanceof Error) throw response;
      return {status: 200, redirected: false, url: request.url, text: async () => response.body, ...response};
    },
    chrome: {
      tabs: {TAB_ID_NONE: -1}, runtime: {id: 'mock-extension'},
      scripting: {executeScript: async () => {
        calls.page++;
        return [{result: {status: 200, text: '{"ok":true}'}}];
      }},
      declarativeNetRequest: {updateSessionRules: async rule => {
        if (!rule.addRules) calls.rulesRemoved++;
      }},
    },
  });
  vm.runInContext(worker + dispatcher, context);
  return {calls, run: job => context.runInPageInner(job)};
}

test('platform verification stops before the page channel and releases the temporary header rule', async () => {
  for (const response of [
    {body: '{"rgv587_flag":true}'},
    {body: '{"code":"FAIL_SYS_USER_VALIDATE"}'},
    {body: '<html>RGV587_ERROR</html>'},
    {status: 403, body: '<html>blocked</html>'},
    {status: 429, body: ''},
  ]) {
    const {calls, run} = fixture(response);
    const out = await run(request);
    assert.equal(out.security_verification, true);
    assert.deepEqual(calls, {background: 1, page: 0, rulesRemoved: 1});
  }
});

test('ordinary login responses still use the page channel once', async () => {
  const {calls, run} = fixture({body: '{"notLogin":true}'});
  assert.equal((await run(request)).status, 200);
  assert.deepEqual(calls, {background: 1, page: 1, rulesRemoved: 1});
});

test('known real-time source timeout releases the rule and never switches channels', async () => {
  const {calls, run} = fixture(Object.assign(new Error('offline fixture'), {name: 'TimeoutError'}));
  const out = await run({...request, url: launch + 'flow/v5/live/shop/source/tree/v3.json'});
  assert.equal(out.timeout, true);
  assert.deepEqual(calls, {background: 1, page: 0, rulesRemoved: 1});
});

test('inventory batches and the following query reuse one owned page and recheck identity', async () => {
  const identity = {platform: 'jd', store_key: 'jd:mall:1'};
  const calls = {create: 0, identity: 0, stock: 0};
  const context = vm.createContext({
    URL, Date, clearTimeout,
    setTimeout: (fn, ms) => setTimeout(fn, ms).unref(),
    readJDIdentity() {},
    sameStore: (expected, actual) => expected.store_key === actual.store_key,
    chrome: {
      tabs: {
        query: async () => [{id: 1, status: 'complete', url: 'https://jdsz.jd.com/szweb/view/index/home.html'}],
        create: async () => { calls.create++; return {id: 2}; },
        update: async () => {},
        get: async () => ({id: 2, status: 'complete', url: 'https://wares-jdm.jd.com/ware/wareList'}),
        remove: async () => {},
      },
      scripting: {executeScript: async ({func}) => {
        if (func.name === 'readJDIdentity') { calls.identity++; return [{result: identity}]; }
        if (func.name === 'inventoryPageShellReady') return [{result: {ready: true}}];
        assert.equal(func.name, 'inventoryPageRead');
        calls.stock++;
        return [{result: {status: 200, text: '{}', request_started_at: new Date().toISOString()}}];
      }},
    },
  });
  const code = fs.readFileSync(path.join(__dirname, '../extension/jd-inventory.js'), 'utf8');
  vm.runInContext(code, context);
  async function read(product, extra) {
    const args = {
      operation: 'registered-api', transport: 'background-native', probe_key: 'inventory-sku',
      url: vm.runInContext('JD_INVENTORY_URL', context), launch: vm.runInContext('JD_INVENTORY_PAGE', context),
      method: 'POST', expected_store: identity, inventory_product_id: product,
      requested_after: new Date().toISOString(), body: JSON.stringify(context.inventoryBody(product)),
      ...extra,
    };
    return context.runJDInventoryJob(args);
  }
  const batch = 'a'.repeat(32);
  assert.equal((await read('101', {inventory_batch: batch, inventory_batch_last: false})).status, 200);
  assert.equal((await read('102', {inventory_batch: batch, inventory_batch_last: true})).status, 200);
  const later = await read('103', {});
  assert.ok(later.inventory_diagnostics.some(entry => entry.stage === 'idle-page-reused'));
  assert.deepEqual(calls, {create: 1, identity: 6, stock: 3});
});

test('JD dimension waits for the selected tab without clicking it again', async () => {
  const {waitForJDDimension} = require('../extension/jd-query.js');
  const calls = [];
  let checks = 0;
  const step = async name => {
    calls.push(name);
    return name === 'dimension-ready' ? {ready: ++checks === 3} : {clicked: true, target: 'SKU'};
  };
  await waitForJDDimension(step, async () => {}, 'products-sku');
  assert.deepEqual(calls, ['dimension', 'dimension-ready', 'dimension-ready', 'dimension-ready']);
});

test('JD dimension timeout records target and last observed tab', async () => {
  const {waitForJDDimension} = require('../extension/jd-query.js');
  const step = async name => name === 'dimension-ready'
    ? {ready: false, selected: 'SPU'} : {clicked: true, target: 'SKU'};
  await assert.rejects(waitForJDDimension(step, async () => {}, 'products-sku'), /目标 SKU.*当前 SPU/);
});

test('native observer reports mismatched field names without request values', async () => {
  const fs = require('node:fs');
  const vm = require('node:vm');
  const path = require('node:path');
  const text = fs.readFileSync(path.join(__dirname, '../extension/jd-native.js'), 'utf8');
  const origin = 'https://jdsz.jd.com';
  const pathname = '/szweb/view/product/productDetail.html';
  const endpoint = 'https://szgateway.jd.com/api/lowcode/productDetail/table/productTable.ajax';
  const context = vm.createContext({
    URL, location: {origin, pathname},
    document: {querySelectorAll: () => [{href: 'https://mall.jd.com/index-123.html', innerText: 'fixture'}]},
    XMLHttpRequest: function () {}, setTimeout: () => 1, clearTimeout: () => {},
    fetch: async () => ({status: 200, clone: () => ({text: async () => '{}'})}),
  });
  vm.runInContext(text, context);
  const job = {id: 'fixture', page: origin + pathname, endpoint, store: 'jd:mall:123',
    requested_after: new Date(Date.now() - 1000).toISOString(), expected: {proType: 'sku', startDate: '2026-12-12'}};
  context.jdNativeObserver({...job, op: 'install'});
  await context.fetch(endpoint, {method: 'POST', body: '{"proType":"sku","startDate":"2026-12-11","extra":"private-value"}'});
  const {result, diagnostics} = context.jdNativeObserver({...job, op: 'read'});
  assert.equal(result, null);
  assert.equal(diagnostics.seen, 1);
  assert.deepEqual(Array.from(diagnostics.closest.fields), ['startDate']);
  assert.equal(diagnostics.closest.extra, 1);
  assert.doesNotMatch(JSON.stringify(diagnostics), /2026-12-11|private-value/);
  context.jdNativeObserver({...job, op: 'clear'});
});

test('JD product submit clicks only the unique query control on the verified scope', () => {
  const sandbox = vm.createContext({
    module: {exports: {}}, URL,
    location: {origin: 'https://jdsz.jd.com', pathname: '/szweb/view/product/productDetail.html'},
  });
  vm.runInContext(fs.readFileSync(path.join(__dirname, '../extension/jd-query.js'), 'utf8'), sandbox);
  const {nativeQueryAction} = sandbox.module.exports;
  let clicks = 0;
  const query = {innerText: '查询', click() { clicks++; }, getClientRects: () => [{}],
    getAttribute: () => null};
  const reset = {...query, innerText: '重置', click() { throw new Error('reset must not be clicked'); }};
  const active = {getClientRects: () => [{}], getAttribute: key => key === 'aria-selected' ? 'true' : 'SKU'};
  const channel = {getClientRects: () => [{}], querySelector: key => key === 'label'
    ? {textContent: '渠道'} : {getAttribute: () => 'all'}};
  let buttons = [reset, query];
  sandbox.document = {
    body: {innerText: '当前：2026-12-12 对比：2026-12-11'},
    querySelectorAll(selector) {
      if (selector === 'a[href]') return [{href: 'https://mall.jd.com/index-123.html', innerText: 'fixture'}];
      if (selector === '.jmt--form-item-main') return [channel];
      if (selector.includes('[role="tab"]')) return [active];
      if (selector.includes('button')) return buttons;
      return [];
    },
  };
  const job = {key: 'products-sku', step: 'product-submit', store: 'jd:mall:123',
    expected: {startDate:'2026-12-12', endDate:'2026-12-12', compareStartDate:'2026-12-11',
      compareType:'hb', channel:'all'}};
  assert.equal(nativeQueryAction(job).clicked, true);
  assert.equal(clicks, 1);
  assert.throws(() => nativeQueryAction({...job, key: 'products-spu'}), /维度/);
  buttons = [query, query];
  assert.throws(() => nativeQueryAction(job), /不唯一/);
  buttons = [reset];
  assert.equal(nativeQueryAction(job).clicked, false);
  sandbox.document.body.innerText = '当前：2026-12-10 对比：2026-12-09';
  buttons = [query];
  assert.throws(() => nativeQueryAction(job), /日期/);
  assert.equal(clicks, 1);
});

test('native product requests accept reordered or additional metrics only when all required metrics are present', async () => {
  const source = fs.readFileSync(path.join(__dirname, '../extension/jd-native.js'), 'utf8');
  const origin = 'https://jdsz.jd.com';
  const pathname = '/szweb/view/product/productDetail.html';
  const endpoint = 'https://szgateway.jd.com/api/lowcode/productDetail/table/productTable.ajax';
  let sentBody;
  const context = vm.createContext({
    URL, location: {origin, pathname},
    document: {querySelectorAll: () => [{href: 'https://mall.jd.com/index-123.html', innerText: 'fixture'}]},
    XMLHttpRequest: function () {}, setTimeout: () => 1, clearTimeout: () => {},
    fetch: async (_url, options) => {
      sentBody = JSON.parse(options.body);
      return {status: 200, clone: () => ({text: async () => '{}'})};
    },
  });
  vm.runInContext(source, context);
  const job = {id:'fixture',page:origin+pathname,endpoint,store:'jd:mall:123',
    requested_after:new Date(Date.now()-1000).toISOString(),
    expected:{proType:'sku',startDate:'2026-12-12',indicators:['amount','visitors']}};
  const send = async payload => {
    await context.fetch(endpoint, {method:'POST', body:JSON.stringify(payload)});
    await new Promise(resolve => setImmediate(resolve));
    return context.jdNativeObserver({...job,op:'read'});
  };
  context.jdNativeObserver({...job,op:'install'});
  const missing=await send({...job.expected, indicators:['amount']});
  assert.equal(missing.result,null);
  assert.deepEqual(Array.from(missing.diagnostics.closest.missingIndicators),['visitors']);
  assert.equal((await send({...job.expected,startDate:'2026-12-11',indicators:['visitors','amount','other']})).result,null);
  assert.equal((await send({...job.expected,indicators:['visitors','amount','amount']})).result,null);
  const matched=await send({...job.expected,indicators:['visitors','other','amount']});
  assert.equal(matched.result.source,'native-page-response');
  assert.equal(matched.diagnostics.matched,1);
  context.jdNativeObserver({...job,op:'clear'});

  job.expected = {...job.expected, proType:'spu', realtime:false,
    indicators:['amount','units','conversion','visitors']};
  context.jdNativeObserver({...job,op:'install'});
  const empty = {...job.expected, indicators:[]};
  const wrongDate = {...empty, startDate:'2026-12-11'};
  assert.equal((await send(wrongDate)).result,null);
  assert.deepEqual(sentBody,wrongDate);
  const sku = {...empty, proType:'sku'};
  assert.equal((await send(sku)).result,null);
  assert.deepEqual(sentBody,sku);
  const partial = {...empty, indicators:['amount']};
  assert.equal((await send(partial)).result,null);
  assert.deepEqual(sentBody,partial);
  const repaired = await send(empty);
  assert.equal(repaired.result.indicator_repair,'completed_empty_spu_indicators');
  assert.deepEqual(sentBody,job.expected);
  context.jdNativeObserver({...job,op:'clear'});
});

test('JD read-only product filter fallback restores original scope when waiting fails', async () => {
  const {refreshJDProductTable} = require('../extension/jd-query.js');
  const actions = [];
  const step = async name => {
    actions.push(name);
    return {clicked:true};
  };
  await assert.rejects(refreshJDProductTable(step, async () => {throw new Error('wait failed');}), /wait failed/);
  assert.deepEqual(actions, ['product-filter-on','product-filter-off','inspect']);
  actions.length=0;
  const unavailable = async name => {actions.push(name);return {clicked:false};};
  await refreshJDProductTable(unavailable, async () => {throw new Error('unexpected wait');});
  assert.deepEqual(actions,['product-filter-on']);
});

test('JD after-sales opens the official tab and keeps the verified pagination session', async () => {
  const source = ['jd-orders.js','jd-aftersales.js'].map(file=>fs.readFileSync(path.join(__dirname,'../extension',file),'utf8')).join('\n');
  const page = 'https://shop.jd.com/jdm/trade/after-sale/independent-after-sale/list?tabCode=all';
  const info = 'https://shop.jd.com/jdm/seller/shop/information';
  const tabs = new Map([[1, {id:1,url:info,status:'complete'}],
    [42, {id:42,url:page,status:'complete',active:true}],
    [43, {id:43,url:page,status:'complete',active:false,frozen:true}]]);
  const opened = [];
  const reads = [];
  const merchant = {store_key:'jd:mall:123',merchant_id:'fixture',kind:'fixture'};
  let changeDuringRead=false, identityReads=0;
  const context = vm.createContext({
    URL, setTimeout, clearTimeout, JD_ORDER_SHOP_PAGE:info, whoIs:()=>({uid:'first'}),scopeCookies:async()=>[],
    readJDOrderMerchant() {},
    chrome:{
      tabs:{
        query: async ({url}) => [...tabs.values()].filter(tab=>tab.url.startsWith(url.slice(0,-1))),
        get: async id => {if (!tabs.has(id)) throw new Error('tab closed'); return tabs.get(id);},
        create: async options => {
          opened.push(options);
          const tab = {id:2,status:'complete',url:options.url};
          tabs.set(tab.id,tab);
          return tab;
        },
        remove: async id => tabs.delete(id),
      },
      scripting:{
        async executeScript({func,args}) {
          if (func.name === 'afterSalesNativeRead') {
            reads.push(args[0].page);
            if(changeDuringRead)merchant.merchant_id='other';
            return [{result:{text:JSON.stringify({data:{totalNum:201}}),status:200}}];
          }
          if(func.name==='readJDOrderMerchant')identityReads++;
          return [{result:func.name==='readJDOrderMerchant'?{...merchant}:{ready:true}}];
        },
      },
    },
  });
  vm.runInContext(source, context);
  const job = {operation:'registered-api',probe_key:'after-sales-list',launch:page,
    expected_store:{platform:'jd',store_key:'jd:mall:123'},afs_date:'2026-12-14',
    afs_page:1,afs_page_size:100,requested_after:new Date().toISOString()};
  await assert.rejects(context.runJDAfterSalesJob({...job,expected_store:{platform:'jd',store_key:'jd:mall:456'}}),/店铺身份/);
  assert.equal(reads.length,0);
  assert.equal(opened.length,0);
  identityReads=0;
  assert.equal((await context.runJDAfterSalesJob(job)).execution_page,page);
  assert.equal((await context.runJDAfterSalesJob({...job,afs_page:2})).execution_page,page);
  assert.equal(identityReads,4);
  await assert.rejects(context.runJDAfterSalesJob({...job,afs_page:3,afs_date:'2026-12-13'}), /分页会话/);
  assert.deepEqual(reads,[1,2]);
  assert.equal(opened.length,1);
  assert.equal(opened[0].url,page);
  assert.equal(opened[0].active,false);
  assert.equal(tabs.has(2),true);
  await context.runJDAfterSalesJob({...job,afs_page:3});
  assert.equal(tabs.has(2),false);
  assert.equal(tabs.has(42)&&tabs.has(43),true);
  await context.runJDAfterSalesJob(job);
  tabs.get(2).active=true;
  await assert.rejects(context.runJDAfterSalesJob({...job,afs_page:2}), /前台/);
  assert.equal(tabs.has(2),true);
  assert.deepEqual(reads,[1,2,3,1]);
  changeDuringRead=true;
  await assert.rejects(context.runJDAfterSalesJob(job),/读取期间店铺改变/);
  changeDuringRead=false;
  tabs.get(43).frozen=false;
  const count=opened.length;
  for(const afs_page of [1,2,3])await context.runJDAfterSalesJob({...job,afs_page});
  assert.equal(opened.length,count);
  assert.equal(tabs.has(43),true);
});

test('JD after-sales opens the focused calendar and ignores an unrelated visible picker', async () => {
  const code = fs.readFileSync(path.join(__dirname, '../extension/jd-aftersales.js'), 'utf8');
  const day = '2026-12-14';
  const begin = Date.parse(day + 'T00:00:00+08:00');
  let typed = 0, picks = 0, open = false, queries = 0;
  let showCalendar = true, responseMode = 'empty';
  const doc = {};
  class Field {
    focus() { doc.activeElement = this; if (showCalendar && this === fields[0] && typed === 2) open = true; }
    blur() { doc.activeElement = null; }
    set value(value) { this.text = value; typed++; }
    getClientRects() { return [{}]; }
    getAttribute(key) { return key === 'aria-controls' ? 'apply-calendar' : null; }
    click() {}
    dispatchEvent() {}
  }
  const fields = [new Field(), new Field()];
  const owner = {contains: node => node === calendar};
  const calendar = {
    getClientRects: () => open ? [{}] : [], closest: () => null,
    querySelectorAll: () => [{
      getClientRects: () => [{}], getAttribute: () => null, closest: () => null,
      click() { if (++picks === 2) open = false; },
    }],
  };
  const unrelated = {getClientRects: () => [{}], closest: () => null,
    querySelectorAll() { throw new Error('unrelated calendar must not be operated'); }};
  class XHR {
    open() {}
    addEventListener(_, callback) { this.done = callback; }
    send() {
      this.status = 200;
      this.responseText = JSON.stringify(responseMode==='security' ? {code:605} : {code:200,data:{totalNum:0,content:[]}});
      setImmediate(() => this.done?.());
    }
  }
  const button = {textContent:'查询',getClientRects:()=>[{}],click(){
    queries++;
    assert.equal(picks,2);
    if (responseMode==='silent') return;
    const xhr = new context.XMLHttpRequest();
    xhr.open('POST','https://sff.jd.com/api?appId=BHPQ4MHJBUOQZKTFTRNS&api=dsm.seller.afs.bff.serviceOrderQueryDsmService.page');
    xhr.send(JSON.stringify({request:{data:{tabCode:'all',pageIndex:1,pageSize:10,
      applyTimeRange:{dateBegin:begin,dateEnd:begin+86400000-1000}}}}));
  }};
  Object.assign(doc,{
    getElementById: id=>id==='apply-calendar'?owner:null,
    querySelector: selector=>selector==='.jd-pagination__sizes'?{textContent:'10条/页'}:null,
    querySelectorAll: selector=>({'input.jd-range-input':fields,'.jd-date-range-picker':[unrelated,calendar],button:[button]})[selector]??[],
  });
  class CalendarClock extends Date {
    static now() { return showCalendar ? Date.now() : (this.elapsed = (this.elapsed || 0)+1000); }
  }
  const context = vm.createContext({URL,Date:CalendarClock,WeakMap,crypto:require('node:crypto').webcrypto,TextEncoder,
    HTMLInputElement:Field,XMLHttpRequest:XHR,Event:class{},KeyboardEvent:class{},document:doc,
    location:{origin:'https://shop.jd.com',pathname:'/jdm/trade/after-sale/independent-after-sale/list',href:'https://shop.jd.com/'},
    setTimeout:(fn,ms)=>setTimeout(fn,ms===22000?200:1),clearTimeout});
  vm.runInContext(code,context);
  const result=await context.afterSalesNativeRead({date:day,page:1,page_size:10});
  assert.equal(result.status,200,result.error);
  assert.equal(JSON.parse(result.text).data.totalNum,0);
  assert.equal(queries,1);
  for (const [mode, code] of [['silent','request_not_observed'],['security','security_verification'],['calendar','date_filter_failed']]) {
    typed = 0; picks = 0; open = false;
    responseMode = mode; showCalendar = mode !== 'calendar';
    const failure = await context.afterSalesNativeRead({date:day,page:1,page_size:10});
    assert.equal(failure.error_code,code,failure.error);
    assert.equal(failure.text,undefined);
  }
});

test('JD native product diagnostics separate missing requests, scope, metrics, and response', () => {
  const code=fs.readFileSync(path.join(__dirname,'../extension/jd-worker.js'),'utf8');
  const context=vm.createContext({});
  vm.runInContext(code,context);
  const classify=context.productCaptureFailure;
  assert.equal(classify({seen:0,matched:0}),'request_not_observed');
  assert.equal(classify({seen:1,matched:0}),'request_scope_mismatch');
  assert.equal(classify({seen:1,matched:0,closest:{missingIndicators:['amount']}}),'indicators_unverified');
  assert.equal(classify({seen:1,matched:1}),'response_timeout');
});

test('JD merchant information page is scoped to store, operation, date and page, never identity values',async()=>{
  const code=fs.readFileSync(path.join(__dirname,'../extension/jd-orders.js'),'utf8');
  const tabs=new Map(),removed=[];
  let id=0,account='first';
  const context=vm.createContext({setTimeout,clearTimeout,
    scopeCookies:async()=>[{session:Math.random()}],whoIs:()=>({uid:account}),chrome:{
    tabs:{
      get:async key=>tabs.get(key),
      remove:async key=>{removed.push(key);tabs.delete(key);},
      create:async options=>{assert.equal(options.active,false);const t={id:++id,...options,status:'complete'};tabs.set(id,t);return t;},
      query:async()=>[...tabs.values()],
    }}});
  vm.runInContext(code,context);
  const get=(store,page,kind='afs',date='2026-12-14')=>context.acquireJDInfo(store,kind,date,page);
  for(let page=1;page<=11;page++){
    const entry=await get('jd:mall:1',page);
    assert.equal(entry.tab.id,1);
    await entry.check();
    await entry.release(page===11?null:page+1);
  }
  assert.deepEqual(removed,[1]);
  await (await get('jd:mall:1',1)).release(2);
  const other=await get('jd:mall:2',2);
  assert.equal(other.tab.id,3);
  account='second';
  await assert.rejects(other.check(),/会话已变化/);
  await other.release(3);
  assert.equal(tabs.size,0);
  await (await get('jd:mall:2',1)).release(2);
  const order=await get('jd:mall:2',2,'order');
  assert.equal(order.tab.id,5);
  await order.release(3);
  const later=await get('jd:mall:2',3,'order','2026-12-15');
  assert.equal(later.tab.id,6);
  later.tab.active=true;
  await later.release();
  assert.equal(tabs.size,1);
});

test('JD temporary product page cannot cross stores or take over a user tab',async()=>{
  const page='https://jdsz.jd.com/szweb/view/product/productDetail.html';
  const tabs=new Map([[1,{id:1,url:page}],[2,{id:2,url:page,active:true}]]);
  const context=vm.createContext({setTimeout,clearTimeout,chrome:{tabs:{
    get:async id=>tabs.get(id),remove:async id=>tabs.delete(id)
  }}});
  for(const file of ['jd-orders.js','jd-worker.js'])vm.runInContext(fs.readFileSync(path.join(__dirname,'../extension',file),'utf8'),context);
  context.retainProductPage('a',page,1);
  assert.equal((await context.takeProductPage('a',page)).id,1);
  context.retainProductPage('a',page,1);
  assert.equal(await context.takeProductPage('b',page),null);
  assert.equal(tabs.has(1),false);
  context.retainProductPage('a',page,2);
  assert.equal(await context.takeProductPage('a',page),null);
  assert.equal(tabs.has(2),true);
});

test('JD order allows only the observed null outerId and rejects filtered or wrong-merchant returns',async()=>{
  const src=fs.readFileSync(path.join(__dirname,'../extension/jd-orders.js'),'utf8');
  const url='https://sff.jd.com/api?v=1.0&appId=COCX0HBWR4BA7RDVDBIQ&api=dsm.order.bff.orderListBffService.queryOrderPage';
  const body=fs.readFileSync(path.join(__dirname,'../extension/order-template.json'),'utf8');
  const day='2026-12-14';
  const template=JSON.parse(body);
  Object.assign(template.request.data,{current:2,orderCreateTimeBegin:day+' 00:00:00',orderCreateTimeEnd:day+' 23:59:59'});
  let extra,merchant='123',sent;
  class XHR {
    open(){}
    addEventListener(_,fn){this.cb=fn;}
    send(value){
      sent=value;
      this.status=200;
      this.responseText=JSON.stringify({code:200,data:{venderId:merchant,total:0,results:[]}});
      setImmediate(()=>this.cb?.());
    }
  }
  const next={getAttribute:()=>null,click(){
    const input=structuredClone(template);
    Object.assign(input.request.data,extra);
    const xhr=new XHR();
    xhr.open('POST',url);
    xhr.send(JSON.stringify(input));
  }};
  const context=vm.createContext({URL,XMLHttpRequest:XHR,TextEncoder,crypto:require('node:crypto').webcrypto,
    setTimeout:(fn)=>setTimeout(fn,50),clearTimeout,location:{origin:'https://shop.jd.com',pathname:'/jdm/trade/orders/order-list'},
    document:{querySelectorAll:()=>[{value:day+' 00:00:00'},{value:day+' 23:59:59'}],
      querySelector:sel=>sel==='.jd-pagination__sizes'?{textContent:'50条/页'}:next}});
  vm.runInContext(src,context);
  const run=()=>context.orderNativeRead({page:2,date:day,url,body:JSON.stringify(template),merchant_id:'123'});
  for(extra of [{},{outerId:null}]){
    const result=await run();
    assert.equal(result.status,200,result.error);
    assert.equal(JSON.parse(sent).request.data.outerId,extra.outerId);
  }
  for(extra of [{outerId:'test'},{outerId:''},{unregistered:null},{current:1},{outerId:null,pageSize:10}]){
    assert.match((await run()).error,/未收到精确匹配/);
  }
  extra={outerId:null};merchant='456';
  assert.match((await run()).error,/商家与官方店铺映射不符/);
});

function jdAccountFixture(cookies, tabs = []) {
  const opened = [], closed = [];
  const context = vm.createContext({
    URL, setTimeout, clearTimeout,
    chrome: {
      alarms: {create() {}, onAlarm: {addListener() {}}},
      cookies: {getAll: async () => cookies},
      tabs: {
        query: async () => tabs,
        create: async options => {
          opened.push(options);
          return {id: 99};
        },
        get: async id => ({id, status: 'complete', url: opened[0].url}),
        remove: async id => closed.push(id),
      },
      scripting: {executeScript: async ({target}) => {
        assert.equal(target.tabId, 99);
        return [{result: {platform: 'jd', name: '测试店铺', store_key: 'jd:mall:1',
          identity_anchor: 'https://mall.jd.com/index-1.html'}}];
      }},
    },
  });
  for (const file of ['accounts.js', 'store-identity.js', 'stores.js', 'jd-accounts.js']) {
    vm.runInContext(fs.readFileSync(path.join(__dirname, '../extension', file), 'utf8'), context);
  }
  return {context, opened, closed};
}

test('JD recovers a signed-in shop without a report tab and closes only its own page', async () => {
  for (const name of ['pin', 'pt_pin']) {
    const tabs = name === 'pin' ? [] : [{id: 7, status: 'complete', url: 'https://jdsz.jd.com/szweb/view/other.html'}];
    const {context, opened, closed} = jdAccountFixture([{name, value: 'fixture'}], tabs);
    const [popup, stores] = await Promise.all([context.currentJDLoginStatus(true), context.listCurrentStores('jd')]);
    assert.equal(popup.state, 'online');
    assert.equal(popup.stores[0].store_key, 'jd:mall:1');
    assert.equal(stores[0].store_key, 'jd:mall:1');
    assert.equal(opened.length, 1);
    assert.equal(opened[0].active, false);
    assert.equal(opened[0].url, 'https://jdsz.jd.com/szweb/view/index/home.html');
    assert.deepEqual(closed, [99]);
  }
});

test('JD discards a shop if the account changes during background recovery', async () => {
  const cookie = {name: 'pin', value: 'first'};
  const {context, closed} = jdAccountFixture([cookie]);
  const read = context.chrome.scripting.executeScript;
  context.chrome.scripting.executeScript = async options => {
    cookie.value = 'second';
    return read(options);
  };
  assert.equal((await context.listCurrentStores('jd')).length, 0);
  assert.deepEqual(closed, [99]);
});

test('JD first login preserves visitor cookies and refuses unverified authentication', async () => {
  for (const name of [null, 'visitor', 'thor', 'pt_key']) {
    const cookies = name ? [{name, value: 'fixture'}] : [];
    const {context, opened} = jdAccountFixture(cookies);
    const uncertain = name === 'thor' || name === 'pt_key';
    assert.equal((await context.currentJDLoginStatus(true)).state, uncertain ? 'unknown' : 'offline');
    assert.equal((await context.listCurrentStores('jd')).length, 0);
    assert.equal((await context.fastJDStores()).length, 0);
    assert.equal(opened.length, 0);
    if (uncertain) {
      await assert.rejects(context.jdAccountFresh(), /未能确认当前京东账号/);
    } else {
      const result = await context.jdAccountFresh();
      assert.equal(result.scope, 'jd');
      assert.equal(new URL(result.loginUrl).hostname, 'passport.jd.com');
    }
  }
});
