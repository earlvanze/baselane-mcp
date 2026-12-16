import copy
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.profit_loss import profit_loss, reconcile_live_split_parents, report_saved_snapshot
from baselane_mcp.connector import Connector
from baselane_mcp.retag import RetagError
from baselane_mcp.server import prepare_live_profit_loss
from baselane_mcp.cli import main


def row(ident, amount, category, **overrides):
    value = {'id': ident, 'amount': amount, 'date': '2026-01-15', 'propertyId': 'home', 'tagId': category,
             'pending': False, 'isDeleted': False, 'isManual': False, 'isSplit': False, 'parentId': None}
    value.update(overrides)
    return value


def report(rows, **kwargs):
    return profit_loss(rows, {'rent': 'income', 'repair': 'expense', 'transfer': 'exclude'},
                       '2026-01-01', '2026-01-31', 'USD', **kwargs)


class ProfitLossTests(unittest.TestCase):
    def test_split_parent_queries_are_bounded_and_require_every_result(self):
        connector = Connector(Path.cwd() / 'headers', Path.cwd() / 'state')
        calls = []
        def request(payload):
            calls.append(payload)
            count = payload['query'].count(': transactionById(')
            return {'data': {'p' + str(i): {'id': str(len(calls)), 'splitTransactions': []} for i in range(count)}}
        with patch.object(connector, '_request', side_effect=request):
            self.assertEqual(len(connector.read_split_parents([str(i) for i in range(6)])), 6)
        self.assertEqual([call['query'].count(': transactionById(') for call in calls], [5, 1])
        self.assertIn('isDeleted pending', calls[0]['query'])
        with patch.object(connector, '_request', return_value={'data': {}}):
            with self.assertRaises(RetagError):
                connector.read_split_parents(['missing'])
        incomplete = {'data': {'p0': {'id': 'p', 'splitTransactions': [{'isDeleted': False}]}}}
        with patch.object(connector, '_request', return_value=incomplete), self.assertRaises(RetagError):
            connector.read_split_parents(['p'])

    def test_live_missing_parent_is_verified_without_counting_it(self):
        children = [row('a', '-60', 'repair', parentId='p'), row('b', '-40', 'repair', parentId='p')]
        parent = row('p', '-100', None, isSplit=True, splitTransactions=copy.deepcopy(children))
        reconciled = reconcile_live_split_parents(children, lambda _: [parent])
        self.assertEqual(report(reconciled)['expenses_signed'], '-100.00')
        self.assertEqual(len(children), 2)
        for altered in ([children[0]], [children[0], dict(children[1], amount='-39')]):
            with self.subTest(altered=altered), self.assertRaises(ValueError):
                reconcile_live_split_parents(altered, lambda _: [parent])

        changed = copy.deepcopy(parent)
        changed['splitTransactions'][0]['pending'] = True
        with self.assertRaisesRegex(ValueError, 'changed'):
            reconcile_live_split_parents(children, lambda _: [changed])
        # Older exported parent records did not include child pending status.
        for child in changed['splitTransactions']:
            child.pop('pending')
        self.assertEqual(len(reconcile_live_split_parents(children, lambda _: [changed])), 3)

    def test_ledger_timestamps_are_validated_and_use_the_stated_calendar_date(self):
        rows = [row('1', '10', 'rent', date='2026-01-31T23:30:00-05:00'),
                row('2', '20', 'rent', date='2026-02-01T00:00:00Z')]
        self.assertEqual(report(rows)['income'], '10.00')
        for invalid in ('2026-01-15Tinvalid', '2026-01-15T25:00:00', '2026-01-15 trailing'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                report([row('1', '10', 'rent', date=invalid)])

    def test_cli_reports_export_without_network(self):
        with tempfile.TemporaryDirectory() as root:
            ledger, classifications = Path(root) / 'ledger.json', Path(root) / 'classifications.json'
            ledger.write_text(json.dumps({'transactions': [row('1', '50', 'rent'), row('2', '-8', 'repair')]}))
            classifications.write_text(json.dumps({'rent': 'income', 'repair': 'expense'}))
            args = ['baselane-workflows', 'profit-loss', '--ledger', str(ledger), '--classifications', str(classifications),
                    '--start-date', '2026-01-01', '--end-date', '2026-01-31', '--currency', 'USD']
            output = io.StringIO()
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            result = json.loads(output.getvalue())
            self.assertEqual(result['classified_net'], '42.00')
            self.assertIn('freshness are not verified', result['source'])

    def test_cli_reconciles_exported_parents_offline(self):
        children = [row('a', '-60', 'repair', parentId='p'), row('b', '-40', 'repair', parentId='p')]
        parent = row('p', '-100', None, isSplit=True, splitTransactions=copy.deepcopy(children))
        with tempfile.TemporaryDirectory() as root:
            ledger, classifications = Path(root) / 'ledger.json', Path(root) / 'classifications.json'
            ledger.write_text(json.dumps({'transactions': children, 'split_parents': [parent]}))
            classifications.write_text(json.dumps({'repair': 'expense'}))
            args = ['baselane-workflows', 'profit-loss', '--ledger', str(ledger), '--classifications', str(classifications),
                    '--start-date', '2026-01-01', '--end-date', '2026-01-31', '--currency', 'USD']
            output = io.StringIO()
            with patch('sys.argv', args), patch('baselane_mcp.connector.Connector.from_environment', side_effect=AssertionError('network')), redirect_stdout(output):
                main()
            result = json.loads(output.getvalue())
            self.assertEqual(result['expenses_signed'], '-100.00')
            self.assertEqual(result['reconciled_parent_count'], 1)

    def test_report_indicates_legacy_parents_without_pending_status(self):
        children = [row('a', '-60', 'repair', parentId='p'), row('b', '-40', 'repair', parentId='p')]
        parent = row('p', '-100', None, isSplit=True, splitTransactions=copy.deepcopy(children))
        ledger = {'transactions': children, 'split_parents': [parent]}
        args = (ledger, {'repair': 'expense'}, '2026-01-01', '2026-01-31', 'USD')
        self.assertEqual(report_saved_snapshot(*args)['reconciled_parents_without_child_pending_status'], 0)
        del parent['splitTransactions'][0]['pending']
        result = report_saved_snapshot(*args)
        self.assertEqual(result['expenses_signed'], '-100.00')
        self.assertEqual(result['reconciled_parents_without_child_pending_status'], 1)

    def test_income_expense_exclusion_and_unclassified(self):
        rows = [row('1', '100.00', 'rent'), row('2', '-20.25', 'repair'), row('3', '500', 'transfer'),
                row('4', '-3.00', None), row('5', '20', 'rent', pending=True),
                row('6', '-4', 'repair', date='2026-02-01')]
        result = report(rows)
        self.assertEqual((result['income'], result['expenses_signed'], result['classified_net']), ('100.00', '-20.25', '79.75'))
        self.assertEqual((result['excluded_signed'], result['unclassified_signed'], result['unclassified_count']), ('500.00', '-3.00', 1))
        self.assertEqual(result['status'], 'review_required')
        self.assertEqual(result['skipped_counts']['pending'], 1)
        self.assertEqual(result['skipped_counts']['outside_period'], 1)
        self.assertEqual(next(x for x in result['lines'] if x['classification'] == 'unclassified')['transaction_ids'], ['4'])

    def test_split_parent_is_not_counted_and_property_filter_applies_to_children(self):
        rows = [row('p', '-100', None, isSplit=True), row('a', '-60', 'repair', parentId='p'),
                row('b', '-40', 'repair', parentId='p', propertyId='other')]
        self.assertEqual(report(rows)['expenses_signed'], '-100.00')
        filtered = report(rows, property_id='home')
        self.assertEqual(filtered['expenses_signed'], '-60.00')
        self.assertEqual(filtered['skipped_counts']['split_parents'], 1)

    def test_split_allocations_use_their_own_dates(self):
        rows = [row('p', '-100', None, isSplit=True, date='2026-02-01'),
                row('a', '-60', 'repair', parentId='p'),
                row('b', '-40', 'repair', parentId='p', date='2026-02-01')]
        self.assertEqual(report(rows)['expenses_signed'], '-60.00')
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.return_value = {'data': {'transactions': {'total': 3, 'data': rows}}}
            result = prepare_live_profit_loss({'repair': 'expense'}, '2026-01-01', '2026-01-31', 'USD')
            factory.return_value.read_split_parents.assert_not_called()
        self.assertEqual(result['expenses_signed'], '-60.00')
        self.assertEqual(result['skipped_counts']['outside_period'], 2)
        self.assertEqual(result['source_rows'], 3)

    def test_missing_or_unbalanced_split_rejected(self):
        parent = row('p', '-100', None, isSplit=True)
        a = row('a', '-60', 'repair', parentId='p')
        b = row('b', '-39', 'repair', parentId='p')
        for rows in ([parent, a], [parent, a, b], [a], [parent, a, dict(b, amount='-40', pending=True)]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                report(rows)

    def test_single_allocation_must_equal_its_parent(self):
        parent = row('p', '-100', None, isSplit=True)
        child = row('a', '-100', 'repair', parentId='p')
        self.assertEqual(report([parent, child])['expenses_signed'], '-100.00')
        with self.assertRaises(ValueError):
            report([parent, dict(child, amount='-99')])

    def test_manual_and_pending_filters_and_signs(self):
        rows = [row('a', '-10', 'rent', isManual=True), row('b', '3', 'repair', pending=True)]
        result = report(rows, include_manual=False, include_pending=True)
        self.assertEqual(result['classified_net'], '3.00')
        self.assertEqual(result['skipped_counts']['manual'], 1)
        self.assertEqual(report(rows, include_pending=True)['classified_net'], '-7.00')

    def test_manual_filter_uses_split_parent_source(self):
        parent = row('p', '-100', None, isSplit=True)
        children = [row('a', '-60', 'repair', parentId='p', isManual=True),
                    row('b', '-40', 'repair', parentId='p', isManual=True)]
        self.assertEqual(report([parent, *children], include_manual=False)['expenses_signed'], '-100.00')
        parent['isManual'] = True
        for child in children:
            child['isManual'] = False
        result = report([parent, *children], include_manual=False)
        self.assertEqual(result['expenses_signed'], '0.00')
        self.assertEqual(result['skipped_counts']['manual'], 2)

    def test_invalid_inputs_and_duplicate_ids_rejected(self):
        sample = row('1', '1', 'rent')
        for rows in ([sample, copy.copy(sample)], [dict(sample, pending=None)], [dict(sample, amount='1.001')], [dict(sample, parentId='missing')]):
            with self.subTest(rows=rows), self.assertRaises((ValueError, RetagError)):
                report(rows)
        with self.assertRaises(ValueError):
            profit_loss([], {'rent': 'maybe'}, '2026-01-01', '2026-01-31', 'USD')

    def test_reports_more_than_five_thousand_transactions(self):
        rows = [row(str(i), '1', 'rent') for i in range(5101)]
        result = report(rows)
        self.assertEqual(result['classified_net'], '5101.00')
        self.assertEqual(len(result['lines'][0]['transaction_ids']), 5101)

    def test_live_tool_uses_visible_snapshot(self):
        rows = [row('1', '12', 'rent')]
        response = {'data': {'transactions': {'total': 1, 'data': rows}}}
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.return_value = response
            result = prepare_live_profit_loss({'rent': 'income'}, '2026-01-01', '2026-01-31', 'USD')
        self.assertEqual(result['classified_net'], '12.00')
        self.assertIn('excludes hidden', result['source'])
        self.assertIn('cannot guarantee', result['snapshot_note'])

    def test_live_report_ignores_unrelated_historical_split_but_not_current_split(self):
        historic = row('old', '-10', 'repair', date='2025-01-15', parentId='missing')
        current = row('current', '12', 'rent')
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.return_value = {'data': {'transactions': {'total': 2, 'data': [historic, current]}}}
            result = prepare_live_profit_loss({'rent': 'income'}, '2026-01-01', '2026-01-31', 'USD')
            factory.return_value.read_split_parents.assert_not_called()
        self.assertEqual(result['income'], '12.00')
        self.assertEqual(result['source_rows'], 2)
        self.assertEqual(result['skipped_counts']['outside_period'], 1)
        with patch('baselane_mcp.server.Connector.from_environment') as factory:
            factory.return_value._request.return_value = {'data': {'transactions': {'total': 1, 'data': [dict(historic, date='2026-01-15')]}}}
            factory.return_value.read_split_parents.return_value = []
            with self.assertRaises(ValueError):
                prepare_live_profit_loss({}, '2026-01-01', '2026-01-31', 'USD')
