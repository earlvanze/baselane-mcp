import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.workflows import plan_monthly_accruals, review_ledger
from baselane_mcp.accrual_previews import prepare_accrual_entries
from baselane_mcp.manual_transactions import preview_manual_transaction


def config():
    return {'posting_day': 31, 'templates': [{'property': 'Example Property', 'kind': 'tax',
        'amount': '10.25', 'label': 'Tax Accrual', 'category': 'Taxes',
        'marker': 'ACCRUAL', 'effective_from_month': '2026-01'}]}


class WorkflowTests(unittest.TestCase):
    def test_accrual_plan_produces_individually_approvable_manual_previews(self):
        result = prepare_accrual_entries(config(), [], '2026-02',
                                         {'Example Property': 'property-1'}, {'Taxes': 'category-1'}, 'reviewed source')
        self.assertEqual(len(result['entries']), 1)
        entry = result['entries'][0]
        proposal = entry['proposal']
        expected = preview_manual_transaction(proposal['merchant_name'], '-10.25', '2026-02-28',
                                              'property-1', 'category-1', proposal['note'], 'reviewed source')
        self.assertEqual((proposal, entry['sha256']), (expected['proposal'], expected['sha256']))
        booked = plan_monthly_accruals(config(), [], '2026-02')['rows']
        self.assertEqual(prepare_accrual_entries(config(), booked, '2026-02', {}, {}, 'source')['entries'], [])

    def test_accrual_previews_require_exact_mappings_and_evidence(self):
        c = config()
        c['templates'][0]['sub_category'] = 'Local'
        for properties, categories, evidence in (({}, {'Taxes / Local': 'c'}, 'source'),
                                                  ({'Example Property': 'p'}, {'Taxes': 'c'}, 'source'),
                                                  ({'Example Property': ' p '}, {'Taxes / Local': 'c'}, 'source'),
                                                  ({'Example Property': 'p'}, {'Taxes / Local': 'c'}, ' ')):
            with self.subTest(properties=properties, categories=categories, evidence=evidence), self.assertRaises(ValueError):
                prepare_accrual_entries(c, [], '2026-02', properties, categories, evidence)
        result = prepare_accrual_entries(c, [], '2026-02', {'Example Property': 'p'}, {'Taxes / Local': 'c'}, 'source')
        self.assertEqual(result['entries'][0]['proposal']['category_id'], 'c')
        c['templates'].append(dict(c['templates'][0], kind='other', marker='OTHER'))
        with self.assertRaisesRegex(ValueError, 'collide'):
            prepare_accrual_entries(c, [], '2026-02', {'Example Property': 'p'}, {'Taxes / Local': 'c'}, 'source')

    def test_preview_caps_posting_day_and_is_idempotent_against_marker(self):
        plan = plan_monthly_accruals(config(), [], '2026-02')
        self.assertEqual(plan['rows'][0]['Date'], '2026-02-28')
        self.assertEqual(plan['rows'][0]['Amount'], '-10.25')
        self.assertEqual(plan_monthly_accruals(config(), plan['rows'], '2026-02')['rows'], [])

    def test_marker_amount_conflict_and_duplicate_block_preview(self):
        rows = plan_monthly_accruals(config(), [], '2026-02')['rows']
        with self.assertRaises(ValueError):
            plan_monthly_accruals(config(), rows * 2, '2026-02')
        rows[0]['Notes'] = rows[0]['Notes'].replace('10.25', '8.00')
        with self.assertRaises(ValueError):
            plan_monthly_accruals(config(), rows, '2026-02')

    def test_structured_notes_detect_existing_accruals(self):
        rows = plan_monthly_accruals(config(), [], '2026-02')['rows']
        rows[0]['Notes'] = {'text': rows[0]['Notes'], 'additional': 'metadata'}
        self.assertEqual(plan_monthly_accruals(config(), rows, '2026-02')['rows'], [])
        rows[0]['Notes']['text'] = rows[0]['Notes']['text'].replace('10.25', '8.00')
        with self.assertRaises(ValueError):
            plan_monthly_accruals(config(), rows, '2026-02')

    def test_incomplete_or_invalid_row_fields_are_rejected(self):
        row = {'Notes': None, 'Amount': '1', 'Property': 'Example Property'}
        for field in row:
            incomplete = dict(row)
            del incomplete[field]
            with self.subTest(field=field), self.assertRaises(ValueError):
                plan_monthly_accruals(config(), [incomplete], '2026-02')
        for note in ({}, {'text': None}, 123, ['note']):
            with self.subTest(note=note), self.assertRaises(ValueError):
                plan_monthly_accruals(config(), [dict(row, Notes=note)], '2026-02')

    def test_effective_ranges_and_overlapping_templates(self):
        c = config()
        self.assertEqual(plan_monthly_accruals(c, [], '2025-12')['rows'], [])
        c['templates'].append(dict(c['templates'][0], marker='OTHER'))
        with self.assertRaises(ValueError):
            plan_monthly_accruals(c, [], '2026-02')

    def test_existing_accrual_with_changed_marker_requires_review(self):
        existing = plan_monthly_accruals(config(), [], '2026-02')['rows']
        changed = config()
        changed['templates'][0]['marker'] = 'NEW-MARKER'
        with self.assertRaisesRegex(ValueError, 'different marker'):
            plan_monthly_accruals(changed, existing, '2026-02')
        # A different month does not conflict with this month's template.
        self.assertEqual(len(plan_monthly_accruals(changed, existing, '2026-03')['rows']), 1)

    def test_invalid_money_and_dates_fail_closed(self):
        for value in ('NaN', 'Infinity', '-1', '0.001'):
            c = config(); c['templates'][0]['amount'] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan_monthly_accruals(c, [], '2026-02')
        with self.assertRaises(ValueError):
            plan_monthly_accruals(config(), [], '2026-13')

    def test_review_reports_positions_without_leaking_details(self):
        rows = [{'BaselaneId': 'one', 'Property': 'Example Property', 'Category': 'Taxes', 'Amount': '1'},
                {'BaselaneId': 'one', 'Property': '', 'Category': '', 'Amount': 'NaN'}]
        result = review_ledger(rows)
        self.assertEqual({f['issue'] for f in result['findings']},
                         {'duplicate_id', 'missing_property', 'missing_category', 'invalid_amount'})
        self.assertNotIn('Example Property', str(result))


if __name__ == '__main__':
    unittest.main()
