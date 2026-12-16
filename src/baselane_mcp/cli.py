"""Local ledger workflows; reports are printed to stdout and may contain private data."""
import argparse
import csv
import json
import sys
from pathlib import Path

from baselane_mcp.workflows import plan_monthly_accruals, review_ledger
from baselane_mcp.retag import RetagError


def _add_transaction_filters(parser):
    for option in ('start-date', 'end-date', 'account-id', 'property-id', 'category-id', 'merchant', 'min-amount', 'max-amount'):
        parser.add_argument('--' + option)
    parser.add_argument('--text', help='Case-insensitive substring in merchant, description, name or note')
    status = parser.add_mutually_exclusive_group()
    status.add_argument('--pending', dest='pending', action='store_const', const=True, default=None)
    status.add_argument('--posted', dest='pending', action='store_const', const=False)
    review_status = parser.add_mutually_exclusive_group()
    review_status.add_argument('--reviewed', dest='reviewed', action='store_const', const=True, default=None)
    review_status.add_argument('--unreviewed', dest='reviewed', action='store_const', const=False)
    document_status = parser.add_mutually_exclusive_group()
    document_status.add_argument('--document-uploaded', dest='document_uploaded', action='store_const', const=True, default=None)
    document_status.add_argument('--no-document', dest='document_uploaded', action='store_const', const=False)
    parser.add_argument('--missing-property', action='store_true')
    parser.add_argument('--missing-category', action='store_true')


def _transaction_filter_values(args):
    names = ('start_date', 'end_date', 'account_id', 'property_id', 'category_id', 'pending',
             'missing_property', 'missing_category', 'merchant', 'min_amount', 'max_amount',
             'reviewed', 'document_uploaded', 'text')
    return {name: getattr(args, name) for name in names}


