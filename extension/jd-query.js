/* Serialized into the inspected page. Only operates observed, read-only UI controls. */
function nativeQueryAction({key,expected,step,store}) {
  const paths={overview:'/szweb/view/tradeAnalysis/tradeSummary.html',
    'products-sku':'/szweb/view/product/productDetail.html','products-spu':'/szweb/view/product/productDetail.html',
    'traffic-level1':'/szweb/view/view-source/view-flow.html','traffic-level2':'/szweb/view/view-source/view-flow.html'};
  if(!paths[key] || location.origin!=='https://jdsz.jd.com' || location.pathname!==paths[key])throw new Error('不是任务要求的报表页');
  const anchors=[...new Set([...document.querySelectorAll('a[href]')].filter(a=>/^https:\/\/mall\.jd\.com\/index-\d+\.html(?:[?#].*)?$/.test(a.href) && (a.innerText || a.textContent || '').trim()).map(a=>a.href.split(/[?#]/)[0]))];
  if(anchors.length!==1 || anchors[0]!=='https://mall.jd.com/index-'+String(store).replace('jd:mall:','')+'.html')throw new Error('操作前店铺身份不符');
  if(!expected || !/^\d{4}-\d{2}-\d{2}$/.test(expected.startDate) || expected.endDate!==expected.startDate || expected.compareType!=='hb')throw new Error('仅支持已登记单日环比任务');
  const visible=e=>e.getClientRects().length>0;
  const select=selector=>[...document.querySelectorAll(selector)].filter(visible);
  function one(selector){const nodes=select(selector);if(nodes.length!==1)throw new Error('查询控件缺失或不唯一：'+selector);return nodes[0];}
  function click(selector){const node=one(selector);node.click();return {clicked:true};}
  const dateSelector=value=>'[data-component-name="ComboDatePicker"][data-event-content="当前时间_'+value+'"]';
  const selected=node=>node.classList.contains('jmt-combo-date-picker-list-tag-select');
  function inspectScope({allowAttention=false}={}){
    const channelRows=select('.jmt--form-item-main').filter(row=>row.querySelector('label')?.textContent.trim()==='渠道');
    const channel=channelRows.length===1?channelRows[0].querySelector('.jmt-selector')?.getAttribute('value'):null;
    if(channel!==expected.channel)throw new Error('渠道未确认或不匹配，停止自动查询：'+channel);
    if(select('input[type="text"],input:not([type]),textarea').some(e=>e.value?.trim()))throw new Error('存在商品ID、SPU或关键词筛选，请先清空后重试');
    if(!allowAttention && select('input[type="checkbox"]').some(e=>e.checked && e.closest('label')?.textContent.includes('仅看关注')))throw new Error('仅看关注商品已开启');
    return {channel};
  }
  if(step==='inspect')return inspectScope();
  if(step==='dimension'){
    if(!key.startsWith('products-'))return {ready:true};
    const dimension=key==='products-spu'?'SPU':'SKU';
    const node=one('[role="tab"][data-event-content="'+dimension+'"]');
    if(node.getAttribute('aria-selected')==='true')return {ready:true};
    node.click();return {clicked:true};
  }
  function dimensionState(){
    const tabs=select('[role="tab"][data-event-content="SKU"],[role="tab"][data-event-content="SPU"]');
    const active=tabs.filter(node=>node.getAttribute('aria-selected')==='true');
    const target=key==='products-spu'?'SPU':'SKU';
    const current=active.length===1?active[0].getAttribute('data-event-content'):null;
    return {ready:current===target && tabs.filter(node=>node.getAttribute('data-event-content')===target).length===1,selected:current};
  }
  if(step==='dimension-ready')return dimensionState();
  if(step==='alternate'){
    const node=one(dateSelector('近7天'));
    return click(dateSelector(selected(node)?'近30天':'近7天'));
  }
  if(step==='yesterday')return click(dateSelector('昨天'));
  if(step==='calendar'){
    // ComboDatePicker defaults to trigger="hover". Clicking applies its default
    // day; entering the selector opens the live calendar and its change handler.
    one(dateSelector('天')).dispatchEvent(new MouseEvent('mouseover',{bubbles:true,cancelable:true}));
    return {hovered:true};
  }
  if(step==='date-cell')return click('[role="gridcell"][data-event-content="当前时间天_'+expected.startDate+'"]');
  function dateState(){
    const text=document.body.innerText;
    const current=/当前[：:]\s*(\d{4}-\d{2}-\d{2})/.exec(text)?.[1];
    const previous=/对比[：:]\s*(\d{4}-\d{2}-\d{2})/.exec(text)?.[1];
    return {ready:current===expected.startDate && previous===expected.compareStartDate,current,previous};
  }
  if(step==='date-ready')return dateState();
  function inspectProductScope(allowAttention){
    if(key!=='products-sku' && key!=='products-spu')throw new Error('仅商品明细支持查询提交');
    inspectScope({allowAttention});
    if(!dimensionState().ready)throw new Error('查询前商品维度未核验');
    if(!dateState().ready)throw new Error('查询前商品日期未核验');
  }
  if(step==='product-filter-on' || step==='product-filter-off'){
    const restoring=step==='product-filter-off';
    inspectProductScope(restoring);
    const options=select('input[type="checkbox"]').filter(node=>node.closest('label')?.textContent.trim()==='仅看关注商品');
    if(!options.length && !restoring)return {clicked:false};
    if(options.length!==1)throw new Error('无法确认商品关注筛选控件');
    const checkbox=options[0];
    if(checkbox.checked===!restoring)return {clicked:false};
    if(checkbox.disabled)throw new Error('商品关注筛选控件不可用');
    checkbox.click();
    return {clicked:true};
  }
  if(step==='product-submit'){
    inspectProductScope(false);
    const buttons=select('button,[role="button"]').filter(node=>(node.innerText || node.textContent || '').trim()==='查询');
    if(!buttons.length)return {clicked:false};
    if(buttons.length!==1)throw new Error('商品查询按钮不唯一');
    const button=buttons[0];
    if(button.disabled || button.getAttribute('aria-disabled')==='true')throw new Error('商品查询按钮不可用');
    button.click();
    return {clicked:true};
  }
  if(step==='compare'){
    const node=one('[data-component-name="ComboDatePicker"][data-event-content="对比时间_天_环比"]');
    if(selected(node))return {ready:true};node.click();return {clicked:true};
  }
  if(step==='source-count')return {count:select('tr').filter(row=>row.querySelector('.source-name')).length};
  if(step==='sources'){
    if(key!=='traffic-level2' || JSON.stringify(expected.flowSrcId1)!=='["2"]')throw new Error('未登记的流量父来源');
    const rows=select('tr').filter(row=>row.querySelector('.source-name')?.textContent.trim()==='站内场域');
    if(rows.length!==1)throw new Error('未找到唯一站内场域来源行');
    const button=rows[0].querySelector('.jmt-table-tree-icon-expand-button');
    if(!button)throw new Error('流量展开按钮未就绪');button.click();return {clicked:true};
  }
  throw new Error('未登记的网页操作：'+step);
}
async function waitForJDDimension(step, pause, key) {
  if (key !== 'products-sku' && key !== 'products-spu') return;
  const target = key === 'products-spu' ? 'SPU' : 'SKU';
  const dimension = await step('dimension');
  if (dimension.ready && (await step('dimension-ready')).ready) return;
  let observed;
  for (let attempt = 0; attempt < 8; attempt++) {
    await pause();
    observed = await step('dimension-ready');
    if (observed.ready) return;
  }
  throw new Error('商品维度未切换成功：目标 ' + target + '，当前 ' + (observed?.selected || '无法确认'));
}
async function waitForJDReportDate(step, pause, target) {
  let displayed;
  for(let attempt=0;attempt<8;attempt++){
    displayed=await step('date-ready');
    if(displayed.ready)return;
    await pause();
  }
  throw new Error('网页日期未切换成功：当前'+(displayed?.current || '未知')+'，对比'+(displayed?.previous || '未知')+'；要求'+target+'，未等待旧日期响应');
}
async function refreshJDProductTable(step, pause) {
  const temporaryFilter=await step('product-filter-on');
  if(!temporaryFilter.clicked)return;
  try { await pause(); }
  finally {
    await step('product-filter-off');
    // Recheck the full query scope and require the unfiltered view before accepting results.
    await step('inspect');
  }
}
if(typeof module!=='undefined')module.exports={nativeQueryAction,waitForJDDimension,refreshJDProductTable};
