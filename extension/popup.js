// 命令行打招呼时报的名字 -> 平台（显示「正在服务」哪个工具）
const TOOLS = [
  ["jd-cli", "京东商智", "店铺经营与报表数据"],
  ["stores-cli", "店铺身份识别", "京东商智与生意参谋"],
  ["sycm-cli", "生意参谋", "店铺经营数据"],
  ["alimama-cli", "万相台", "广告报表、在投计划（只读）"],
  ["qianniu-cli", "千牛", "评价、商品、物流"],
  ["dmp-cli", "达摩盘", "人群资产、画像"],
  ["alibaba-cli", "1688", "订单统计"],
  ["alisycm-cli", "1688", "生意参谋"],
  ["voc-cli", "taobao-voc", "竞品评价、问大家（买家账号）"],
];

document.getElementById('version').textContent='v'+chrome.runtime.getManifest().version;
function renderBridgeStatus() {
  chrome.runtime.sendMessage({ type: "status" }, (st) => {
    const el = document.getElementById("s");
    el.textContent = "";
    if (chrome.runtime.lastError || !st) { el.textContent = "后台未响应，请在扩展程序页重新加载本插件。"; return; }
    const box = document.createElement("div");
    box.className = "status-box";
    const aliName = (TOOLS.find((t) => t[0] === st.app) || [st.app, st.app || "阿里系"])[1];
    const channels = [
      {
        label: "京东数据",
        busy: !!st.jd?.running,
        connected: !!st.jd?.connected,
        jobs: st.jd?.jobs || 0,
        err: st.jd?.taskError || "",
        failure: st.jd?.lastFailure,
        detail: st.jd?.running ? "取数中…" : st.jd?.connected ? "已连接本机服务" : "待命",
      },
      {
        label: "阿里通道",
        busy: !!st.busy,
        connected: !!st.connected,
        jobs: st.jobs || 0,
        err: st.taskError || "",
        detail: st.busy ? `${aliName}取数中…` : st.connected ? `已连接：${aliName}` : "待命",
      },
    ];
    for (const ch of channels) {
      const line = document.createElement("div");
      line.className = "status-line";
      const dot = document.createElement("span");
      dot.className = "dot " + (ch.busy ? "busy" : ch.connected ? "on" : "");
      const text = document.createElement("span");
      text.className = "n";
      text.textContent = `${ch.label}：${ch.detail}`;
      const cnt = document.createElement("small");
      cnt.textContent = ch.jobs ? `已领取 ${ch.jobs}` : "";
      line.append(dot, text, cnt);
      box.append(line);
    }
    const errs = channels.filter((c) => c.err).map((c) => {
      const context = c.failure
        ? ' [' + [new Date(c.failure.at).toLocaleString(), c.failure.report, c.failure.id].filter(Boolean).join(' · ') + ']'
        : '';
      return c.label + context + '：' + c.err;
    });
    if (errs.length) {
      const errBox = document.createElement("div");
      errBox.className = "err-box";
      const errText = document.createElement("span");
      errText.textContent = "最近异常：" + errs.join("；");
      errBox.append(errText, button("清除", () => {
        chrome.runtime.sendMessage({ type: "clear-errors" }, () => renderBridgeStatus());
      }));
      box.append(errBox);
    }
    el.append(box);
  });
}
renderBridgeStatus();

// ---- 账号切换 ----
const ACCOUNT_SCOPES = ['taobao'];
const accMsg = (text) => { document.getElementById("msg").textContent = text || ""; };
const askBg = (msg) => new Promise((ok) => {
  const timer=setTimeout(()=>ok({error:'后台响应超时，请重新加载扩展后再试。'}),msg.op==='check' ? 60000 : 8000);
  chrome.runtime.sendMessage({ type: "account", ...msg }, result=>{
    clearTimeout(timer);
    const error=chrome.runtime.lastError;
    ok(error ? {error:error.message} : result);
  });
});

const JD_PAGE='https://jdsz.jd.com/szweb/view/tradeAnalysis/tradeSummary.html';
const SYCM_PAGE='https://sycm.taobao.com/portal/home.htm';
async function openJD(tabId){
  if(tabId){try{await chrome.tabs.update(tabId,{active:true});return;}catch(_){} }
  await chrome.tabs.create({url:JD_PAGE});
}

