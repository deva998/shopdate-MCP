// taobao-cli 取数桥（后台）
// 一个插件服务所有本机工具：tb（生意参谋 / 万相台 / 千牛 / 达摩盘 / 1688）、taobao-voc。
// 工作方式：本机的命令行临时开一个只监听 127.0.0.1 的小服务；这里去「拉任务」，
// 在对应平台的已登录页面里用页面自己的身份发只读请求，再把结果交回去。
// 安全：只放行 SITES 里登记的接口；GET 按地址前缀 + 写操作词拦截，POST 只放行逐个列出的只读查询接口（精确路径）；
//       只读各平台登记的 cookie；结果只交给本机的命令行，不发往任何别处。

importScripts('sycm-public-assets.js');
importScripts('sycm-quickbi-reader.js');
importScripts('sycm-market-context.js');
importScripts('sycm-market-observe.js');
const PORTS = [47831, 47832, 47833, 47834, 47835, 47836, 47837, 47838, 47839, 47840];

// ---- 放行规则开始（tests/test_extension_release.py 会原样取出这一段运行，改动时保持自包含）----
// MTOP 签名令牌和防 CSRF 参数：命令行要用它们算签名 / 带进参数。登录 cookie（cookie2 等）一概不读。
const TOKENS = ["_m_h5_tk", "_m_h5_tk_enc", "_tb_token_"];
const SHENGYIJING_LAUNCH = 'https://f0.shengejing.com/index.php?tab=12';
// 每个平台一项：键 = 发请求用的「发射台」页面（平台域名下极轻的同域小文档）。
//   ALLOWED  允许的 GET 地址；WRITE = 名字像写操作的路径（拒绝）；SERVICES = 只认这些 serviceId（1688）
//   POSTS    允许的 POST 接口：字符串 = 精确路径，正则 = 只为带编号的路径（域名是发射台本身或 ALLOWED 里的接口域名）；没有这一项的平台不放行任何 POST
//   COOKIES  允许读的 cookie；HTTPONLY = 其中页面脚本读不到、要用 chrome.cookies 读的那几个
const SITES = {
  // Fixed official market recruitment HTML entries; no business API/POST.
  "https://qn.taobao.com/robots.txt": {ALLOWED:[/^https:\/\/qn\.taobao\.com\/microapp\//],WRITE:/(^|[/.])(save|update|delete|create|submit)([/.]|$)/i,COOKIES:[]},
  "https://dmp.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/dmp\.taobao\.com\/api_2\//, /^https:\/\/dmp\.advgateway\.taobao\.com\/api\//],
    WRITE: /(^|\/)(add|create|update|delete|del|remove|save|submit|bind|unbind|cancel|set|apply|edit|upload|push|send|sync|copy|move|rename|batch|start|stop|pay|recharge|buy|generate|subscription)(\/|$|\?)/i,
    // 达摩盘人群画像：这几个接口用 POST 传查询条件，但只读（网页「画像透视」用的就是它们）
    POSTS: ["/api_2/analysis/insight/tag/list", "/api_2/analysis/insight/feature", "/api_2/analysis/insight/coverage",
            /^\/api_2\/analysis\/tag\/\d+$/,
            // 竞争商品分析：广告网关上的 6 个只读查询
            "/api/competition/analysis/base/control/ratio", "/api/competition/analysis/base/shop/indicator",
            "/api/competition/analysis/base/indicator", "/api/competition/analysis/flow/paid_free/structural",
            "/api/competition/analysis/flow/investor/structural", "/api/competition/analysis/flow/indicator",
            "/api/dmp/insight/tag/chart"],   // 客群分析：一个人群在一个画像标签上的分布
    COOKIES: TOKENS,
  },
  "https://myseller.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/h5api\.m\.taobao\.com\/h5\//, /^https:\/\/ascp-plan-control-tower-web\.dchain-api-proxy\.taobao\.com\/data\/lg\//],
    WRITE: /(update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund)/i,
    // 退款管理的读接口：名字带 refund 会被上面误拦，逐个放行（和命令行 Platform.read_allow 一致）；同意/拒绝退款等写接口不在这里
    READS: [
      "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.statistic/1.0/",
      "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.indecator/1.0/",
      "/h5/mtop.alibaba.refundface2.disputeservice.qianniu.pc.disputelistv2/1.0/",
    ],
    COOKIES: TOKENS,
  },
  "https://bi.taobao.com/robots.txt": {ALLOWED: [/^https:\/\/bi\.taobao\.com\/api\/v2\/dashboard\/[A-Za-z0-9_-]{1,100}(?:\?|$)/, /^https:\/\/bi\.taobao\.com\/token3rd\/dashboard\/view\/pc\.htm(?:\?|$)/], WRITE: /(?:save|update|delete|create)/i, COOKIES: []},
  "https://sycm.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/sycm\.taobao\.com\//, /^https:\/\/h5api\.m\.taobao\.com\/h5\/(?:mtop\.taobao\.ltao\.arke\.business\.(?:querybyblockcode|querytrenddata)|mtop\.hd\.marketing\.seller\.home)\/1\.0\//i],
    // Official op-live 5.0.90: GET returns the add-to-cart ranking; not an add action.
    READS: ["/ipoll/live/rank/item/purchase/add.json"],
    WRITE: /(^|[/.])(add|create|update|delete|remove|save|submit|cancel|set|edit|upload|apply|bind|unbind)([/.]|$)/i,
    COOKIES: TOKENS,
  },
  // 万相台：读取接口全是 POST。只放行下面这些查询接口；关停广告（/adgroup/updatePart.json）等写接口不在清单里，插件永远发不出去。
  "https://one.alimama.com/index.html": {
    POSTS: [
      "/member/checkAccess.json", "/account/checkRealBalance.json", "/activity/getActivityList.json",
      "/report/query.json", "/report/chargeSum.json", "/report/campaign/findPage.json", "/report/adgroup/findPage.json",
      "/campaign/horizontal/findPage.json", "/adgroup/horizontal/findPage.json",
    ],
    REFERRER: "https://one.alimama.com/index.html",
    XSRF: "XSRF-TOKEN",   // 页面自己的请求会把这个 cookie 放进 X-XSRF-TOKEN 头，这里照做
    COOKIES: [],
  },
  // 1688 卖家工作台：订单走同一个 MTOP 接口（dataline.service），读写只能靠参数里的 serviceId 区分，所以那一个接口还要 serviceId 白名单；
  // 其余是逐个登记的只读接口（商品列表 / 流量 / 诊断、订单看板、物流、星级、询价、账单），名字以外的一概不放。
  "https://air.1688.com/robots.txt": {
    ALLOWED: [/^https:\/\/h5api\.m\.1688\.com\/h5\/(mtop\.1688\.trading\.dataline\.service|mtop\.1688\.offermanage\.offerlistquery|mtop\.1688\.offermanagedetailqueryservice\.getflowdatas|mtop\.alibaba\.cbu\.diag\.query\.item\.task|mtop\.1688\.offermanage\.growth\.queryaitasks|mtop\.alibaba\.cbu\.diag\.health\.overview|mtop\.alibaba\.cbu\.diag\.health\.effect\.data|mtop\.alibaba\.cbu\.diag\.health\.suggestion\.cards|mtop\.1688\.diagnosis\.offer\.querytaskinfolist|mtop\.cbu\.global\.fulfillment\.checkoutorder\.queryordercount|mtop\.1688\.com\.cnortools\.businesswarnservice\.kanban|mtop\.1688\.orderlogisticstagreadservice\.batchgettags|mtop\.cbu\.logistics\.operationworkplatform\.querydata|mtop\.1688\.offical\.lgt\.queryselleruserinfo|mtop\.alibaba\.cbu\.supplychain\.star\.querystarinfo|mtop\.1688\.industry\.app\.quotation\.seller\.list\.query|mtop\.1688\.shellcenter\.settle\.bill\.queryinitconfig|mtop\.1688\.shellcenter\.settle\.bill\.querysellerarrearsdetails)\/1\.0\//],
    WRITE: /(update|create|delete|remove|modify|save|submit|cancel|operate|refund|close|pay)/i,
    SERVICE_API: /\/mtop\.1688\.trading\.dataline\.service\//,
    SERVICES: ["OrderListDataLineService.sellerOrderList", "OrderListDataLineService.sellerOrderStat"],
    COOKIES: TOKENS,
  },
  // 1688 生意参谋：全是 GET，靠登录 cookie，不读任何 cookie。只放行 /ms/ 下的数据接口，名字像写操作的拒绝。
  "https://sycm.1688.com/ms/common/commDate.json": {
    ALLOWED: [/^https:\/\/sycm\.1688\.com\/ms\//],
    WRITE: /(^|[/.])(add|create|update|delete|remove|save|submit|cancel|set|edit|upload|apply|bind|unbind|follow|unfollow|subscribe|order|buy|pay|send|modify|operate)([/.]|$)/i,
    COOKIES: [],
  },
  // taobao-voc（买家账号看竞品）：只放行搜索、评价、问大家三个接口。
  // unb（账号 ID）用来判断登录的是不是买家号、问大家接口要带；它是 HttpOnly，只能用 chrome.cookies 读，且只在这个平台读。
  "https://item.taobao.com/robots.txt": {
    ALLOWED: [/^https:\/\/h5api\.m\.taobao\.com\/h5\/(mtop\.relationrecommend\.wirelessrecommend\.recommend|mtop\.taobao\.rate\.detaillist\.get|mtop\.taobao\.wdj\.list\.merge\.search)\/[0-9.]+\//],
    WRITE: /(update|create|delete|modify|save|add|remove|edit|submit|send|post|set|operate|publish|cancel|confirm|pay|refund)/i,
    COOKIES: ["_m_h5_tk", "_m_h5_tk_enc", "tracknick", "unb"],
    HTTPONLY: ["unb"],
  },
};

function allowed(job) {
  if (job.launch === SHENGYIJING_LAUNCH) return shengyijingAllowed(job);
  const site = SITES[job.launch];
  if (!site) return false;
  if (job.cookie) return !job.sycm_market_context && !job.sycm_market_observe && site.COOKIES.includes(job.cookie);
  let u;
  try { u = new URL(job.url); } catch (_) { return false; }
  if(job.launch==='https://qn.taobao.com/robots.txt'){
    const fixed=[
      'https://qn.taobao.com/microapp/qn-tmc-bidding/bidding/seller/bybt_race_price_site.htm?isInIframe=true&source=127&biddingSource=sycmsy',
      'https://qn.taobao.com/microapp/ltao-home/coreActivity?gpReqChannelParam=180008',
      'https://qn.taobao.com/microapp/starb/bidding/sale/race/square?channel=sycm',
      'https://qn.taobao.com/microapp/ltao-home/quickSale?tab=item&type=potential&onlyShowCard=ab&channelId=sycmbd',
      'https://qn.taobao.com/microapp/trend-product-operation/opportunityTab?code=trend&from=sycm',
      'https://qn.taobao.com/microapp/trend-product-operation/opportunityTab?code=season&from=sycm'];
    if(!fixed.includes(job.url)||job.method&&job.method!=='GET'||job.body||job.bi_definition||job.sycm_market_context||job.sycm_market_observe)return false;
  }
  if(job.sycm_market_observe&&(!['start','read','stop'].includes(job.sycm_market_observe)||job.launch!=='https://sycm.taobao.com/robots.txt'||u.origin!=='https://sycm.taobao.com'||!['/mc/free/market_rank','/mc/free/market_insight','/mc/free/search_rank','/mc/free/channel_goods','/mc/free/class_dig','/mc/free/class_analysis'].includes(u.pathname)||u.search||job.method&&job.method!=='GET'||job.body||job.sycm_market_context||job.bi_definition))return false;
  if(job.launch==='https://bi.taobao.com/robots.txt'&&u.pathname.startsWith('/api/v2/dashboard/')&&(job.method&&job.method!=='GET'||u.searchParams.getAll('viewType').length!==1||u.searchParams.get('viewType')!=='view'))return false;
  if(job.bi_definition&&(job.bi_definition!==true||job.launch!=='https://bi.taobao.com/robots.txt'||u.pathname!=='/token3rd/dashboard/view/pc.htm'||! /^[A-Za-z0-9_-]{1,100}$/.test(u.searchParams.get('pageId')||'')||job.method&&job.method!=='GET'))return false;
  if(job.bi_statistics&&(job.bi_statistics!==true||job.bi_definition!==true||u.searchParams.get('pageId')!=='6c681235-8bac-4df2-8a50-e9ed0efa641b'))return false;
  if(job.sycm_market_context&&(job.sycm_market_context!==true||job.launch!=='https://sycm.taobao.com/robots.txt'||u.origin!=='https://sycm.taobao.com'||!['/mc/free/market_rank','/mc/free/market_insight','/mc/free/search_rank','/mc/free/channel_goods','/mc/free/class_dig','/mc/free/class_analysis'].includes(u.pathname)||u.search||job.method&&job.method!=='GET'||job.cookie||job.body||job.bi_definition))return false;
  if (job.method === "POST") {
    // 域名只能是发射台本身，或这个平台登记过的接口域名（如达摩盘的广告网关）；路径逐个登记
    const host = u.origin === new URL(job.launch).origin || (site.ALLOWED || []).some((re) => re.test(job.url));
    return !!site.POSTS && host && typeof job.body === "string" && job.body.length <= 200000
      && site.POSTS.some((p) => (typeof p === "string" ? p === u.pathname : p.test(u.pathname)));
  }
  if (job.method && job.method !== "GET") return false;
  if (!site.ALLOWED || !site.ALLOWED.some((re) => re.test(job.url))) return false;
  if(job.launch==='https://sycm.taobao.com/robots.txt'&&u.hostname==='h5api.m.taobao.com'&&!sycmMtopReadAllowed(u))return false;
  if (site.WRITE.test(u.pathname) && !(site.READS && site.READS.includes(u.pathname))) return false;
  if (site.SERVICES && (!site.SERVICE_API || site.SERVICE_API.test(u.pathname))) {
    try { return site.SERVICES.includes(JSON.parse(u.searchParams.get("data")).serviceId); }
    catch (_) { return false; }
  }
  return true;
}
function shengyijingAllowed(job) {
  if (job.method !== 'GET' || Object.keys(job).some(key => !['id', 'launch', 'method', 'url'].includes(key))) return false;
  if (job.url === SHENGYIJING_LAUNCH || /^https:\/\/f0\.shengejing\.com\/download\.php\?type=baobeiskuouteridtrans&dd=\d{8}$/.test(job.url)) return true;
  let url;
  try { url = new URL(job.url); } catch (_) { return false; }
  if (url.origin !== 'https://f0.shengejing.com' || url.pathname !== '/index.php' || url.username || url.password || url.hash) return false;
  const params = url.searchParams;
  const keys = ['tab', 'func', 'iid', 'dd', 'ds', 'someday', 'somedayrange1', 'somedayrange2', 'ddrange1'];
  if ([...params].length !== keys.length || keys.some(key => params.getAll(key).length !== 1)) return false;
  if (params.get('tab') !== '12' || params.get('func') !== 'bbtrans' || !/^[1-9][0-9]{0,19}$/.test(params.get('iid')) || params.get('someday') !== '') return false;
  const start = params.get('somedayrange1');
  const end = params.get('somedayrange2');
  const dd = params.get('dd');
  const rangeStart = params.get('ddrange1');
  if (params.get('ds') === 'today') return /^\d{8}$/.test(dd) && !start && !end && !rangeStart;
  const format = /^\d{4}-\d{2}-\d{2}$/;
  return params.get('ds') === '' && format.test(start) && format.test(end) && start <= end
    && rangeStart === start.replaceAll('-', '') && dd === `${rangeStart}-${end.replaceAll('-', '')}`;
}
function sycmMtopReadAllowed(u) {
  try {
    const api=u.pathname.split('/')[2].toLowerCase(), q=u.searchParams;
    if(!['api','v','type','data'].every(k=>q.getAll(k).length===1)||u.pathname.toLowerCase()!=='/h5/'+api+'/1.0/'||u.protocol!=='https:'||u.username||u.password||u.hash||q.get('api')?.toLowerCase()!==api||q.get('v')!=='1.0'||q.get('type')!=='originaljson')return false;
    const d=JSON.parse(q.get('data')||'{}'),keys=Object.keys(d);
    if(api==='mtop.taobao.ltao.arke.business.querybyblockcode')return ['coreBlock','flowBlock'].includes(d.blockType)&&keys.every(k=>['blockType','dateType','dateRange'].includes(k));
    if(api==='mtop.taobao.ltao.arke.business.querytrenddata')return d.onlyTrend==='true'&&['sellerGmv','itemIpv'].includes(d.originIndicatorType)&&(!d.compareIndicatorType||d.compareIndicatorType==='onSaleItemCnt')&&keys.every(k=>['originIndicatorType','onlyTrend','compareIndicatorType','dateType','dateRange'].includes(k));
    if(api==='mtop.hd.marketing.seller.home'){
      const scenes=JSON.parse(d.scenes),params=JSON.parse(d.params);
      return keys.every(k=>['scenes','params'].includes(k))&&Array.isArray(scenes)&&scenes.length===1&&Object.keys(scenes[0]).length===1&&['shopGeneralInfo','shopDetailedInfo'].includes(scenes[0].sceneCode)&&Object.keys(params).every(k=>['dateType','dateRange'].includes(k));
    }
  } catch(_){} return false;
}
// ---- 放行规则结束 ----

const DEV_AUTO_RELOAD = false;   // build.py 只在开发版里改成 true
const BUILD = "2e3d9a57ca7d";        // build.py 写入构建号
const HEADERS = { "X-Dmp-Bridge": chrome.runtime.id };  // 身份头：服务端只认允许的插件 ID（同时让浏览器先发预检）
// 每次连命令行都报上自己的版本（放在网址参数里，不加新的请求头，免得旧命令行的预检不认）
const VERSION = chrome.runtime.getManifest().version;
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let base = null;       // 当前连上的本机服务，例如 http://127.0.0.1:47831
let lastPort = null;   // 优先复用上次成功的端口，降低发现延迟
let running = false;   // 拉任务的循环是否在跑
let idleSince = 0;     // 开始「没有命令行在等」的时间
const state = { connected: false, app: "", lastJob: 0, jobs: 0, lastError: "", taskError: "" };

const log = (...a) => console.log("[taobao-cli]", ...a);

function updateBadge() {
  if (!chrome.action?.setBadgeText) return;
  const jd = typeof jdState !== "undefined" ? jdState : null;
  const jdi = typeof jdIdentityState !== "undefined" ? jdIdentityState : null;
  const busy = inFlight > 0 || !!jd?.running || !!jdi?.running;
  const hasErr = !!(state.taskError || jd?.taskError || jdi?.taskError);
  const connected = !!(state.connected || jd?.connected || jdi?.connected);
  try {
    if (busy) {
      chrome.action.setBadgeBackgroundColor({ color: "#1a73e8" });
      chrome.action.setBadgeText({ text: "..." });
    } else if (hasErr) {
      chrome.action.setBadgeBackgroundColor({ color: "#c23030" });
      chrome.action.setBadgeText({ text: "!" });
    } else if (connected) {
      chrome.action.setBadgeBackgroundColor({ color: "#0f9960" });
      chrome.action.setBadgeText({ text: "ON" });
    } else {
      chrome.action.setBadgeText({ text: "" });
    }
  } catch (_) {}
}

importScripts("accounts.js", "store-identity.js", "stores.js", "login-status.js", "jd-accounts.js");
importScripts('jd-stores-worker.js');
importScripts('jd-guard.js','jd-query.js','jd-native.js','jd-dimension.js','jd-export.js','jd-inventory.js','jd-orders.js','jd-aftersales.js','jd-shop-insights.js','jd-business-stats.js','jd-api-probe.js','jd-worker.js');

async function probeBridgePort(p) {
  const r = await fetch(`http://127.0.0.1:${p}/hello?v=${VERSION}`, { headers: HEADERS, signal: AbortSignal.timeout(800) });
  if (!r.ok) {
    log("端口", p, "有服务但被拒绝或不是本机取数工具，状态", r.status);
    throw new Error("status:" + r.status);
  }
  const hello = await r.json();
  if (!/^[a-z]+-cli$/.test(hello.app || "")) {
    log("端口", p, "返回的应用名不匹配", hello.app);
    throw new Error("app_mismatch");
  }
  return { port: p, hello };
}

async function findBridge() {
  let hit = null;
  if (lastPort && PORTS.includes(lastPort)) {
    try { hit = await probeBridgePort(lastPort); } catch (_) {}
  }
  if (!hit) {
    const candidates = lastPort ? PORTS.filter((p) => p !== lastPort) : PORTS;
    try { hit = await Promise.any(candidates.map((p) => probeBridgePort(p))); } catch (_) { return null; }
  }
  const { port: p, hello } = hit;
  if (DEV_AUTO_RELOAD && hello.extension_build && hello.extension_build !== BUILD) {
    // 同一个新构建只重载一次：插件文件夹没换成新文件时，重载完还是旧的，反复重载会被 Chrome 停用
    const { triedBuild } = await chrome.storage.local.get("triedBuild");
    if (triedBuild !== hello.extension_build) {
      await chrome.storage.local.set({ triedBuild: hello.extension_build });
      log("开发版：发现新构建，重载自己"); chrome.runtime.reload(); return null;
    }
    log("开发版：重载过一次还是旧构建，插件文件夹没更新，不再重载");
  }
  lastPort = p;
  log("找到本机服务，端口", p, hello.app);
  state.app = hello.app;
  return `http://127.0.0.1:${p}`;
}

// 取数的「发射台」：平台域名下的一个页面，请求从这里发出（身份、cookie 和用户在网页里点的完全一样）。
// 平台整个页面很重、网络慢时要加载很久，所以不依赖用户已经打开的那个页面，而是自己开一个极轻的同域小文档
// （robots.txt，只有几十字节），用完自动关掉。
// 有的平台（万相台）打开任何页面都会先经过淘宝统一登录中转，回来时网址多一个参数，所以按前缀找、按域名验。
let helperTimer = null;
let inFlight = 0;   // 正在进行的请求数：有请求在跑时，发射台绝不能被关掉

class NotLanded extends Error {}
class PageNotOpened extends Error {}   // 辅助页面没打开（没加载完、空白页、错误页）：可能是一时的，重试一次

// 淘宝系的统一登录页：停在这些地址上才说明没登录
const LOGIN_HOSTS = ["login.taobao.com", "login.tmall.com", "login.1688.com", "login.m.taobao.com",
  "havanalogin.taobao.com", "passport.alibaba.com", "passport.taobao.com"];

function hostOf(url) {
  try { return new URL(url).host; } catch (_) { return ""; }
}

function isLoginPage(url) {
  try {
    const u = new URL(url);
    return LOGIN_HOSTS.includes(u.host) || /login/i.test(u.pathname);
  } catch (_) { return false; }
}

// 打开页面途中经过登录中转时，Chrome 可能把整个标签页换成新的（编号变了）：记下来，跟着换
const replacedBy = {};
chrome.tabs.onReplaced.addListener((added, removed) => { replacedBy[removed] = added; });

const helpers = {};   // 发射台 -> 自己开的标签页 ID（登录中转后网址可能变了，按地址找不到，所以记下来）

async function findExistingSiteTab(origin) {
  const tabs = await chrome.tabs.query({ url: origin + "/*" });
  const valid = tabs.filter((t) => !t.discarded && t.status === "complete" && t.url && t.url.startsWith(origin + "/") && !isLoginPage(t.url) && !t.url.endsWith("/robots.txt"));
  return valid.find((t) => t.active) || valid[0] || null;
}

async function launchTab(launchUrl) {
  const origin = new URL(launchUrl).origin;
  // 优先复用用户已打开的同域非登录页面（不限 active，且不纳入 helpers，空闲清理绝不关用户页面）
  const existing = await findExistingSiteTab(origin);
  if (existing) return existing;
  if (helpers[launchUrl]) {
    try {
      const t = await chrome.tabs.get(helpers[launchUrl]);
      if (!t.discarded && t.status === "complete" && t.url && t.url.startsWith(origin + "/")) return t;
    } catch (_) { /* 被用户关掉了 */ }
    delete helpers[launchUrl];
  }
  // 内存里的记录可能丢（Chrome 会回收空闲的 service worker）：按地址在所有标签页里找，能接管之前遗留的。
  const found = (await chrome.tabs.query({ url: launchUrl + "*" })).find((t) => !t.discarded && t.status === "complete");
  if (found) return found;
  let t;
  try {
    t = await chrome.tabs.create({ url: launchUrl, active: false });
  } catch (e) {
    // 有的浏览器（如 Codex 内置浏览器 Owl）不许插件开后台标签页：改开在前台
    log("后台标签页开不了，改在前台打开", String(e));
    t = await chrome.tabs.create({ url: launchUrl, active: true });
  }
  const tab = await waitLanded(t.id, origin);
  if (!tab || !tab.url || new URL(tab.url).origin !== origin) {
    try { await chrome.tabs.remove(tab ? tab.id : t.id); } catch (_) {}
    const where = tab && tab.url ? hostOf(tab.url) : "";
    // 只有真的停在登录页才算没登录；没加载完、空白页、错误页都可能是一时的，交给上层重试
    if (where && isLoginPage(tab.url)) {
      throw new NotLanded(`打开 ${origin} 时被带去了登录页（${where}）：这个浏览器里没有登录这个平台。`);
    }
    const blocked = where === "error.taobao.com" ? (new URL(tab.url).searchParams.get("error") || "未知原因") : "";
    const state = !tab ? "标签页不见了" : blocked ? `被淘宝拦到了错误页，原因：${blocked}` : where ? "停在了 " + where
      : tab.status === "complete" ? "25 秒内没有回到平台页面，多半停在淘宝登录页：在 Chrome 里打开它看看要不要登录" : "25 秒内没加载完";
    throw new PageNotOpened(`辅助页面 ${origin} 没有打开（${state}）`);
  }
  helpers[launchUrl] = tab.id;
  return tab;
}

// 等发射台加载完并停在平台自己的域名上（中途经过登录中转也算），最多 25 秒
// 停在别的网站上不动了（加载完 4 秒还没跳回来）就不再等：多半是登录页、错误页，不是登录中转。
// 插件没有读所有网址的权限，停在没登记的网站（如 login.taobao.com）时网址是空的：这种情况等满时限。
function waitLanded(tabId, origin, ms = 25000, settle = 4000) {
  return new Promise((resolve) => {
    const t0 = Date.now();
    let away = null;   // 加载完停在别处的那个网址，和从什么时候开始停着
    const tick = async () => {
      while (replacedBy[tabId]) tabId = replacedBy[tabId];
      let tab; try { tab = await chrome.tabs.get(tabId); } catch (_) {
        if (replacedBy[tabId]) return tick();
        await sleep(300);   // 替换事件可能晚一点到
        if (replacedBy[tabId]) return tick();
        return resolve(null);
      }
      const home = tab.url && tab.url.startsWith(origin + "/");
      if ((tab.status === "complete" && home) || Date.now() - t0 > ms) return resolve(tab);
      // 网址看不到（停在没登记的网站上，多半是淘宝登录中转）：不提前放弃，等满时限让它跳回来
      if (tab.status === "complete" && !home && tab.url) {
        if (!away || away.url !== tab.url) away = { url: tab.url, since: Date.now() };
        else if (Date.now() - away.since > settle) return resolve(tab);
      } else away = null;
      setTimeout(tick, 200);
    };
    tick();
  });
}

function scheduleClose() {   // 兜底发射台空闲 15 秒后静默关掉，不在用户浏览器里留下多余标签页
  clearTimeout(helperTimer);
  helperTimer = setTimeout(async () => {
    if (inFlight > 0) return scheduleClose();
    for (const launchUrl of Object.keys(SITES)) {
      const ids = new Set((await chrome.tabs.query({ url: launchUrl + "*" })).map((t) => t.id));
      if (helpers[launchUrl]) ids.add(helpers[launchUrl]);
      delete helpers[launchUrl];
      for (const id of ids) { try { await chrome.tabs.remove(id); } catch (_) {} }
    }
  }, 15000);
}

let silentRuleSeq = 19000;
async function silentWorkerFetch(job, site) {
  // 纯后台 Service Worker 直连只读接口（0 新开标签页）；遇到需要 SSO 登录中转、缺 XSRF 或异常响应时返回 null 自动降级走页面。
  const launchOrigin = new URL(job.launch).origin;
  const targetUrl = new URL(job.url);
  const method = job.method || "GET";
  const headers = {};
  if (method === "POST") {
    headers["Content-Type"] = "application/json";
    headers["Accept"] = "application/json, text/plain, */*";
    headers["X-Requested-With"] = "XMLHttpRequest";
    if (site.XSRF) {
      const xsrfCookie = await chrome.cookies.get({ url: launchOrigin + "/", name: site.XSRF });
      if (!xsrfCookie?.value) return null;   // 尚未在当前域种下 XSRF-TOKEN，交给页面完成一次 SSO 中转
      headers["X-XSRF-TOKEN"] = decodeURIComponent(xsrfCookie.value);
    }
  }
  const ref = site.REFERRER || (launchOrigin + "/");
  let ruleId = null;
  if (chrome.declarativeNetRequest?.updateSessionRules && chrome.tabs?.TAB_ID_NONE !== undefined) {
    ruleId = ++silentRuleSeq;
    if (silentRuleSeq > 19900) silentRuleSeq = 19000;
    const reqHeaders = [{ header: "referer", operation: "set", value: ref }];
    if (method === "POST" || targetUrl.origin !== launchOrigin) {
      reqHeaders.push({ header: "origin", operation: "set", value: launchOrigin });
    }
    try {
      await chrome.declarativeNetRequest.updateSessionRules({
        removeRuleIds: [ruleId],
        addRules: [{
          id: ruleId,
          priority: 1,
          condition: {
            requestDomains: [targetUrl.hostname],
            tabIds: [chrome.tabs.TAB_ID_NONE],
            initiatorDomains: [chrome.runtime.id],
          },
          action: { type: "modifyHeaders", requestHeaders: reqHeaders },
        }],
      });
    } catch (_) { ruleId = null; }
  }
  const startedAt = Date.now();
  const boundedSource = targetUrl.pathname === "/flow/v5/live/shop/source/tree/v3.json";
  try {
    const init = {
      method,
      credentials: "include",
      headers,
      signal: AbortSignal.timeout(boundedSource ? 45000 : 25000),
    };
    if (method === "POST") init.body = job.body || "{}";
    const r = await fetch(job.url, init);
    const blocked = () => ({
      error: "平台要求安全验证或限制了访问，本次任务已停止。请在官方页面检查状态，按提示处理后再手动发起。",
      security_verification: true,
      _pageTiming: { startedAt, finishedAt: Date.now() },
    });
    if (r.status === 403 || r.status === 429) return blocked();
    const text = await r.text();
    if (/"rgv587_flag"|\bRGV587_ERROR\b|\bFAIL_SYS_USER_VALIDATE\b|\bFAIL_SYS_TRAFFIC_LIMIT\b|安全验证|访问验证/i.test(text)) {
      return blocked();
    }
    if (r.redirected) {
      const landedHost = hostOf(r.url);
      if (isLoginPage(r.url) || landedHost === "error.taobao.com" || new URL(r.url).pathname.startsWith("/custom/login")) {
        return null;   // 触发跳转登录/排队，交由页面通道做标准 SSO 或准确报错
      }
    }
    if (r.status !== 200) return null;
    const trimmed = text.trim();
    const expectHtml = job.launch === "https://qn.taobao.com/robots.txt";
    // 无已知验证信号的 HTML 可能是普通登录或 SSO 中转。
    if (!expectHtml && trimmed.startsWith("<")) return null;
    // 校验典型需登录/需 SSO 刷新响应：回退页面通道以触发登录中转或准确报错
    if (!expectHtml && /"notLogin"\s*:\s*true|"FAIL_SYS_SESSION_EXPIRED"|"FAIL_SYS_TOKEN_EXOIRED"|"FAIL_SYS_ILLEGAL_ACCESS"|"NEED_LOGIN"/i.test(trimmed)) {
      return null;
    }
    const out = { status: r.status, text, _pageTiming: { startedAt, finishedAt: Date.now() }, _silentWorker: true };
    if (r.redirected) out.landed = r.url;
    return out;
  } catch (e) {
    if (boundedSource && ["TimeoutError", "AbortError"].includes(e.name)) {
      return { error: "官方实时来源请求45秒未返回，已终止并释放数据桥；不自动重试。", timeout: true, network: false, _pageTiming: { startedAt, finishedAt: Date.now() } };
    }
    return null;
  } finally {
    if (ruleId !== null) {
      try { await chrome.declarativeNetRequest.updateSessionRules({ removeRuleIds: [ruleId] }); } catch (_) {}
    }
  }
}

async function runInPage(job) {
  inFlight += 1;
  updateBadge();
  clearTimeout(helperTimer);
  try { return await runInPageInner(job); }
  finally { inFlight -= 1; updateBadge(); scheduleClose(); }
}

// 在发射台页面里执行的函数（运行在页面里，不能引用外面的变量）
function pageReadCookie(name) {
  const hit = document.cookie.split("; ").find((c) => c.startsWith(name + "="));
  return { value: hit ? hit.slice(name.length + 1) : "" };
}

async function pageFetch(u, method, body, referrer, xsrf) {
  const startedAt = Date.now();
  const boundedSource = new URL(u).pathname === '/flow/v5/live/shop/source/tree/v3.json';
  try {
    const init = { credentials: "include" };
    if (boundedSource) init.signal = AbortSignal.timeout(45000);
    if (method === "POST") {
      const headers = { "Content-Type": "application/json", "Accept": "application/json, text/plain, */*", "X-Requested-With": "XMLHttpRequest" };
      const hit = xsrf && document.cookie.split("; ").find((c) => c.startsWith(xsrf + "="));
      if (hit) headers["X-XSRF-TOKEN"] = decodeURIComponent(hit.slice(xsrf.length + 1));
      Object.assign(init, { method: "POST", headers, body: body || "{}" });
      if (referrer) init.referrer = referrer;
    }
    const r = await fetch(u, init);
    const out = { status: r.status, text: await r.text() };
    out._pageTiming = { startedAt, finishedAt: Date.now() };
    if (r.redirected) out.landed = r.url;   // 平台把请求转去了别的地址（登录页、排队页）
    return out;
  } catch (e) {
    if (boundedSource && ['TimeoutError','AbortError'].includes(e.name))
      return {error:'官方实时来源请求45秒未返回，已终止并释放数据桥；不自动重试。',timeout:true,network:false,_pageTiming:{startedAt,finishedAt:Date.now()}};
    // 跟着跳转失败（比如被转去 http 的排队页，被浏览器拦下）：不跟跳转再问一次，确认是不是被转走了
    try {
      const r2 = await fetch(u, { credentials: "include", redirect: "manual", method: method === "POST" ? "POST" : "GET",
                                  headers: method === "POST" ? { "Content-Type": "application/json" } : undefined,
                                  body: method === "POST" ? (body || "{}") : undefined });
      if (r2.type === "opaqueredirect") return { status: 0, text: "", redirectedAway: true };
    } catch (_) { /* 真的是网络问题 */ }
    return { error: String(e), network: true };
  }
}

async function runInPageInner(job) {
  const site = SITES[job.launch];
  if(job.sycm_market_context||job.sycm_market_observe){
    const u=new URL(job.url),tabs=await chrome.tabs.query({url:u.origin+u.pathname+'*'});
    const matching=tabs.filter(t=>{try{return !t.discarded&&new URL(t.url).pathname===u.pathname;}catch(_){return false;}});
    const visible=await chrome.tabs.query({url:u.origin+u.pathname+'*',active:true,lastFocusedWindow:true});
    const tab=matching.find(t=>visible.some(v=>v.id===t.id))||matching.find(t=>t.active)||matching[0];
    if(!tab)return {error:'请保持对应的生意参谋市场页面已打开；诊断不会创建或跳转页面。',notLanded:true};
    const [res]=await chrome.scripting.executeScript(job.sycm_market_observe?{target:{tabId:tab.id},world:'MAIN',func:pageSycmMarketObserve,args:[u.pathname,job.sycm_market_observe]}:{target:{tabId:tab.id},world:'MAIN',func:pageSycmMarketContext,args:[u.pathname]});
    return res?.result||{error:'Market context returned no result'};
  }
  if (job.cookie) {
    // 优先直接通过 chrome.cookies 静默读取（0 标签页）；HttpOnly 必须直读，普通令牌若读到直接返回，读不到再兜底开页触发登录中转
    const c = await chrome.cookies.get({ url: new URL(job.launch).origin + "/", name: job.cookie });
    if ((site.HTTPONLY || []).includes(job.cookie) || c?.value) {
      return { value: c ? c.value : "" };
    }
  }
  const canSilentFetch = !job.cookie && !job.bi_definition && !job.sycm_market_context && !job.sycm_market_observe;
  if (canSilentFetch) {
    // 若用户没开对应后台页，先尝试纯后台 Service Worker 静默直连（0 新开标签页）；
    // 若用户已经开着对应平台页面，直接复用该页面发请求（0 新开标签页且天然同域指纹）。
    const launchOrigin = new URL(job.launch).origin;
    const existingTab = await findExistingSiteTab(launchOrigin);
    if (!existingTab) {
      const silentOut = await silentWorkerFetch(job, site);
      if (silentOut) return silentOut;
    }
  }
  let last = null;
  for (let attempt = 0; attempt < 3; attempt++) {
    try {
      const tab = await launchTab(job.launch);
      const [res] = await chrome.scripting.executeScript(job.cookie
        ? { target: { tabId: tab.id }, world: "MAIN", args: [job.cookie], func: pageReadCookie }
        : job.bi_definition ? {target:{tabId:tab.id},world:"MAIN",func:pageQuickbiDefinition,args:[job.url,job.bi_statistics===true]}
        : { target: { tabId: tab.id }, world: "MAIN", func: pageFetch,
            args: [job.url, job.method || "GET", job.body || "", site.REFERRER || "", site.XSRF || ""] });
      const out = res && res.result;
      if (out && !out.network) return out;
      last = (out && out.error) || "页面没有返回结果";
    } catch (e) {
      if (e instanceof NotLanded) return { error: e.message, notLanded: true };   // 没登录或没权限：重试没用
      last = String(e);                 // 发射台可能被丢弃/关闭了：下一轮换一个新的
      // 页面打不开每次要等 25 秒：最多试两次，赶在命令行 60 秒超时之前把原因报回去
      if (e instanceof PageNotOpened && attempt >= 1) break;
    }
    log("请求失败，准备重试", attempt + 1, last);
    await sleep(1500 * (attempt + 1));
  }
  return { error: "请求失败（已重试）：" + last };
}

function browserInfo() {
  const m = /(Chrome|Edg)\/([\d.]+)/.exec(navigator.userAgent) || [];
  return `${m[1] === "Edg" ? "Edge" : "Chrome"} ${m[2] || ""}`.trim();
}

async function handle(job) {
  if(job.public_asset)return sycmFetchPublicAsset(job);
  if(job.store_request){
    try {return {id:job.id,stores:await listCurrentStores(job.store_request.platform || "")};}
    catch(e){return {id:job.id,error:String(e)};}
  }
  if (job.account) {   // 账号切换：只回账号名和昵称，不回 cookie
    try { return { id: job.id, account: await accountLocked(()=>handleAccount(job.account)) }; }
    catch (e) { return { id: job.id, error: String(e.message || e) }; }
  }
  if (!allowed(job)) return { id: job.id, error: "插件拒绝：只允许已登记平台的只读接口。" };
  if (job.launch === SHENGYIJING_LAUNCH) {
    try {
      const isExport = new URL(job.url).pathname === '/download.php';
      const response = await fetch(job.url, {method: 'GET', credentials: 'include', redirect: 'manual', cache: 'no-store', signal: AbortSignal.timeout(isExport ? 45000 : 25000)});
      if (response.type === 'opaqueredirect' || response.status === 401 || response.status === 403) {
        return {id: job.id, error: '生意经登录或验证状态有变化，请在原页面检查。'};
      }
      if (!response.ok || response.url !== job.url) return {id: job.id, error: `生意经详情页返回异常（${response.status}）。`};
      const bytes = await response.arrayBuffer();
      const contentType = response.headers.get('content-type') || '';
      if (isExport) {
        if (/text\/html/i.test(contentType) || bytes.byteLength > 25 * 1024 * 1024) {
          return {id: job.id, error: '生意经导出未返回有效 CSV，或文件超过数据桥容量。'};
        }
        const data = new Uint8Array(bytes);
        const chunks = [];
        const chunkSize = 24 * 1024;
        for (let offset = 0; offset < data.length; offset += chunkSize) {
          chunks.push(btoa(String.fromCharCode(...data.subarray(offset, offset + chunkSize))));
        }
        return {id: job.id, browser: browserInfo(), status: response.status, landed: response.url, export_base64: chunks.join('')};
      }
      const prefix = new TextDecoder().decode(bytes.slice(0, 4096));
      const charset = (contentType.match(/charset\s*=\s*["']?([\w-]+)/i) || prefix.match(/charset\s*=\s*["']?([\w-]+)/i))?.[1] || 'utf-8';
      return {id: job.id, browser: browserInfo(), status: response.status, landed: response.url, text: new TextDecoder(charset).decode(bytes)};
    } catch (_) {
      return {id: job.id, error: '无法读取生意经详情页，请核对数据桥版本、权限与登录状态。'};
    }
  }
  try { return { id: job.id, browser: browserInfo(), ...(await runInPage(job)) }; }
  catch (e) { return { id: job.id, error: "插件执行失败：" + String(e) }; }
}

async function loop() {
  if (running) return;
  running = true;
  log("开始探测本机服务");
  let misses = 0;
  try {
    while (true) {
      if (!base) base = await findBridge();
      if (!base) {
        state.connected = false;
        updateBadge();
        // 没有命令行在等：每 2 秒探一次本机端口（只访问 127.0.0.1，没有任何外网流量）。
        // 有平台页时持续发现新服务；没有平台页且空闲超过10分钟才退回闹钟。
        idleSince = idleSince || Date.now();
        if (Date.now() - idleSince > 10 * 60 * 1000) {
          // Background page timers may be throttled. Keep discovering while a
          // supported platform is open rather than relying on the 30s alarm.
          const patterns=[...Object.keys(SITES).map(url=>new URL(url).origin+'/*'),'https://jdsz.jd.com/*'];
          const tabs=await chrome.tabs.query({url:patterns});
          if(!tabs.length){idleSince=0;break;}
        }
        await sleep(2000);
        continue;
      }
      idleSince = 0;
      const t0 = Date.now();
      let r;
      try { r = await fetch(`${base}/next?wait=2&v=${VERSION}`, { headers: HEADERS,signal:AbortSignal.timeout(6000) }); }
      catch (_) { base = null; state.connected = false; updateBadge(); continue; }
      state.connected = true;
      updateBadge();
      if (r.status === 204) {
        // 正常情况下服务端会挂起约 2 秒才回 204；如果回得太快（对面不对劲），退避，绝不空转
        if (Date.now() - t0 < 1000) { misses += 1; await sleep(Math.min(5000, 500 * misses)); if (misses > 20) { base = null; state.connected = false; updateBadge(); break; } }
        else misses = 0;
        continue;
      }
      if (!r.ok) { base = null; state.connected = false; updateBadge(); continue; }
      misses = 0;
      const job = await r.json();
      log("收到任务", job.account ? "账号 " + job.account.op : job.cookie ? "读 " + job.cookie : (job.method || "GET") + " " + new URL(job.url).pathname);
      state.lastJob = Date.now(); state.jobs += 1; state.taskError = "";
      updateBadge();
      const out = await handle(job);
      if (out?.error) { state.lastError = String(out.error); state.taskError = String(out.error); }
      try {
        const delivered=await fetch(`${base}/result`, { method: "POST", headers: { ...HEADERS, "Content-Type": "text/plain" }, body: JSON.stringify(out),signal:AbortSignal.timeout(5000) });
        if(!delivered.ok){state.lastError='结果所属本机任务已结束：'+delivered.status;state.taskError=state.lastError;base=null;state.connected=false;}
      }
      catch (e) { state.lastError = String(e); state.taskError = String(e); base = null; state.connected = false; updateBadge(); continue; }
      updateBadge();
    }
  } finally { running = false; state.connected = false; updateBadge(); }
}

// 唤醒：每 30 秒一次的闹钟、平台页面每几秒发来的「心跳」、以及用户打开平台页面时
log("插件后台已启动，id =", chrome.runtime.id);
chrome.alarms.create("taobao-cli-poll", { periodInMinutes: 0.5 });
chrome.alarms.onAlarm.addListener((a) => { if (a.name === "taobao-cli-poll") {loop();jdBackgroundLoop();jdIdentityBackgroundLoop();} });
chrome.runtime.onMessage.addListener((msg, _s, reply) => {
  if (msg && msg.type === "tick") {loop();jdBackgroundLoop();jdIdentityBackgroundLoop();}
  if (msg && msg.type === "status") {
    reply({
      ...state,
      base,
      busy: inFlight > 0,
      jd: typeof jdState !== "undefined" ? { ...jdState } : null,
      jdIdentity: typeof jdIdentityState !== "undefined" ? { ...jdIdentityState } : null,
    });
  }
  if (msg && msg.type === "clear-errors") {
    state.taskError = ""; state.lastError = "";
    if (typeof jdState !== "undefined") { jdState.taskError = ""; jdState.lastError = ""; jdState.lastFailure = null; }
    if (typeof jdIdentityState !== "undefined") { jdIdentityState.taskError = ""; jdIdentityState.lastError = ""; }
    updateBadge();
    reply({ ok: true });
  }
  if(msg?.type==='login-status'){
    const operation=msg.scope==='jd' ? currentJDLoginStatus(!!msg.force) : currentLoginStatus(msg.scope,!!msg.force);
    operation.then(status=>reply({status}),error=>reply({error:String(error.message || error)}));
    return true;
  }
  if (msg && msg.type === "stores") {
    listCurrentStores(msg.platform || '').then(stores=>reply({stores}),error=>reply({error:String(error.message || error)}));
    return true;
  }
  if (msg && msg.type === "account") {   // 弹窗里的账号操作
    const run = accountLocked(()=>msg.op === "remove" ? accountRemove(msg.scope, msg.name) : handleAccount(msg));
    run.then((r) => reply({ ok: r }), (e) => reply({ error: String(e.message || e) }));
    return true;
  }
  if(msg?.type==='jd-account'){
    if(_s?.url!==chrome.runtime.getURL('popup.html')){reply({error:'京东账号管理仅允许本扩展弹窗'});return;}
    accountLocked(()=>handleJDAccount(msg)).then(ok=>reply({ok}),error=>reply({error:String(error.message || error)}));return true;
  }
});
chrome.cookies.onChanged?.addListener(change=>{if(/(^|\.)jd\.com$/.test(change.cookie.domain.replace(/^\./,'')))invalidateJDStatus();});
chrome.tabs.onRemoved?.addListener(()=>invalidateJDStatus());
chrome.tabs.onUpdated.addListener((_id,info,tab)=>{if(info.url || (info.status && tab.url?.startsWith('https://jdsz.jd.com/')))invalidateJDStatus();});
chrome.runtime.onStartup.addListener(()=>{loop();jdBackgroundLoop();jdIdentityBackgroundLoop();});
chrome.runtime.onInstalled.addListener(()=>{loop();jdBackgroundLoop();jdIdentityBackgroundLoop();});
// Worker reload/revival does not emit onStartup/onInstalled. Old content
// scripts may also be invalidated, so start discovery without their heartbeat.
loop();
jdBackgroundLoop();
jdIdentityBackgroundLoop();
chrome.tabs.onUpdated.addListener((_id, info, tab) => {
  if (info.status === "complete" && tab.url && Object.keys(SITES).some((u) => tab.url.startsWith(new URL(u).origin + "/"))) loop();
});
