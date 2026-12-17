/* Serialized in MAIN world. Capture only page-originated, registered requests. */
function jdNativeObserver(input) {
  const slot='__shopdataJDNativeObserver';
  const active=globalThis[slot];
  if(input.op==='clear'){
    if(active?.id===input.id){active.cleanup();delete globalThis[slot];}
    return {cleared:true};
  }
  function identity(){
    if(location.origin+location.pathname!==input.page)throw Object.assign(new Error('报表页面已变化'),{code:'page_unready'});
    const links=[...new Map([...document.querySelectorAll('a[href]')]
      .filter(a=>/^https:\/\/mall\.jd\.com\/index-\d+\.html(?:[?#].*)?$/.test(a.href) && (a.innerText || a.textContent || '').trim())
      .map(a=>[a.href.split(/[?#]/)[0],a])).values()];
    if(links.length!==1 || links[0].href.split(/[?#]/)[0]!=='https://mall.jd.com/index-'+String(input.store).replace('jd:mall:','')+'.html')throw Object.assign(new Error('页面店铺身份不匹配'),{code:'identity_unverified'});
    return {platform:'jd',store_key:input.store,name:(links[0].innerText || links[0].textContent).trim(),identity_kind:'page_mall_link',identity_anchor:links[0].href.split(/[?#]/)[0]};
  }
  if(input.op==='read'){
    identity();
    if(!active || active.id!==input.id)throw new Error('原生响应监听任务不存在或已超时');
    return {result:active.result,error:active.error || null,error_code:active.errorCode,diagnostics:active.diagnostics};
  }
  if(input.op!=='install')throw new Error('未知监听操作');
  if(active)throw new Error('已有原生取数任务，请等待完成');
  const registered={
    'https://jdsz.jd.com/szweb/view/tradeAnalysis/tradeSummary.html':'https://szgateway.jd.com/api/lowcode/tradeSummary/summary/getSummary.ajax',
    'https://jdsz.jd.com/szweb/view/product/productDetail.html':'https://szgateway.jd.com/api/lowcode/productDetail/table/productTable.ajax',
    'https://jdsz.jd.com/szweb/view/view-source/view-flow.html':'https://szgateway.jd.com/api/lowcode/flowSource/sourceTable/table.ajax'};
  if(registered[input.page]!==input.endpoint)throw new Error('接口未登记');
  const issued=Date.parse(input.requested_after);
  if(!Number.isFinite(issued) || issued>Date.now())throw new Error('任务时间无效');
  identity();
  const verified=new Date().toISOString(),started=Date.now();
  const stable=v=>Array.isArray(v)?'['+v.map(stable).join(',')+']':v && typeof v==='object'?'{'+Object.keys(v).sort().map(k=>JSON.stringify(k)+':'+stable(v[k])).join(',')+'}':JSON.stringify(v);
  function matchRequest(url,method,body,canAmend=false){
    try{
      if(new URL(url,location.origin).href!==input.endpoint || String(method).toUpperCase()!=='POST')return false;
      state.diagnostics.seen++;
      const payload=JSON.parse(body);
      if(!payload || Array.isArray(payload) || typeof payload!=='object')return false;
      const expectedIndicators=input.expected.indicators;
      const submittedIndicators=payload.indicators;
      const product=['sku','spu'].includes(input.expected.proType) && Array.isArray(expectedIndicators);
      const validIndicators=Array.isArray(submittedIndicators) &&
        submittedIndicators.every(indicator=>typeof indicator==='string' && indicator.length>0) &&
        new Set(submittedIndicators).size===submittedIndicators.length;
      const missingIndicators=product
        ? expectedIndicators.filter(indicator=>!validIndicators || !submittedIndicators.includes(indicator))
        : [];
      const fields=Object.keys(input.expected).filter(key=>{
        if(key==='indicators' && product && validIndicators && !missingIndicators.length)return false;
        return stable(payload[key])!==stable(input.expected[key]);
      });
      const extra=Object.keys(payload).filter(key=>!Object.hasOwn(input.expected,key)).length;
      if(!fields.length && !extra){state.diagnostics.matched++;return {body};}
      // A fresh SPU table POST can have an empty selection before its columns
      // render. Keep the page's transport and amend only the registered scope.
      if(canAmend && input.expected.proType==='spu' && input.expected.realtime===false &&
         product && expectedIndicators.length===4 && !extra && fields.length===1 && fields[0]==='indicators' &&
         (submittedIndicators===undefined || (Array.isArray(submittedIndicators) && !submittedIndicators.length))){
        state.diagnostics.matched++;
        return {body:JSON.stringify({...payload,indicators:expectedIndicators}),completedIndicators:true};
      }
      const closest=state.diagnostics.closest;
      if(!closest || fields.length+extra<closest.fields.length+closest.extra){
        const productMetrics=product?{missingIndicators,emptyIndicators:Array.isArray(submittedIndicators) && submittedIndicators.length===0}:{};
        state.diagnostics.closest={fields,extra,...productMetrics};
      }
      return false;
    }catch(_){return false;}
  }
  function requestIdentity(url,method){
    try{
      if(new URL(url,location.origin).href!==input.endpoint || String(method).toUpperCase()!=='POST')return true;
      identity();return true;
    }catch(error){state.error=String(error.message || error);state.errorCode=error.code;return false;}
  }
  const state={id:input.id,result:null,error:null,diagnostics:{seen:0,matched:0,closest:null}};
  const originalFetch=globalThis.fetch,proto=XMLHttpRequest.prototype,originalOpen=proto.open,originalSend=proto.send,requests=new WeakMap();
  function save(status,text,timestamp,match){
    if(globalThis[slot]!==state || state.result || Date.parse(timestamp)<Date.parse(verified))return;
    try{
      const actual=identity();
      if(typeof text!=='string' || !text.length || text.length>20000000)throw new Error('原生响应为空或超过20MB');
      if(!Number.isInteger(status) || status<100)throw new Error('原生请求尚未完成');
      state.result={status,text,identity:actual,identity_verified_at:verified,request_timestamp:timestamp,
        source:'native-page-response',capture_ms:Date.now()-started,
        ...(match.completedIndicators?{indicator_repair:'completed_empty_spu_indicators'}:{})};
    }catch(error){state.error=String(error.message || error);state.errorCode=error.code||'response_invalid';}
  }
  const wrappedFetch=function(resource,options){
    const timestamp=new Date().toISOString();
    let selected=Promise.resolve(false);
    let requestOptions=options;
    try{
      const url=typeof resource==='string' || resource instanceof URL?String(resource):resource.url;
      const method=options?.method || resource?.method || 'GET';
      const correctIdentity=requestIdentity(url,method);
      if(correctIdentity && options?.body!==undefined){
        const match=matchRequest(url,method,options.body,true);
        if(match?.completedIndicators)requestOptions={...options,body:match.body};
        selected=Promise.resolve(match);
      }else if(correctIdentity && resource?.clone && url===input.endpoint && method.toUpperCase()==='POST'){
        selected=resource.clone().text().then(body=>matchRequest(url,method,body),()=>false);
      }
    }catch(_){}
    const response=requestOptions===options?originalFetch.apply(this,arguments):originalFetch.call(this,resource,requestOptions);
    Promise.resolve(response).then(async value=>{
      const match=await selected;
      if(match){try{save(value.status,await value.clone().text(),timestamp,match);}catch(error){state.error=String(error);}}
    },()=>{}).catch(()=>{});
    return response;
  };
  const wrappedOpen=function(method,url){requests.set(this,{method,url});return originalOpen.apply(this,arguments);};
  const wrappedSend=function(body){
    const info=requests.get(this);
    const match=info && requestIdentity(info.url,info.method) && matchRequest(info.url,info.method,body,true);
    if(match){
      const timestamp=new Date().toISOString();
      this.addEventListener('loadend',()=>{
        try{save(this.status,this.responseType==='json'?JSON.stringify(this.response):this.responseType==='' || this.responseType==='text'?this.responseText:null,timestamp,match);}catch(error){state.error=String(error);}
      },{once:true});
    }
    return match?.completedIndicators?originalSend.call(this,match.body):originalSend.apply(this,arguments);
  };
  let timer;
  state.cleanup=()=>{
    clearTimeout(timer);
    if(globalThis.fetch===wrappedFetch)globalThis.fetch=originalFetch;
    if(proto.open===wrappedOpen)proto.open=originalOpen;
    if(proto.send===wrappedSend)proto.send=originalSend;
    state.result=null;
  };
  globalThis[slot]=state;globalThis.fetch=wrappedFetch;proto.open=wrappedOpen;proto.send=wrappedSend;
  timer=setTimeout(()=>{if(globalThis[slot]===state){state.cleanup();delete globalThis[slot];}},Math.min(130000,Math.max(10,Number(input.timeout_ms)||120000)));
  return {identity_verified_at:verified,identity:identity()};
}
if(typeof module!=='undefined')module.exports={jdNativeObserver};
