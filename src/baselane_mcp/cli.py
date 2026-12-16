"""Local CSV workflows; reports are printed to stdout and may contain private data."""
import argparse
import csv
import json
import sys

from baselane_mcp.workflows import plan_monthly_accruals, review_ledger


def main() -> None:
    parser = argparse.ArgumentParser(description='Review a Baselane ledger or preview recurring accruals locally.')
    sub = parser.add_subparsers(dest='command', required=True)
    review = sub.add_parser('review-ledger', help='Flag missing tags and duplicate or invalid data')
    review.add_argument('--ledger', required=True, help='Local CSV export')
    accrual = sub.add_parser('preview-accruals', help='Preview recurring accounting accruals')
    accrual.add_argument('--ledger', required=True, help='Local CSV export')
    accrual.add_argument('--config', required=True, help='Local JSON accrual templates')
    accrual.add_argument('--month', required=True, help='YYYY-MM')
    args = parser.parse_args()
    try:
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
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f'Error: {exc}', file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == '__main__':
    main()
