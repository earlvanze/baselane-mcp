"""Read-only aging review of current invoice records."""
from baselane_mcp.operations import _date
from baselane_mcp.service import transaction_date


def review_invoice_aging(invoices, as_of_date, states, limit=100, offset=0, property_id=None):
    as_of = _date(as_of_date)
    if not isinstance(invoices, list):
        raise ValueError('invoices must be a list')
    if (not isinstance(states, list) or not states or
            any(not isinstance(state, str) or not state.strip() for state in states) or
            len(set(states)) != len(states)):
        raise ValueError('states must be a nonempty list of distinct invoice states')
    if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 500 and offset must be nonnegative')
    if property_id is not None and (not isinstance(property_id, str) or not property_id.strip()):
        raise ValueError('property_id must be a nonempty string or null')

    buckets = {'1_30': 0, '31_60': 0, '61_90': 0, 'over_90': 0}
    properties = {}
    matches = []
    seen = set()
    for invoice in invoices:
        if not isinstance(invoice, dict):
            raise ValueError('invoice records must be objects')
        ident, state = invoice.get('id'), invoice.get('state')
        if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
            raise ValueError('invoice IDs must be present and distinct')
        seen.add(str(ident))
        if not isinstance(state, str) or not state.strip():
            raise ValueError('invoice state must be a nonempty string')
        if state not in states:
            continue
        unit = invoice.get('propertyUnit')
        invoice_property_id = unit.get('propertyId') if isinstance(unit, dict) else None
        if type(invoice_property_id) not in (str, int) or not str(invoice_property_id).strip():
            invoice_property_id = None
        else:
            invoice_property_id = str(invoice_property_id)
        if property_id is not None and invoice_property_id != property_id:
            continue
        try:
            due = transaction_date(invoice.get('dueDate'))
        except ValueError as exc:
            raise ValueError('selected invoices must have a valid dueDate') from exc
        days = (as_of - due).days
        if days <= 0:
            continue
        bucket = '1_30' if days <= 30 else '31_60' if days <= 60 else '61_90' if days <= 90 else 'over_90'
        buckets[bucket] += 1
        if invoice_property_id not in properties:
            properties[invoice_property_id] = {'property_id': invoice_property_id, 'matched': 0,
                                       'bucket_counts': dict.fromkeys(buckets, 0)}
        properties[invoice_property_id]['matched'] += 1
        properties[invoice_property_id]['bucket_counts'][bucket] += 1
        matches.append({'days_past_due': days, 'bucket': bucket, 'invoice': invoice})
    matches.sort(key=lambda item: (-item['days_past_due'], str(item['invoice']['id'])))
    return {'as_of_date': as_of_date, 'states': states, 'property_id': property_id, 'source_rows': len(invoices),
            'matched': len(matches), 'bucket_counts': buckets,
            'property_breakdown': [properties[key] for key in sorted(properties, key=lambda key: (key is None, key or ''))],
            'offset': offset,
            'truncated': offset + limit < len(matches), 'invoices': matches[offset:offset + limit],
            'note': ('Current invoice states are used even for a past as-of date; this is not historical aging. '
                     'Review hidden invoices and payment details independently. Source completeness is not verified.')}