async function openSYCM() {
  const tabs = await chrome.tabs.query({url:SYCM_PAGE+'*', currentWindow:true});
  const tab = tabs.find(candidate => !candidate.discarded);
  if (tab?.id != null) {
    try { await chrome.tabs.update(tab.id, {active:true}); return; } catch (_) {}
  }
  await chrome.tabs.create({url:SYCM_PAGE});
}
let jdRequest=0;
function askJD(op,extra={}){
  return new Promise(resolve=>{
    const timer=setTimeout(()=>resolve({error:'京东账号状态读取超时，稍后重试。'}),15000);
    chrome.runtime.sendMessage({type:'jd-account',op,...extra},result=>{
      clearTimeout(timer);const error=chrome.runtime.lastError;
      resolve(error?{error:error.message}:result);
    });
  });
}
async function renderJD(force=false){
  const request=++jdRequest;
  const box=document.getElementById('jd-stores');
  let cached=[];
  try{const data=await chrome.storage.local.get(['jdPopupAccounts','jdLastStores']);cached=data.jdPopupAccounts || (data.jdLastStores || []).map(x=>({...x,active:true}));}catch(_){}
  if(request!==jdRequest)return;
  function draw(accounts,status){
    box.textContent='';
    for(const account of accounts){
      const row=document.createElement('div');row.className='row';
      const state=status?.uid?accountState(status,account.uid):{state:status?.state || 'checking',label:status?.state==='offline'?'未登录':status?.state==='unknown'?'待确认':'核验中',detail:status?.detail};
      const displayName=account.store_key && account.name===account.uid && account.nick ? account.nick : account.name;
      const name=document.createElement('span');name.className=state.state==='online'?'n cur':'n';name.textContent=displayName;name.title=displayName;
      row.append(name);
      if(status?.uid && status.uid!==account.uid && account.uid)row.append(button('切换',async()=>{
        const result=await askJD('use',{name:account.name});
        if(result.error){accMsg(result.error);return;}
        accMsg('已切换京东账号，正在打开商智核验店铺。');await openJD();await renderJD(true);
      }));
      const remove=button('删除',async()=>{
        if(!confirm(`删除存下的「${account.name}」？浏览器里现在的登录不受影响。`))return;
        const result=await askJD('remove',{name:account.name});
        if(result.error){accMsg(result.error);return;}
        accMsg('已删除本机账号存档，当前登录不受影响。');await renderJD();
      });
      remove.disabled=!account.uid;
      remove.className='button-delete';
      row.append(remove,statusDot(state));
      box.append(row);
    }
    if(!accounts.length){const empty=document.createElement('small');empty.textContent='暂无已保存的京东账号';box.append(empty);}
    const addRow=document.createElement('div');addRow.className='row';
    const add=button('添加账号',async()=>{
      add.disabled=true;accMsg('正在保存当前账号…');
      try{const result=await askJD('fresh');if(result.error){accMsg(result.error);return;}
        await chrome.tabs.create({url:result.ok.loginUrl});window.close();
      }catch(error){accMsg(String(error));}finally{add.disabled=false;}
    });
    const openBtn=button('打开商智',async()=>{
      const active=accounts.find(a=>a.active && a.tab_id);
      await openJD(active?.tab_id);window.close();
    });
    openBtn.className='button-link';
    addRow.append(add,openBtn);box.append(addRow);
  }
  draw(cached,{state:'checking',detail:'正在核验当前账号，账号名称与状态分开显示'});
  const result=await askJD('list',{force});
  if(request!==jdRequest)return;
  if(result?.ok){
    const accounts=result.ok.accounts || [];
    draw(accounts,result.ok.status);
    await chrome.storage.local.set({jdPopupAccounts:accounts.map(({name,nick,uid,active,store_key,tab_id})=>({name,nick,uid,active,store_key,tab_id}))});
  }else draw(cached,{state:'unknown',detail:result?.error || '暂时无法确认账号状态'});
}

function button(text, onClick) {
  const b = document.createElement("button");
  b.textContent = text;
  b.addEventListener("click", onClick);
  return b;
}

let checking = false;
const loginStates={};
const loginPending=new Set();
function statusDot(status) {
  const d = document.createElement("span");
  d.className = "st " + (status.state==='online'?'on':'');
  d.title = status.detail || status.label;
  d.setAttribute('aria-label',status.label);
  const group=document.createElement('span');group.className='row';
  const label=document.createElement('small');label.textContent=status.label;
  group.append(d,label);return group;
}
function loadLoginState(scope,force=false){
  if(loginPending.has(scope))return;
  loginPending.add(scope);
  chrome.runtime.sendMessage({type:'login-status',scope,force},result=>{
    const error=chrome.runtime.lastError;
    loginStates[scope]=error || result?.error || !result?.status ? {state:'unknown',uid:null,detail:error?.message || result?.error || '后台没有返回状态'} : result.status;
    loginPending.delete(scope);
    renderAccounts().catch(e=>accMsg(String(e)));
  });
}

