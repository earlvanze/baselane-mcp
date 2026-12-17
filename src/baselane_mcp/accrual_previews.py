"""Translate offline accrual plans into separately approvable manual-entry previews."""
from typing import Any

from baselane_mcp.manual_transactions import preview_manual_transaction
from baselane_mcp.workflows import plan_monthly_accruals


def prepare_accrual_entries(config: dict[str, Any], rows: list[dict[str, Any]], month: str,
                            property_ids: dict[str, str], category_ids: dict[str, str],
                            evidence: str) -> dict[str, Any]:
    if not isinstance(property_ids, dict) or not isinstance(category_ids, dict):
        raise ValueError('property_ids and category_ids must be objects')
    if not isinstance(evidence, str) or not evidence.strip() or len(evidence) > 4000:
        raise ValueError('evidence must be a nonempty string of at most 4000 characters')
    plan = plan_monthly_accruals(config, rows, month)
    previews = []
    identities = set()
    for row in plan['rows']:
        category = row['Category']
        if row['Sub-category']:
            category += ' / ' + row['Sub-category']
        prop = row['Property']
        property_id, category_id = property_ids.get(prop), category_ids.get(category)
        if any(not isinstance(value, str) or not value.strip() or value != value.strip()
               for value in (property_id, category_id)):
            raise ValueError('each planned property and category needs an exact ID mapping')
        preview = preview_manual_transaction(row['Merchant'], row['Amount'], row['Date'],
                                             property_id, category_id, row['Notes'], evidence)
        proposal = preview['proposal']
        identity = tuple(proposal[key] for key in ('merchant_name', 'amount', 'date', 'property_id', 'category_id'))
        if identity in identities:
            raise ValueError('planned entries collide under manual-entry duplicate detection')
        identities.add(identity)
        previews.append({'property': prop, 'category': category, **preview})
    return {'month': plan['month'], 'status': plan['status'], 'entries': previews,
            'note': 'Offline previews only; verify ledger completeness and approve each entry separately.'}
