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
  const context = vm.createContext({
    URL, location: {origin, pathname},
    document: {querySelectorAll: () => [{href: 'https://mall.jd.com/index-123.html', innerText: 'fixture'}]},
    XMLHttpRequest: function () {}, setTimeout: () => 1, clearTimeout: () => {},
    fetch: async () => ({status: 200, clone: () => ({text: async () => '{}'})}),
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
