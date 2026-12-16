/* JD scheduler independent of the original Taobao bridge loop. No API replay. */
// Retain at most one owned, successfully read product page for the next
// dimension. The observer, store checks and query are always run afresh.
let jdIdleProduct=null;
async function takeProductPage(store,page){
  const idle=jdIdleProduct;
  if(!idle)return null;
  clearTimeout(idle.timer);
  jdIdleProduct=null;
  try{
    const tab=await chrome.tabs.get(idle.id);
    if(idle.store===store&&idle.page===page&&Date.now()<idle.until&&!tab.active&&!tab.pinned&&
       !tab.pendingUrl&&!tab.discarded&&!tab.frozen&&tab.url?.split(/[?#]/)[0]===page)return tab;
  }catch(_){}
  await closeJDBackground(idle.id,idle.page);
  return null;
}
function retainProductPage(store,page,id){
  const idle={store,page,id,until:Date.now()+60000};
  jdIdleProduct=idle;
  idle.timer=setTimeout(()=>{
    if(jdIdleProduct!==idle)return;
    jdIdleProduct=null;
    closeJDBackground(idle.id,page);
  },60000);
}
async function runJDNativeJob(job,options={}) {
  const contracts=await (await fetch(chrome.runtime.getURL('report-contracts.json'))).json();
  const contract=contracts[job.report_key];
  if(!contract || job.transport!=='background-native')throw new Error('未登记的京东后台任务');
  const expected=reportRequest(job,contract.template,contract);
  if(job.expected_store?.platform!=='jd' || !/^jd:mall:\d+$/.test(job.expected_store.store_key) || !Number.isFinite(Date.parse(job.requested_after)))throw new Error('后台取数必须指定店铺和任务时间');
  const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  async function execute(tabId,func,args){
    let timer;
    try{
      const result=await Promise.race([chrome.scripting.executeScript({target:{tabId},world:'MAIN',injectImmediately:true,func,args}),
        new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('报表页面执行超时：'+func.name)),5000);})]);
      if(!result?.length || result[0].result===undefined)throw new Error('报表页面未返回结果：'+func.name);
      return result[0].result;
    }finally{clearTimeout(timer);}
  }
  const isProduct=['products-sku','products-spu'].includes(job.report_key);
  const owned=isProduct?await takeProductPage(job.expected_store.store_key,contract.page):null;
  let tab,createdTab=null,diagnostics=[],wrongIdentity=false;
  for(let pass=0;pass<2 && !tab;pass++){
    const discoveryStarted=Date.now();
    do{
      const tabs=await chrome.tabs.query({url:contract.page+'*'});
      const matching=tabs.filter(item=>(!isProduct||!item.active)&&item.url?.split(/[?#]/)[0]===contract.page);
      if(!matching.length && pass===0)break;
      diagnostics=[];
      const candidates=await Promise.all(matching.map(async candidate=>{
        if(candidate.discarded){diagnostics.push('标签'+candidate.id+'已休眠');return null;}
        try{
          const actual=await execute(candidate.id,readJDIdentity,[new URL(contract.page).pathname]);
          if(sameStore(job.expected_store,actual))return candidate;
          if(actual?.store_key)wrongIdentity=true;
          diagnostics.push('标签'+candidate.id+'：'+(actual?.store_key?'店铺不符':'身份DOM尚未就绪'));return null;
        }catch(error){diagnostics.push('标签'+candidate.id+'：'+String(error.message || error));return null;}
      }));
      tab=candidates.filter(Boolean).sort((a,b)=>Number(b.id===owned?.id)-Number(a.id===owned?.id)||Number(!!b.active)-Number(!!a.active) || a.id-b.id)[0];
      if(tab)break;
      await delay(400);
    }while(Date.now()-discoveryStarted<12000);
    if(!tab && pass===0 && !wrongIdentity){createdTab=await chrome.tabs.create({url:contract.page,active:false});}
    else if(!tab)break;
  }
  if(owned&&owned.id!==tab?.id)await closeJDBackground(owned.id,contract.page);
  if(owned&&owned.id===tab?.id)createdTab=owned;
  if(!tab){if(createdTab)await closeJDBackground(createdTab.id,contract.page);throw Object.assign(new Error('无法核验指定店铺报表页：'+contract.page+'；'+diagnostics.join('；')),{code:wrongIdentity?'identity_unverified':'page_unready'});}
  const input={id:job.id,page:contract.page,endpoint:contract.endpoint,expected,store:job.expected_store.store_key,requested_after:job.requested_after,timeout_ms:125000};
  const actions=[],started=Date.now();
  async function step(name){
    const value=await execute(tab.id,nativeQueryAction,[{key:job.report_key,expected,step:name,store:job.expected_store.store_key}]);
    actions.push(name);return value;
  }
  const settle=()=>delay(options.settleMs ?? 500);
  let installed=false,handedOff=false,failureCode='page_unready';
  try{
    await execute(tab.id,jdNativeObserver,[{...input,op:'install'}]);installed=true;
    await step('inspect');
    failureCode='dimension_unverified';
    await waitForJDDimension(step, settle, job.report_key);
    failureCode='date_filter_failed';
    await step('alternate');await settle();
    if(job.is_yesterday)await step('yesterday');
    else {await step('calendar');await settle();await step('date-cell');}
    await settle();await step('compare');
    await waitForJDReportDate(step, settle, expected.startDate);
    failureCode='page_execution_failed';
    if(isProduct){
      const observed=await execute(tab.id,jdNativeObserver,[{...input,op:'read'}]);
      if(observed.error)throw Object.assign(new Error(observed.error),{code:observed.error_code});
      if(!observed.result && !observed.diagnostics?.matched){
        await step('product-submit');
        await delay(1000);
        const submitted=await execute(tab.id,jdNativeObserver,[{...input,op:'read'}]);
        if(submitted.error)throw Object.assign(new Error(submitted.error),{code:submitted.error_code});
        if(!submitted.result && !submitted.diagnostics?.matched){
          await refreshJDProductTable(step, ()=>delay(800));
        }
      }
    }
    if(job.report_key==='traffic-level2'){
      await settle();await step('sources');await settle();
      if((await step('source-count')).count<=2){await step('sources');await settle();}
    }
    let captureDiagnostics;
    const captureStarted=Date.now();
    while(Date.now()-started<120000){
      const response=await execute(tab.id,jdNativeObserver,[{...input,op:'read'}]);
      if(response.error)throw Object.assign(new Error(response.error),{code:response.error_code});
      captureDiagnostics=response.diagnostics;
      if(response.result){
        const dictionary=job.report_key.startsWith('traffic-')?await execute(tab.id,readJDDimensionCapture,[]):null;
        const after=await execute(tab.id,readJDIdentity,[new URL(contract.page).pathname]);
        if(!sameStore(job.expected_store,after) || !sameStore(job.expected_store,response.result.identity))throw Object.assign(new Error('取数期间店铺变化'),{code:'identity_unverified'});
        handedOff=true;
        return {...response.result,source_dictionary:dictionary,temporary_tab:createdTab?.id || null,identity:{...after,tab_id:tab.id},query_actions:actions,transport:'background-native'};
      }
      if(isProduct && Date.now()-captureStarted>=8000 && !captureDiagnostics?.matched &&
         captureDiagnostics?.emptyScopedIndicators>=2){
        throw Object.assign(new Error('目标商品报表请求的指标列表为空，请检查指标配置。需要完整数据时可使用官方商品导出。'),
          {code:'indicators_unverified'});
      }
      await delay(300);
    }
    const closest=captureDiagnostics?.closest;
    const dimension=expected.proType?'；已核验商品维度 '+expected.proType.toUpperCase():'';
    const captureState=captureDiagnostics
      ? '；已观察同接口请求 '+captureDiagnostics.seen+' 条，参数匹配 '+captureDiagnostics.matched+' 条'
      : '';
    const difference=closest?'；最接近的请求不符字段 '+(closest.fields.join('、') || '无')+'，额外字段 '+closest.extra+' 个':'';
    const missing=closest?.emptyIndicators?'；商品表请求的指标列表为空，请检查商智商品明细的指标设置':
      closest?.missingIndicators?.length?'；缺少登记指标 '+closest.missingIndicators.join('、'):'';
    failureCode=productCaptureFailure(captureDiagnostics);
    throw new Error('120秒内未捕获匹配的网页原生响应'+dimension+captureState+difference+missing+'；未读取旧记录');
  }catch(error){
    if(isProduct&&!error.code)error.code=failureCode;
    throw error;
  }finally{
    if(installed)try{await execute(tab.id,jdNativeObserver,[{...input,op:'clear'}]);}catch(_){}
    if(createdTab&&isProduct&&handedOff&&!options.keepCreatedTab)
      retainProductPage(job.expected_store.store_key,contract.page,createdTab.id);
    else if(createdTab&&(!options.keepCreatedTab||!handedOff))await closeJDBackground(createdTab.id,contract.page);
  }
}

function productCaptureFailure(diagnostics){
  if(diagnostics?.matched)return 'response_timeout';
  if(diagnostics?.closest?.missingIndicators?.length)return 'indicators_unverified';
  return diagnostics?.seen?'request_scope_mismatch':'request_not_observed';
}

let jdLoopRunning=false;
const jdState={connected:false,running:false,jobs:0,lastJobAt:0,lastError:'',taskError:'',lastFailure:null,lastJob:null};
async function jdBackgroundLoop(){
  if(jdLoopRunning)return;
  jdLoopRunning=true;
  const base='http://127.0.0.1:47922',headers={'X-Dmp-Bridge':chrome.runtime.id};
  const notifyBadge=()=>{if(typeof updateBadge==='function')updateBadge();};
  let idleSince=0;
  try{
    let connected=false;
    for(;;){
      try{
      if(!connected){
        const hello=await fetch(base+'/hello?v='+chrome.runtime.getManifest().version,{headers,signal:AbortSignal.timeout(1500)});
        if(!hello.ok || (await hello.json()).app!=='jd-cli')throw new Error('京东本机服务尚未就绪');
        connected=true;jdState.connected=true;idleSince=0;notifyBadge();
      }
      const response=await fetch(base+'/next?wait=2&transport=background-native&v='+chrome.runtime.getManifest().version,{headers,signal:AbortSignal.timeout(4000)});
      // Empty is not disconnected. Inactive page timers may only tick every
      // thirty seconds; keep this worker alive to receive the next MCP job.
      if(response.status===204)continue;
      if(!response.ok)throw new Error('京东任务领取失败：'+response.status);
      const job=await response.json();
      jdState.running=true;jdState.lastJob=job.id;jdState.lastJobAt=Date.now();jdState.jobs+=1;jdState.lastError='';jdState.taskError='';jdState.lastFailure=null;
      notifyBadge();
      let out;
      try{out=await (['api-probe','registered-api'].includes(job.operation)?runJDApiProbeJob(job):job.operation==='official-export'?runJDExportJob(job):runJDNativeJob(job));}
      catch(error){
        out={error:String(error.message || error)};
        if(error.code)out.error_code=error.code;
        jdState.lastError=out.error;
        jdState.taskError=out.error;
        jdState.lastFailure={at:Date.now(),report:job.probe_key || job.report_key,id:job.id};
      }
      const delivered=await fetch(base+'/result',{method:'POST',headers:{...headers,'Content-Type':'text/plain'},body:JSON.stringify({id:job.id,...out}),signal:AbortSignal.timeout(5000)});
      jdState.running=false;
      if(!delivered.ok){jdState.taskError='京东结果回传失败：'+delivered.status;jdState.lastFailure={at:Date.now(),report:job.probe_key || job.report_key,id:job.id};notifyBadge();throw new Error(jdState.taskError);}
      notifyBadge();
      }catch(error){
        connected=false;jdState.connected=false;jdState.running=false;jdState.lastError=String(error.message || error);notifyBadge();
        // A command's subprocess disappears on completion. Discover its
        // replacement directly; never re-execute an already submitted job.
        const tabs=await chrome.tabs.query({url:'https://jdsz.jd.com/*'});
        if(!tabs.length){
          idleSince=idleSince || Date.now();
          if(Date.now()-idleSince>120000)break;
          await sleep(1500);
          continue;
        }
        idleSince=0;
        await sleep(1000);
      }
    }
  }catch(error){jdState.lastError=String(error.message || error);}
  finally{jdState.connected=false;jdState.running=false;jdLoopRunning=false;notifyBadge();}
}