async function renderAccounts() {
  const res = await askBg({ op: "list" });
  const box = document.getElementById("accounts");
  box.textContent = "";
  if (!res || res.error) { accMsg(res ? res.error : "后台没有响应"); return; }
  // 弹窗仅展示淘宝/天猫；其他平台的底层账号存档保持不变。
  for (const scope of ACCOUNT_SCOPES) {
    const cur = res.ok.current[scope];
    if (!cur) continue;
    const sec = document.createElement("div");
    sec.className = "acc";
    const h = document.createElement("h2");
    h.textContent = `${cur.label}账号`;
    sec.append(h);
    if(!loginStates[scope])loadLoginState(scope);
    const saved = cur.loggedIn && res.ok.scopes[scope].some((a) => a.uid === cur.uid);
    if (!saved) {   // 存过的账号用绿色名字表示「现在用的是它」；没存过或没登录才单独写一行
      const now = document.createElement("div");now.className='row';
      const label=document.createElement('span');label.className='n';
      label.textContent=cur.loggedIn ? `当前账号：${cur.nick || cur.uid}（未保存）` : '当前没有登录账号';
      const status=accountState(loginStates[scope],cur.uid);
      if(status.state==='online')label.classList.add('cur');
      now.append(label,statusDot(status));
      sec.append(now);
    }
    for (const a of res.ok.scopes[scope]) {
      const row = document.createElement("div");
      row.className = "row";
      const n = document.createElement("span");
      const state=accountState(loginStates[scope],a.uid);
      n.className = "n" + (state.state==='online' ? " cur" : "");
      n.textContent = a.name;
      n.title = a.nick;
      row.append(n);
      if (state.state==='offline' && a.active && state.detail) {
        const w = document.createElement("small");
        w.className = "bad";
        w.textContent = state.detail.split("（")[0];
        row.append(w);
      }
      if (state.state==='offline' && a.active) row.append(button("重新登录", async () => {
        // 掉线的账号：把现在的登录先存好、从浏览器里收起来，再打开登录页；登录的还是这个号，插件会自动把它的存档换成新的登录
        const r = await askBg({ op: "fresh", scope });
        if (r && r.error) { accMsg(r.error); return; }
        chrome.tabs.create({ url: r.ok.loginUrl });
        window.close();
      }));
      else if (!a.active) row.append(button("切换", async () => {
        accMsg("正在切换…");
        const r = await askBg({ op: "use", scope, name: a.name });
        accMsg(r && r.error ? r.error : `已换成「${a.name}」，刷新后台页面后生效。`);
        delete loginStates[scope];renderAccounts();
      }));
      const remove=button("删除", async () => {
        if (!confirm(`删除存下的「${a.name}」？浏览器里现在的登录不受影响。`)) return;
        const r = await askBg({ op: "remove", scope, name: a.name });
        accMsg(r && r.error ? r.error : "");
        renderAccounts();
      });
      remove.className='button-delete';
      row.append(remove);
      row.append(statusDot(state));
      sec.append(row);
    }
    {
      // 与京东一致：先保存当前账号，再打开对应平台登录页。
      const row = document.createElement("div");
      row.className = "row";
      const add=button(cur.loggedIn ? "添加账号" : "去登录", async () => {
        add.disabled=true;
        try {
          if (!cur.loggedIn) {
            await chrome.tabs.create({url:'https://login.taobao.com/'});
            window.close();
            return;
          }
          accMsg('正在保存当前账号…');
          const r = await askBg({ op: "fresh", scope });
          if (r && r.error) { accMsg(r.error); return; }
          await chrome.tabs.create({ url: r.ok.loginUrl });
          window.close();
        } catch(error) { accMsg(String(error)); }
        finally { add.disabled=false; }
      });
      const open=button("打开生参", async () => {
        try { await openSYCM(); window.close(); }
        catch(error) { accMsg(String(error)); }
      });
      open.className='button-link';
      row.append(add,open);
      sec.append(row);
    }
    if (cur.loggedIn && !saved) {
      const row = document.createElement("div");
      row.className = "row";
      const input = document.createElement("input");
      input.type = "text";
      input.placeholder = `给现在这个账号起个名字，如「主店」`;
      row.append(input, button("保存", async () => {
        const r = await askBg({ op: "save", scope, name: input.value });
        accMsg(r && r.error ? r.error : `已保存为「${r.ok.name}」。`);
        renderAccounts();
      }));
      sec.append(row);
    }
    box.append(sec);
  }
}

async function checkAccounts() {
  if(checking)return;
  const control=document.getElementById('accounts-check');
  control.disabled=true;
  checking = true;
  try {
    renderBridgeStatus();
    await renderAccounts();
    for(const scope of ACCOUNT_SCOPES){delete loginStates[scope];loadLoginState(scope,true);}
    await renderJD(true);
  } finally {
    checking = false;
    control.disabled=false;
    await renderAccounts();
  }
}
document.getElementById('accounts-check').addEventListener('click',()=>checkAccounts().catch(e=>accMsg(String(e))));
renderAccounts().catch(e=>accMsg(String(e)));
renderJD().catch(e=>accMsg(String(e)));
