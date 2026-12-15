"""Scope catalog: implementation is separate from per-run data completeness."""


def scenario(platform, key):
    if key=='single_product':
        jd=platform=='jd'
        return {
            'id':key,'scope':'in_scope','implementation':'existing_native_script',
            'command_platform':'jd' if jd else 'sycm',
            'guide_topic':'单品诊断' if jd else '单品诊断报告：AI 分析指南',
            'commands':['product-diagnosis','product-full'] if jd else ['item-report'],
            'required_evidence':'精确店铺和官方商品ID、统计期与对照期、有同口径的商品或SKU销售指标。',
            'completion':('读取后台任务最终报告，给出两日可比SKU变化、证据缺口与复核指标；当前总库存写明采集时间。' if jd else
                          '先用 item-report 取数，再按指南写分析文件；使用 --analysis 生成网页，分享时可加 --mask，复盘使用 --track。'),
        }
    if key=='after_sales' and platform=='jd':
        return {
            'id':key,'scope':'in_scope','implementation':'registered_native_queries',
            'guide_topic':'退货归因','commands':['refund-review','after-sales-list','refund-cohort'],
            'required_evidence':'核对京麦店铺、申请日、全部状态、稳定的官方总数、连续页和跨页唯一编号。',
            'completion':'整日覆盖需 whole_day_complete=true。汇报已核验的退款完结趋势；付款批次退货率需要同批付款分母。',
            'data_status':{
                'unavailable':'无已核验售后记录或总数，结合错误代码定位阻塞。',
                'partial_pagination':'当前只核验了部分分页，原因与热点仅限已核验范围。',
                'official_empty':'已核验整日官方总数为零。',
                'complete':'已核验申请日全量服务单，付款批次口径仍需单独核验。',
            },
        }
    raise ValueError('未知的分析场景：'+key)


def catalog(platform):
    if platform not in ('jd','symc'):raise ValueError('平台必须为jd或symc。')
    native={
      'products':['product-full','product-diagnosis','product-test'] if platform=='jd' else ['item-360','item-detail','item-list'],
      'inventory':['inventory-sku','product-diagnosis'] if platform=='jd' else ['item-sku-list --live'],
      'refunds':['refund-review','refund-cohort','order-list'] if platform=='jd' else ['refund-all-list','refund-item-list','refund-origin-analysis'],
      'sources':['traffic-tree','traffic-channels'] if platform=='jd' else ['traffic-overview','traffic-trend','shop-source-overview','shop-source-tree','item-flow-source'],
      'customer_service':[] if platform=='jd' else ['sale-cs-list','reception-list','inquiry-loss-list']}
    rows=[{'id':task,'scope':'in_scope','implementation':'shared_workflow',
        'verification':'see_acceptance_receipts','commands':['workflow '+task],
        'data_coverage':'checked_per_run_not_implied_by_implementation'} for task in (('daily','weekly') if platform=='jd' else ('daily','weekly','sales','item-traffic'))]
    rows.append(scenario(platform,'single_product'))
    if platform=='jd':
        rows.append(scenario(platform,'after_sales'))
        rows.extend([
            {'id':'product_category_analysis','scope':'in_scope','implementation':'registered_native_queries',
             'verification':'live_industry_and_shop_summary_and_trends_verified;realtime_not_integrated','commands':['category-analysis','category-trend']},
            {'id':'users','scope':'in_scope','implementation':'partial_registered_native_queries',
             'verification':'overview_visitors_insight_newold_plus_pots_fans_member_features_default_reads_live_verified;remaining_see_user_modules',
             'commands':['user-modules','user-overview','user-detail','user-analysis'],'execution':'assistant_on_demand'}])
    for key,commands in native.items():
        rows.append({'id':key,'scope':'deferred' if key=='customer_service' and platform=='jd' else 'in_scope',
            'implementation':'existing_native_script' if commands else 'not_integrated',
            'verification':'native_command_and_date_specific_evidence_required',
            'commands':commands,'semantics':'current_sku_only' if key=='inventory' else 'platform_native',
            'execution':'assistant_on_demand'})
    rows.append({'id':'advertising','scope':'deferred' if platform=='jd' else 'in_scope',
        'implementation':'not_integrated' if platform=='jd' else 'shared_workflow',
        'verification':'not_applicable' if platform=='jd' else 'fresh_replay_resume_receipts_required',
        'commands':[] if platform=='jd' else ['workflow ad-review']})
    if platform=='jd':rows.append({'id':'non_app_sources','scope':'out_of_scope','implementation':'not_required',
        'verification':'official_detail_not_available','commands':[]})
    rows.append({'id':'industry','scope':'in_scope','implementation':'registered_native_queries' if platform=='jd' else 'partial_registered_native_queries',
        'verification':'live_options_overview_product_shop_reads_passed' if platform=='jd' else 'per_query_date_filters_and_returned_page_evidence_required',
        'commands':['industry-options','industry-overview','industry-products','industry-shops'] if platform=='jd' else ['market-query','market-deep','market-lane','market-catalog'],
        'offline_contracts':None if platform=='jd' else 'shopdate_workflows/tmall-industry-contracts.json',
        'offline_contract_status':None if platform=='jd' else 'local_source_candidates; enums_method_response_not_live_verified',
        'semantics':'official_intervals_retained; returned_rank_scope_not_all_market',
        'note':'京东提供已登记的行业大盘、商品榜和店铺榜。生意参谋市场榜单、趋势与固定下钻已部分接入；官方空、风控、日期及分页缺口分别返回，不用本店类目销售替代。'})
    return {'platform':platform,'modules':rows,
        'principle':'固定取数校验公式由脚本执行；原因判断和建议由助手完成；专门模块保留原接口按需下钻。',
        'excluded_features':['腾讯飞书取数填数','定时任务','自动预算调整'],
        'status_note':'此目录不宣称所有数据域完整，需查看具体任务质量与验收证据。'}
