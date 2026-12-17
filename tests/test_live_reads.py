import json
import io
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.live_reads import search_transactions, search_transaction_snapshot, reconcile_transfer, read_transactions, find_live_transfer_candidates, review_transfer_snapshot
from baselane_mcp.server import search_transaction_snapshot as search_snapshot_tool
from baselane_mcp.cli import main
from baselane_mcp.service import InconsistentSnapshot
from baselane_mcp.retag import ResponseTooLarge, RetagError
from baselane_mcp.transfers import build_transfer_plan
from datetime import date


class LiveReadTests(unittest.TestCase):
    def setUp(self):
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def test_review_and_document_filters_across_live_saved_and_cli_search(self):
        rows = [{'id': '1', 'isReviewedByUser': False, 'isDocumentUploaded': False},
                {'id': '2', 'isReviewedByUser': True, 'isDocumentUploaded': False},
                {'id': '3', 'isReviewedByUser': False, 'isDocumentUploaded': True}]
        request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        result = search_transactions(request, reviewed=False, document_uploaded=False)
        self.assertEqual([row['id'] for row in result['transactions']], ['1'])
        self.assertIn('cannot guarantee', result['snapshot_note'])
        self.assertEqual(search_transaction_snapshot(rows, reviewed=True)['transactions'][0]['id'], '2')
        self.assertEqual(search_snapshot_tool(rows, document_uploaded=True)['transactions'][0]['id'], '3')
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': rows}), encoding='utf-8')
            output = io.StringIO()
            with patch('sys.argv', ['baselane-workflows', 'search-transactions', '--ledger', str(path),
                                    '--unreviewed', '--no-document']), redirect_stdout(output):
                main()
            self.assertEqual(json.loads(output.getvalue())['transactions'][0]['id'], '1')
        for field in ('reviewed', 'document_uploaded'):
            with self.subTest(field=field), self.assertRaises(ValueError):
                search_transactions(lambda _: self.fail('unexpected request'), **{field: 'false'})
            for bad in (None, 'false', 0):
                row = dict(rows[0], **{('isReviewedByUser' if field == 'reviewed' else 'isDocumentUploaded'): bad})
                with self.subTest(field=field, bad=bad), self.assertRaises(InconsistentSnapshot):
                    search_transaction_snapshot([row], **{field: False})

    def test_saved_snapshot_search_pages_large_ledger_without_network(self):
        rows = [{'id': str(i), 'merchantName': 'Example', 'amount': '-10', 'pending': False} for i in range(5101)]
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': rows}), encoding='utf-8')
            args = ['baselane-workflows', 'search-transactions', '--ledger', str(path), '--merchant', 'example',
                    '--posted', '--min-amount=-10', '--limit', '2', '--offset', '5000']
            output = io.StringIO()
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            result = json.loads(output.getvalue())
            self.assertEqual((result['matched'], [row['id'] for row in result['transactions']]), (5101, ['5000', '5001']))
            self.assertTrue(result['truncated'])
            with patch('baselane_mcp.server.Connector.from_environment', side_effect=AssertionError('network')):
                self.assertEqual(search_snapshot_tool(rows, limit=1, offset=5100)['transactions'][0]['id'], '5100')
        for invalid in ([{'id': '1'}, {'id': 1}], [{'id': True}], [None]):
            with self.subTest(invalid=invalid), self.assertRaises(InconsistentSnapshot):
                search_transaction_snapshot(invalid)

    def test_offline_transfer_review_uses_saved_snapshot_and_pages(self):
        def row(ident, account, amount):
            return {'id': ident, 'bankAccountId': account, 'amount': amount, 'date': '2026-01-03',
                    'pending': False, 'isSplit': False, 'isDeleted': False}
        rows = [row('a', '1', '-10'), row('b', '2', '10'), row('c', '3', '10')]
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': rows}), encoding='utf-8')
            args = ['baselane-workflows', 'review-transfers', '--ledger', str(path), '--start-date', '2026-01-01',
                    '--end-date', '2026-01-31', '--limit', '1', '--offset', '1']
            output = io.StringIO()
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            result = json.loads(output.getvalue())
            self.assertEqual((result['matched'], result['candidates'][0]['counterpart_id']), (2, 'c'))
            self.assertIn('freshness are not verified', result['source'])
        for invalid in ([rows[0], rows[0]], [dict(rows[0], id=None)], [None]):
            with self.subTest(invalid=invalid), self.assertRaises(InconsistentSnapshot):
                review_transfer_snapshot(invalid, '2026-01-01', '2026-01-31')

    def test_merchant_and_signed_amount_filters(self):
        rows = [{'id': '1', 'merchantName': 'Example Store', 'amount': '-10.50'},
                {'id': '2', 'merchantName': 'EXAMPLE shop', 'amount': '-5'},
                {'id': '3', 'merchantName': None, 'amount': '10.50'}]
        request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        result = search_transactions(request, merchant='example', min_amount='-10.50', max_amount='-10.50')
        self.assertEqual([row['id'] for row in result['transactions']], ['1'])
        self.assertEqual(search_transactions(request, merchant='EXAMPLE', limit=1, offset=1)['transactions'][0]['id'], '2')
        self.assertEqual(search_transactions(request, min_amount='0')['matched'], 1)

    def test_text_filter_searches_transaction_details(self):
        rows = [
            {'id': '1', 'merchantName': 'Shop', 'description': None, 'name': '', 'note': {'text': 'Roof Repair'}},
            {'id': '2', 'merchantName': None, 'description': 'REPAIR supplies', 'name': None, 'note': ''},
            {'id': '3', 'merchantName': 'Other', 'description': '', 'name': 'repair service', 'note': None},
            {'id': '4', 'merchantName': 'Repair Shop', 'description': '', 'name': '', 'note': ''},
            {'id': '5', 'merchantName': None, 'description': None, 'name': None, 'note': None},
        ]
        request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        result = search_transactions(request, text='RePaIr', limit=2, offset=1)
        self.assertEqual([row['id'] for row in result['transactions']], ['2', '3'])
        self.assertEqual(result['matched'], 4)
        self.assertEqual(search_transaction_snapshot(rows, text='roof')['transactions'][0]['id'], '1')
        self.assertEqual(search_snapshot_tool(rows, text='repair', merchant='shop')['matched'], 2)
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'ledger.json'
            path.write_text(json.dumps({'transactions': rows}), encoding='utf-8')
            output = io.StringIO()
            args = ['baselane-workflows', 'search-transactions', '--ledger', str(path),
                    '--text', 'REPAIR', '--merchant', 'shop', '--limit', '1', '--offset', '1']
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            result = json.loads(output.getvalue())
            self.assertEqual(result['matched'], 2)
            self.assertEqual([row['id'] for row in result['transactions']], ['4'])
        for invalid in ('', ' ', 7):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                search_transactions(lambda _: self.fail('unexpected request'), text=invalid)
        for invalid_row in ({'id': 'x', 'merchantName': '', 'description': '', 'name': ''},
                            {'id': 'x', 'merchantName': '', 'description': '', 'name': '', 'note': 7},
                            {'id': 'x', 'merchantName': '', 'description': '', 'name': '', 'note': {}},
                            {'id': 'x', 'merchantName': '', 'description': '', 'name': '', 'note': {'text': None}}):
            with self.subTest(row=invalid_row), self.assertRaises(InconsistentSnapshot):
                search_transaction_snapshot([invalid_row], text='repair')

    def test_merchant_and_amount_filters_reject_invalid_values(self):
        def unexpected(_):
            self.fail('invalid filter must not query the network')
        for kwargs in ({'merchant': ' '}, {'merchant': 7}, {'min_amount': 'NaN'},
                       {'max_amount': 5}, {'min_amount': '2', 'max_amount': '1'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                search_transactions(unexpected, **kwargs)
        for kwargs, row in (({'merchant': 'x'}, {'id': '1'}),
                            ({'merchant': 'x'}, {'id': '1', 'merchantName': 1}),
                            ({'min_amount': '0'}, {'id': '1', 'amount': None})):
            with self.subTest(kwargs=kwargs, row=row), self.assertRaises(InconsistentSnapshot):
                search_transactions(lambda _: {'data': {'transactions': {'total': 1, 'data': [row]}}}, **kwargs)

    def test_missing_tag_filters_and_pagination(self):
        rows = [
            {'id': '1', 'propertyId': None, 'tagId': 'category'},
            {'id': '2', 'propertyId': 'property', 'tagId': ''},
            {'id': '3', 'propertyId': ' ', 'tagId': None},
            {'id': '4', 'propertyId': 'property', 'tagId': 'category'},
        ]
        request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        result = search_transactions(request, missing_property=True, limit=1, offset=1)
        self.assertEqual(([r['id'] for r in result['transactions']], result['matched'], result['truncated']), (['3'], 2, False))
        result = search_transactions(request, missing_category=True)
        self.assertEqual([r['id'] for r in result['transactions']], ['2', '3'])
        result = search_transactions(request, missing_property=True, missing_category=True)
        self.assertEqual([r['id'] for r in result['transactions']], ['3'])

    def test_missing_tag_filters_reject_conflicts_and_incomplete_data(self):
        def unexpected(_):
            self.fail('invalid filter must not query the network')
        for kwargs in ({'missing_property': True, 'property_id': 'p'},
                       {'missing_category': True, 'category_id': 'c'}, {'missing_property': 'true'}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                search_transactions(unexpected, **kwargs)
        request = lambda _: {'data': {'transactions': {'total': 1, 'data': [{'id': '1'}]}}}
        with self.assertRaises(InconsistentSnapshot):
            search_transactions(request, missing_property=True)

    def test_null_identifiers_do_not_match_literal_none_filter(self):
        rows = [
            {'id': 'missing', 'bankAccountId': None, 'propertyId': None, 'tagId': None},
            {'id': 'literal', 'bankAccountId': 'None', 'propertyId': 'None', 'tagId': 'None'},
            {'id': 'numeric', 'bankAccountId': 12, 'propertyId': 12, 'tagId': 12},
        ]
        request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        for field in ('account_id', 'property_id', 'category_id'):
            with self.subTest(field=field):
                self.assertEqual([r['id'] for r in search_transactions(request, **{field: 'None'})['transactions']], ['literal'])
                self.assertEqual([r['id'] for r in search_transaction_snapshot(rows, **{field: '12'})['transactions']], ['numeric'])

    def test_search_filters_and_reports_truncation(self):
        rows = [{'id': str(i), 'date': '2026-01-02', 'bankAccountId': 'one', 'pending': False} for i in range(3)]
        result = search_transactions(lambda _: {'data': {'transactions': {'total': 3, 'data': rows}}}, account_id='one', limit=2)
        self.assertEqual((len(result['transactions']), result['matched'], result['truncated']), (2, 3, True))

    def test_search_rejects_invalid_filters_before_fetch(self):
        def unexpected(_):
            self.fail('invalid filter must not query the network')
        for kwargs in ({'start_date': ''}, {'end_date': ''}, {'account_id': ''},
                       {'property_id': ' '}, {'category_id': 123}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                search_transactions(unexpected, **kwargs)

    def test_search_rejects_missing_or_malformed_requested_fields(self):
        for kwargs, field in (({'account_id': '1'}, 'bankAccountId'),
                              ({'property_id': '1'}, 'propertyId'),
                              ({'category_id': '1'}, 'tagId'),
                              ({'missing_property': True}, 'propertyId'),
                              ({'missing_category': True}, 'tagId'),
                              ({'pending': False}, 'pending')):
            for value in (None, {}, [] if field == 'pending' else True):
                # None is a valid null identifier, but not a valid pending status.
                if value is None and field != 'pending':
                    continue
                row = {'id': '1', field: value}
                with self.subTest(kwargs=kwargs, value=value), self.assertRaises(InconsistentSnapshot):
                    search_transactions(lambda _: {'data': {'transactions': {'total': 1, 'data': [row]}}}, **kwargs)
            with self.subTest(kwargs=kwargs, value='missing'), self.assertRaises(InconsistentSnapshot):
                search_transactions(lambda _: {'data': {'transactions': {'total': 1, 'data': [{'id': '1'}]}}}, **kwargs)
        request = lambda _: {'data': {'transactions': {'total': 1, 'data': [{'id': '1', 'propertyId': None}]}}}
        self.assertEqual(search_transactions(request, property_id='1')['matched'], 0)
        self.assertEqual(search_transactions(request, missing_property=True)['matched'], 1)

    def test_search_dates_accept_ledger_timestamps_without_timezone_conversion(self):
        rows = [{'id': 'a', 'date': '2026-01-02'},
                {'id': 'b', 'date': '2026-01-02T23:30:00-05:00'},
                {'id': 'c', 'date': '2026-01-03T00:00:00Z'}]
        result = search_transactions(lambda _: {'data': {'transactions': {'total': 3, 'data': rows}}},
                                     start_date='2026-01-02', end_date='2026-01-02')
        self.assertEqual([row['id'] for row in result['transactions']], ['a', 'b'])
        rows[0]['date'] = '2026-01-02Tinvalid'
        with self.assertRaises(ValueError):
            search_transactions(lambda _: {'data': {'transactions': {'total': 3, 'data': rows}}}, start_date='2026-01-01')

    def test_rejects_excessive_or_incomplete_snapshot(self):
        for data in ({'total': 5001, 'data': []}, {'total': 3, 'data': [{'id': 'a'}]}):
            with self.assertRaises(InconsistentSnapshot):
                read_transactions(lambda _: {'data': {'transactions': data}}, max_rows=5000)

    def test_large_snapshot_reads_every_page_without_fixed_ceiling(self):
        rows = [{'id': str(i)} for i in range(5101)]
        pages = []
        def request(payload):
            spec = payload['variables']['input']
            pages.append(spec['page'])
            start = (spec['page'] - 1) * spec['pageLimit']
            return {'data': {'transactions': {'total': len(rows), 'data': rows[start:start + spec['pageLimit']]}}}
        self.assertEqual(read_transactions(request), rows)
        self.assertEqual(pages, list(range(1, 12)))

    def test_oversized_later_page_restarts_with_smaller_page_size(self):
        rows = [{'id': str(i)} for i in range(750)]
        calls = []
        def request(payload):
            spec = payload['variables']['input']
            number, size = spec['page'], spec['pageLimit']
            calls.append((number, size))
            if (number, size) == (2, 500):
                raise ResponseTooLarge('response exceeds limit')
            start = (number - 1) * size
            return {'data': {'transactions': {'total': len(rows), 'data': rows[start:start + size]}}}
        self.assertEqual(read_transactions(request), rows)
        self.assertEqual(calls, [(1, 500), (2, 500), (1, 250), (2, 250), (3, 250)])

    def test_oversized_minimum_page_and_other_errors_are_not_retried_indefinitely(self):
        sizes = []
        def too_large(payload):
            sizes.append(payload['variables']['input']['pageLimit'])
            raise ResponseTooLarge('response exceeds limit')
        with self.assertRaises(ResponseTooLarge):
            read_transactions(too_large)
        self.assertEqual(sizes, [500, 250, 125, 62, 31, 15, 10])
        with self.assertRaises(RetagError):
            read_transactions(lambda _: (_ for _ in ()).throw(RetagError('other error')))

    def test_live_transfer_review_filters_rows_and_pages_pairs(self):
        def row(ident, account, amount, **changes):
            value = {'id': ident, 'bankAccountId': account, 'amount': amount, 'date': '2026-01-03T00:00:00Z',
                     'pending': False, 'isSplit': False, 'isDeleted': False}
            value.update(changes)
            return value
        rows = [row('a', '1', '-10'), row('b', 2, '10'), row('c', '3', '10'),
                row('pending', '4', '10', pending=True), row('parent', '5', '10', isSplit=True),
                row('manual', None, '10'), row('outside', '6', '10', date='2026-02-01')]
        request = lambda _: {'data': {'transactions': {'total': len(rows), 'data': rows}}}
        result = find_live_transfer_candidates(request, '2026-01-01', '2026-01-31', limit=1, offset=1)
        self.assertEqual(result['candidates'], [{'row_id': 'a', 'counterpart_id': 'c', 'lag_days': 0}])
        self.assertEqual((result['matched'], result['rows_reviewed'], result['rows_without_account']), (2, 3, 1))
        self.assertIn('cannot guarantee a complete point-in-time snapshot', result['snapshot_note'])
        self.assertEqual(find_live_transfer_candidates(request, '2026-01-01', '2026-01-31', include_pending=True)['matched'], 3)

    def test_live_transfer_review_rejects_bad_inputs_and_data(self):
        def unexpected(_):
            self.fail('invalid arguments must not fetch')
        for args in ({'start_date': 'bad', 'end_date': '2026-01-01'},
                     {'start_date': '2026-02-01', 'end_date': '2026-01-01'},
                     {'start_date': '2026-01-01', 'end_date': '2026-01-31', 'limit': 0}):
            with self.subTest(args=args), self.assertRaises(ValueError):
                find_live_transfer_candidates(unexpected, **args)
        row = {'id': 'a', 'date': '2026-01-01', 'amount': '1', 'bankAccountId': {},
               'pending': False, 'isSplit': False, 'isDeleted': False}
        with self.assertRaises(InconsistentSnapshot):
            find_live_transfer_candidates(lambda _: {'data': {'transactions': {'total': 1, 'data': [row]}}},
                                          '2026-01-01', '2026-01-31')

    def test_reconciliation_is_review_only_and_excludes_pending(self):
        plan = build_transfer_plan(from_transfer_account_id=101, to_transfer_account_id=102, amount='10', bookkeeping_note='Example', property_id=103, tag_id=104)
        day = date.today().isoformat()
        rows = [{'id':'a', 'bankAccountId':'1', 'amount':'-10', 'date':day, 'pending':False, 'isDeleted':False},
                {'id':'b', 'bankAccountId':'2', 'amount':'10', 'date':day + 'T12:00:00Z', 'pending':False, 'isDeleted':False},
                {'id':'c', 'bankAccountId':'2', 'amount':'10', 'date':day, 'pending':True, 'isDeleted':False}]
        def run(payload):
            if payload['operationName'] == 'Transactions': return {'data': {'transactions': {'total': len(rows), 'data': rows}}}
            return {'data': {'bankAccounts': [
                {'id':'1','transferAccountId':101,'isExternal':False,'isBankConnected':True},
                {'id':'2','transferAccountId':102,'isExternal':False,'isBankConnected':True}]}}
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            content = json.dumps({'transfers': {plan['confirmation_token']: {'status':'submitted','plan':plan}}})
            path.write_text(content)
            if os.name != 'nt':
                path.chmod(0o600)
            result = reconcile_transfer(run, path, plan['confirmation_token'])
            self.assertEqual(result['status'], 'review_required')
            self.assertEqual([r['id'] for r in result['source_candidates']], ['a'])
            self.assertEqual([r['id'] for r in result['destination_candidates']], ['b'])
            self.assertEqual(path.read_text(), content)

    def test_reconciliation_reports_missing_accounts_and_rejects_malformed_rows(self):
        plan = build_transfer_plan(from_transfer_account_id=101, to_transfer_account_id=102, amount='10',
                                   bookkeeping_note='Example', property_id=103, tag_id=104)
        day = date.today().isoformat()
        good = {'id': 'a', 'bankAccountId': '1', 'amount': '-10', 'date': day,
                'pending': False, 'isDeleted': False}
        rows = [good, dict(good, id='no-account', bankAccountId=None)]
        def run(payload):
            if payload['operationName'] == 'Transactions':
                return {'data': {'transactions': {'total': len(rows), 'data': rows}}}
            return {'data': {'bankAccounts': [
                {'id': '1', 'transferAccountId': 101, 'isExternal': False, 'isBankConnected': True},
                {'id': '2', 'transferAccountId': 102, 'isExternal': False, 'isBankConnected': True}]}}
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state.json'
            path.write_text(json.dumps({'transfers': {plan['confirmation_token']: {'status': 'submitted', 'plan': plan}}}))
            if os.name != 'nt':
                path.chmod(0o600)
            result = reconcile_transfer(run, path, plan['confirmation_token'])
            self.assertEqual(result['rows_without_account'], 1)
            self.assertEqual(result['snapshot_total'], 2)
            for change in ({'pending': None}, {'isDeleted': None}, {'date': 'bad'},
                           {'bankAccountId': {}}, {'amount': 'NaN'}):
                rows[:] = [dict(good, **change)]
                with self.subTest(change=change), self.assertRaises(InconsistentSnapshot):
                    reconcile_transfer(run, path, plan['confirmation_token'])
            rows[:] = [{key: value for key, value in good.items() if key != 'bankAccountId'}]
            with self.assertRaises(InconsistentSnapshot):
                reconcile_transfer(run, path, plan['confirmation_token'])