def main() -> None:
    parser = argparse.ArgumentParser(description='Review a Baselane ledger or preview recurring accruals locally.')
    sub = parser.add_subparsers(dest='command', required=True)
    review = sub.add_parser('review-ledger', help='Flag missing tags and duplicate or invalid data')
    review.add_argument('--ledger', required=True, help='Local CSV export')
    accrual = sub.add_parser('preview-accruals', help='Preview recurring accounting accruals')
    accrual.add_argument('--ledger', required=True, help='Local CSV export')
    accrual.add_argument('--config', required=True, help='Local JSON accrual templates')
    accrual.add_argument('--month', required=True, help='YYYY-MM')
    export = sub.add_parser('export-transactions', help='Export a checked live transaction snapshot to private JSON')
    export.add_argument('--output', required=True, help='Absolute path to a new file in a private directory')
    export.add_argument('--include-split-parents', action='store_true', help='Include omitted parents for offline P&L reconciliation')
    csv_export = sub.add_parser('snapshot-to-csv', help='Convert a saved transaction snapshot to spreadsheet CSV')
    csv_export.add_argument('--ledger', required=True, help='Saved transaction snapshot JSON')
    csv_export.add_argument('--output', required=True, help='Absolute path to a new file in a private directory')
    _add_transaction_filters(csv_export)
    search = sub.add_parser('search-transactions', help='Search a saved transaction snapshot without connecting')
    search.add_argument('--ledger', required=True, help='JSON file created by export-transactions')
    _add_transaction_filters(search)
    search.add_argument('--limit', type=int, default=100, help='Maximum results per page (1–500)')
    search.add_argument('--offset', type=int, default=0, help='Number of matching transactions to skip')
    compare = sub.add_parser('compare-transactions', help='Compare two saved transaction snapshots')
    compare.add_argument('--before', required=True, help='Older exported JSON snapshot')
    compare.add_argument('--after', required=True, help='Newer exported JSON snapshot')
    compare.add_argument('--limit', type=int, default=100, help='Maximum changes per page (1–500)')
    compare.add_argument('--offset', type=int, default=0, help='Number of changes to skip')
    report = sub.add_parser('profit-loss', help='Report on an exported transaction snapshot')
    report.add_argument('--ledger', required=True, help='JSON file created by export-transactions')
    report.add_argument('--classifications', required=True, help='JSON object mapping category IDs to income, expense, or exclude')
    report.add_argument('--start-date', required=True, help='Inclusive YYYY-MM-DD')
    report.add_argument('--end-date', required=True, help='Inclusive YYYY-MM-DD')
    report.add_argument('--currency', required=True, help='Assumed three-letter currency code')
    report.add_argument('--property-id', help='Restrict the report to this property')
    report.add_argument('--exclude-manual', action='store_true', help='Exclude manual transactions')
    report.add_argument('--include-pending', action='store_true', help='Include pending transactions')
    tags = sub.add_parser('review-tags', help='Review missing tags in an exported transaction snapshot')
    tags.add_argument('--ledger', required=True, help='JSON file created by export-transactions')
    tags.add_argument('--start-date', required=True, help='Inclusive YYYY-MM-DD')
    tags.add_argument('--end-date', required=True, help='Inclusive YYYY-MM-DD')
    tags.add_argument('--include-pending', action='store_true', help='Include pending transactions')
    tags.add_argument('--limit', type=int, default=100, help='Maximum candidates per page (1–500)')
    tags.add_argument('--offset', type=int, default=0, help='Number of matching candidates to skip')
    suggestions = sub.add_parser('suggest-tags', help='Review missing tags using saved merchant history')
    suggestions.add_argument('--ledger', required=True, help='JSON file created by export-transactions')
    suggestions.add_argument('--start-date', required=True, help='Inclusive YYYY-MM-DD')
    suggestions.add_argument('--end-date', required=True, help='Inclusive YYYY-MM-DD')
    suggestions.add_argument('--limit', type=int, default=100, help='Maximum candidates per page (1–500)')
    suggestions.add_argument('--offset', type=int, default=0, help='Number of matching candidates to skip')
    duplicates = sub.add_parser('review-duplicates', help='Review possible duplicates in a saved transaction snapshot')
    duplicates.add_argument('--ledger', required=True, help='JSON file created by export-transactions')
    duplicates.add_argument('--start-date', required=True, help='Inclusive YYYY-MM-DD')
    duplicates.add_argument('--end-date', required=True, help='Inclusive YYYY-MM-DD')
    duplicates.add_argument('--include-pending', action='store_true', help='Include pending transactions')
    duplicates.add_argument('--limit', type=int, default=100, help='Maximum groups per page (1–500)')
    duplicates.add_argument('--offset', type=int, default=0, help='Number of groups to skip')
    transfers = sub.add_parser('review-transfers', help='Review possible transfers in an exported transaction snapshot')
    transfers.add_argument('--ledger', required=True, help='JSON file created by export-transactions')
    transfers.add_argument('--start-date', required=True, help='Inclusive YYYY-MM-DD for both legs')
    transfers.add_argument('--end-date', required=True, help='Inclusive YYYY-MM-DD for both legs')
    transfers.add_argument('--max-lag-days', type=int, default=5, help='Maximum days between legs (0–31)')
    transfers.add_argument('--include-pending', action='store_true', help='Include pending transactions')
    transfers.add_argument('--limit', type=int, default=100, help='Maximum pairs per page')
    transfers.add_argument('--offset', type=int, default=0, help='Number of matching pairs to skip')
    args = parser.parse_args()
    try:
        if args.command == 'snapshot-to-csv':
            from baselane_mcp.export import snapshot_to_csv
            from baselane_mcp.live_reads import filter_transaction_snapshot_for_export
            with open(args.ledger, encoding='utf-8-sig') as handle:
                ledger = json.load(handle)
            if not isinstance(ledger, dict) or not isinstance(ledger.get('transactions'), list):
                raise ValueError('ledger JSON must contain a transactions array')
            rows = filter_transaction_snapshot_for_export(ledger['transactions'], **_transaction_filter_values(args))
            count = snapshot_to_csv(rows, Path(args.output))
            print(json.dumps({'status': 'exported', 'transactions': count, 'path': args.output}))
            return
        if args.command == 'compare-transactions':
            from baselane_mcp.snapshot_diff import compare_snapshots
            snapshots = []
            for path in (args.before, args.after):
                with open(path, encoding='utf-8-sig') as handle:
                    ledger = json.load(handle)
                if not isinstance(ledger, dict) or not isinstance(ledger.get('transactions'), list):
                    raise ValueError('ledger JSON must contain a transactions array')
                snapshots.append(ledger['transactions'])
            print(json.dumps(compare_snapshots(*snapshots, args.limit, args.offset), indent=2))
            return
        if args.command == 'export-transactions':
            from baselane_mcp.connector import Connector
            from baselane_mcp.export import export_transactions
            connector = Connector.from_environment()
            count = export_transactions(connector._request, Path(args.output),
                                        connector.read_split_parents if args.include_split_parents else None)
            print(json.dumps({'status': 'exported', 'transactions': count, 'path': args.output}))
            return
        if args.command == 'profit-loss':
            from baselane_mcp.profit_loss import report_saved_snapshot
            with open(args.ledger, encoding='utf-8-sig') as handle:
                ledger = json.load(handle)
            if not isinstance(ledger, dict) or not isinstance(ledger.get('transactions'), list):
                raise ValueError('ledger JSON must contain a transactions array')
            with open(args.classifications, encoding='utf-8-sig') as handle:
                classifications = json.load(handle)
            result = report_saved_snapshot(ledger, classifications, args.start_date, args.end_date,
                                           args.currency, args.property_id,
                                           not args.exclude_manual, args.include_pending)
            result['source'] = 'caller-supplied export; completeness and freshness are not verified'
            print(json.dumps(result, indent=2))
            return
        if args.command in ('review-tags', 'review-transfers', 'search-transactions', 'suggest-tags', 'review-duplicates'):
            with open(args.ledger, encoding='utf-8-sig') as handle:
                ledger = json.load(handle)
            if not isinstance(ledger, dict) or not isinstance(ledger.get('transactions'), list):
                raise ValueError('ledger JSON must contain a transactions array')
            if args.command == 'review-duplicates':
                from baselane_mcp.duplicates import review_duplicates
                result = review_duplicates(ledger['transactions'], args.start_date, args.end_date,
                                           args.include_pending, args.limit, args.offset)
            elif args.command == 'search-transactions':
                from baselane_mcp.live_reads import search_transaction_snapshot
                result = search_transaction_snapshot(ledger['transactions'], args.start_date, args.end_date,
                    args.account_id, args.property_id, args.category_id, args.pending, args.limit, args.offset,
                    args.missing_property, args.missing_category, args.merchant, args.min_amount, args.max_amount,
                    args.reviewed, args.document_uploaded, args.text)
            elif args.command == 'suggest-tags':
                from baselane_mcp.tag_suggestions import suggest_tags
                result = suggest_tags(ledger['transactions'], args.start_date, args.end_date, args.limit, args.offset)
            elif args.command == 'review-tags':
                from baselane_mcp.tag_review import review_tags
                result = review_tags(ledger['transactions'], args.start_date, args.end_date,
                                     args.include_pending, args.limit, args.offset)
            else:
                from baselane_mcp.live_reads import review_transfer_snapshot
                result = review_transfer_snapshot(ledger['transactions'], args.start_date, args.end_date,
                                                  args.max_lag_days, args.include_pending, args.limit, args.offset)
            result['source'] = 'caller-supplied export; completeness and freshness are not verified'
            print(json.dumps(result, indent=2))
            return
        with open(args.ledger, encoding='utf-8-sig', newline='') as handle:
            reader = csv.DictReader(handle)
            if not reader.fieldnames or (args.command == 'preview-accruals' and not {'Notes', 'Amount', 'Property'}.issubset(reader.fieldnames)):
                raise ValueError('accrual previews require Notes, Amount and Property CSV columns')
            if args.command == 'review-ledger' and not {'BaselaneId', 'Property', 'Category', 'Amount'}.issubset(reader.fieldnames):
                raise ValueError('ledger CSV requires BaselaneId, Property, Category and Amount columns')
            rows = list(reader)
        if args.command == 'review-ledger':
            result = review_ledger(rows)
        else:
            with open(args.config, encoding='utf-8') as handle:
                config = json.load(handle)
            result = plan_monthly_accruals(config, rows, args.month)
        print(json.dumps(result, indent=2))
    except (OSError, ValueError, RetagError, json.JSONDecodeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == '__main__':
    main()
