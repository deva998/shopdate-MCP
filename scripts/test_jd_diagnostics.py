import hashlib
import json
import sys
import tempfile
import unittest
from unittest.mock import patch
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'components/jd'))

from shopdate_workflows.catalog import catalog
from tb.platforms.jd import after_sales, analysis_guide, product_contract, product_diagnosis, refund_review, report_jobs, reports

DAY = '2026-12-14'
STORE = 'jd:mall:1'


class JDDataStatusTests(unittest.TestCase):
    def test_official_empty_requires_verified_response(self):
        begin = int(datetime.fromisoformat(DAY).replace(tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
        payload = {
            'projection': 'jd-afs-business-v1', 'code': 200,
            'query': {'date': DAY, 'page': 1, 'pageSize': 100, 'time_basis': 'application_day',
                      'tab': 'all', 'dateBegin': begin, 'dateEnd': begin + 86399000},
            'data': {'totalNum': 0, 'content': []},
        }
        page = after_sales.parse(payload, DAY, 1, page_size=100)
        page['report_path'] = 'report.json'
        empty = after_sales.aggregate([page], DAY, STORE)
        self.assertEqual(empty['data_status'], 'official_empty')
        self.assertTrue(empty['whole_day_complete'])
        failure = after_sales.aggregate([], DAY, STORE, 'read failed', error_code='request_not_observed')
        self.assertEqual(failure['data_status'], 'unavailable')
        self.assertEqual(failure['error_code'], 'request_not_observed')
        self.assertIsNone(failure['official_total'])

    def test_later_page_failure_keeps_verified_rows(self):
        page = {'date': DAY, 'page': 1, 'page_size': 10, 'official_total': 11,
                'page_records_complete': True, 'report_path': 'page-1.json',
                'orders': [{'service_id': str(i)} for i in range(10)]}
        report = after_sales.aggregate([page], DAY, STORE, 'page 2 timed out', error_code='response_timeout')
        self.assertEqual(report['data_status'], 'partial_pagination')
        self.assertEqual(report['unique_service_count'], 10)
        self.assertEqual(report['missing_services'], 1)
        self.assertEqual(report['error_code'], 'response_timeout')
        self.assertFalse(report['whole_day_complete'])

    def test_incremental_page_validation_stops_at_first_duplicate(self):
        from tb.platforms.jd import api_client
        pages = [dict(date=DAY,page=n,page_size=100,official_total=201,page_records_complete=True,
                      report_path=str(n),orders=[{'service_id':str(i)} for i in range(100)])
                 for n in (1,2)]
        progress=[]
        with tempfile.TemporaryDirectory() as root, patch.object(after_sales,'ROOT',Path(root)), \
                patch.object(api_client,'APIClient'), patch.object(after_sales,'collect',side_effect=pages) as fetch, \
                patch.object(after_sales,'aggregate',wraps=after_sales.aggregate) as compute:
            result=after_sales.collect_all(DAY,STORE,progress=progress.append)
        self.assertEqual(fetch.call_count,2)
        self.assertEqual(compute.call_count,1)
        self.assertEqual(len(progress),1)
        self.assertEqual(progress[0]['verified_services'],100)
        self.assertFalse(progress[0]['whole_day_complete'])
        self.assertFalse(result['whole_day_complete'])
        self.assertEqual(result['error_code'],'pagination_failed')
        self.assertEqual(result['missing_services'],101)

    def test_product_zero_count_and_missing_count_are_distinct(self):
        for dimension in ('sku', 'spu'):
            sample = {
                'url': product_contract.ENDPOINT, 'method': 'POST', 'status': 200,
                'request_body': {'proType': dimension, 'realtime': False, 'dateType': 'day', 'interval': 'DAY',
                                 'startDate': DAY, 'endDate': DAY, 'compareStartDate': '2026-12-13',
                                 'compareEndDate': '2026-12-13', 'compareType': 'hb', 'channel': 'all',
                                 'onlyAttention': False},
                'response': {'header': {'code': 0}, 'body': {'data': [], 'size': 0}},
            }
            result = product_contract.parse_sample(sample, sample_only=False)
            self.assertEqual(result['data_status'], 'official_empty')
            self.assertIsNone(result['complete'])
            sample['response']['body'].pop('size')
            with self.assertRaisesRegex(ValueError, 'response_invalid'):
                product_contract.parse_sample(sample, sample_only=False)

    def test_sku_decline_ranking_requires_both_amounts(self):
        ids = ('1', '2', '3')
        stock = {'product_id': '8', 'captured_at': 'now',
                 'items': [{'sku_id': identifier, 'total_stock': 1, 'sale_attributes': []} for identifier in ids]}
        def sales(offers):
            return {identifier: {'metrics': {'成交金额': amount}} for identifier, amount in offers.items()}

        report = product_diagnosis.analyze(
            DAY, STORE, stock, sales({'1': 40, '2': 30, '3': 0}), sales({'1': 50, '2': 100}), {'amount': 70})
        self.assertEqual(report['top_declines'], [
            {'sku_id': '2', 'amount_change': -70}, {'sku_id': '1', 'amount_change': -10},
        ])
        self.assertEqual(report['missing_amount_comparison_skus'], 1)
        self.assertIsNone(report['items'][2]['amount_change'])

    def test_sku_diagnosis_rechecks_the_exact_export_with_the_same_reader(self):
        from tb.platforms.jd import api_products, inventory, order_review, product_test

        product = '8'
        stock = {'product_id': product, 'items': [], 'captured_at': 'now', 'report_path': 'inventory.json'}
        with tempfile.TemporaryDirectory() as directory, patch.object(product_diagnosis, 'ROOT', Path(directory)), \
                patch.object(product_test, 'load_day', return_value=({product: {'amount': 70}}, {})), \
                patch.object(inventory, 'collect', return_value=stock), \
                patch.object(product_diagnosis, 'stock_for_product', return_value=stock), \
                patch.object(order_review, 'context', return_value={}), \
                patch.object(api_products, 'collect', return_value={'report_path': 'export.json'}) as export, \
                patch.object(product_diagnosis, 'load_sku_pair',
                             side_effect=[FileNotFoundError(), ({}, {}, {})]) as read_pair:
            result = product_diagnosis.collect(DAY, STORE, product)

        reader = read_pair.call_args_list[0].kwargs['reader']
        export.assert_called_once_with(DAY, STORE, 'sku', reuse_verified=True, export_reader=reader)
        read_pair.assert_called_with(DAY, STORE, reader=reader, report_path='export.json')
        self.assertEqual(result['sku_count'], 0)

    def test_guides_use_catalog_routes(self):
        jd_rows = {row['id']: row for row in catalog('jd')['modules']}
        for key in ('single_product', 'after_sales'):
            row = jd_rows[key]
            self.assertEqual(analysis_guide.guide(row['guide_topic'])['scenario'], row)
        ali_rows = {row['id']: row for row in catalog('symc')['modules']}
        self.assertEqual(ali_rows['single_product']['commands'], ['item-report'])


class JobAndEvidenceTests(unittest.TestCase):
    def test_open_worker_lock_keeps_job_running_and_exit_allows_restart(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(report_jobs, 'folder', return_value=Path(directory)):
            job_id = 'a' * 32
            record = {'job_id': job_id, 'status': 'running', 'worker_lock': True,
                      'date': DAY, 'store_key': STORE, 'command': 'weekly-review'}
            report_jobs.write_json(Path(directory) / f'{job_id}.json', record)
            (Path(directory) / f'jd_mall_1_{DAY}.active').write_text(job_id, encoding='ascii')
            lock = report_jobs.BridgeLock(Path(directory) / f'{job_id}.worker.lock')
            self.assertTrue(lock.try_acquire())
            try:
                self.assertEqual(report_jobs.start(DAY, STORE)['job_id'], job_id)
            finally:
                lock.release()
            interrupted = report_jobs.status(job_id, DAY, STORE)
            self.assertEqual(interrupted['status'], 'interrupted')
            self.assertNotIn('next_call', interrupted)
            with patch.object(report_jobs.subprocess, 'Popen') as spawn:
                replacement = report_jobs.start(DAY, STORE)
            self.assertEqual(replacement['status'], 'queued')
            self.assertNotEqual(replacement['job_id'], job_id)
            spawn.assert_called_once()

    def test_failed_page_is_not_a_complete_job(self):
        with tempfile.TemporaryDirectory() as directory, patch.object(report_jobs,'folder',return_value=Path(directory)):
            job_id='b'*32
            path=Path(directory)/(job_id+'.json')
            record=dict(job_id=job_id,status='queued',date=DAY,store_key=STORE,command='after-sales-list')
            report_jobs.write_json(path,record)
            failed=after_sales.aggregate([],DAY,STORE,'timeout',error_code='page_execution_failed')
            with patch.object(after_sales,'collect_all',return_value=failed), \
                    patch('tb.platforms.jd.power.SystemAwake') as awake:
                awake.return_value.__enter__.return_value={}
                report_jobs.run_locked(job_id,DAY,STORE,'after-sales-list',None,1)
            outcome=json.loads(path.read_text(encoding='utf8'))
            self.assertEqual(outcome['status'],'failed')
            self.assertEqual(outcome['error_code'],'page_execution_failed')
            self.assertIsNone(outcome['report']['official_total'])

    def test_repeated_product_report_preserves_each_response(self):
        request = {'proType': 'sku', 'realtime': False, 'dateType': 'day', 'interval': 'DAY',
                   'startDate': DAY, 'endDate': DAY, 'compareStartDate': '2026-12-13',
                   'compareEndDate': '2026-12-13', 'compareType': 'hb', 'channel': 'all', 'onlyAttention': False}
        result = {'status': 200, 'identity': {'name': 'test', 'store_key': STORE}, 'source': 'native-page-response',
                  'request_timestamp': DAY, 'requested_after': DAY, 'timings': {}}
        with tempfile.TemporaryDirectory() as directory, patch.object(reports, 'ROOT', Path(directory)):
            paths = []
            for sku in ('1', '2'):
                result['text'] = json.dumps({'header': {'code': 0}, 'body': {'data': [{'sku_id': sku}]}})
                paths.append(Path(reports.save(result, request, 'products-sku')['report_path']))
            self.assertNotEqual(*paths)
            self.assertEqual([json.loads(path.read_text(encoding='utf-8'))['items'][0]['sku_id'] for path in paths],
                             ['1', '2'])
            with patch.object(reports, 'ROOT', Path(directory)):
                checks = reports.latest_local_checks(STORE)
            self.assertEqual(checks['products-sku']['captured_item_rows'], 1)
            self.assertEqual(checks['products-spu']['status'], 'no_local_report')

    def test_incomplete_latest_attempt_retains_previous_verified_snapshot(self):
        begin = int(datetime.fromisoformat(DAY).replace(tzinfo=timezone(timedelta(hours=8))).timestamp() * 1000)
        payload = {'projection': 'jd-afs-business-v1', 'code': 200,
                   'query': {'date': DAY, 'page': 1, 'pageSize': 100, 'time_basis': 'application_day',
                             'tab': 'all', 'dateBegin': begin, 'dateEnd': begin + 86399000},
                   'data': {'totalNum': 0, 'content': []}}
        raw = json.dumps(payload)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = root / 'data/jd/jd_mall_1' / DAY
            page_path = base / 'after-sales-list/first/report.json'
            page_path.parent.mkdir(parents=True)
            page_path.with_name('response.json').write_text(raw, encoding='utf-8')
            proof = {'response_sha256': hashlib.sha256(raw.encode()).hexdigest(),
                     'identity': {'store_key': STORE, 'merchant_identity_kind': 'official_shop_information'},
                     'source': 'registered-api', 'request_mode': 'official-ui-observer-business-projection',
                     'received_at': '2026-12-15T06:00:00Z'}
            page = {**after_sales.parse(payload, DAY, 1, page_size=100), 'report_path': str(page_path)}
            report_jobs.write_json(page_path, {**page, 'proof': proof})
            older = base / 'after-sales-full/first/report.json'
            newest = base / 'after-sales-full/latest/report.json'
            report_jobs.write_json(older, after_sales.aggregate([page], DAY, STORE))
            report_jobs.write_json(newest, after_sales.aggregate([], DAY, STORE, 'calendar', error_code='date_filter_failed'))
            saved = refund_review.saved_cases(DAY, STORE, root=root)
            self.assertEqual(saved['status'], 'verified')
            self.assertTrue(saved['using_previous_complete_snapshot'])
            self.assertEqual(saved['report_path'], str(older))
            self.assertEqual(saved['latest_attempt']['error_code'], 'date_filter_failed')


if __name__ == '__main__':
    unittest.main()
