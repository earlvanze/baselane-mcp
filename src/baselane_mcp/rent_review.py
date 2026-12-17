"""Read-only reviews of current rent collection records."""
from decimal import Decimal, DecimalException, Inexact, localcontext

from baselane_mcp.operations import _date
from baselane_mcp.service import transaction_date
from baselane_mcp.workflows import _amount


def _cents(value):
    amount = _amount(value)
    if amount.copy_abs() > Decimal('999999999999999.99'):
        raise ValueError('invoice amount exceeds supported range')
    try:
        with localcontext() as context:
            context.prec = 32
            context.traps[Inexact] = True
            return int(amount.quantize(Decimal('0.01')) * 100)
    except DecimalException as exc:
        raise ValueError('invoice amount must be exact to cents') from exc


def _format_cents(value):
    sign = '-' if value < 0 else ''
    whole, fractional = divmod(abs(value), 100)
    return f'{sign}{whole}.{fractional:02d}'


def _unit_key(property_id, unit_id):
    """Keep unidentified units separate for each known property."""
    unit_id = str(unit_id) if type(unit_id) in (str, int) and str(unit_id).strip() else None
    return property_id, unit_id


def _unit_sort(key):
    return tuple((value is None, value or '') for value in key)


def review_payment_dates(invoices, start_date, end_date, limit=100, offset=0,
                         property_id=None, include_amounts=False, unit_id=None):
    """Summarize invoice records by their recorded payment dates, not cash settlement."""
    return _review_dates(invoices, start_date, end_date, limit, offset, property_id, include_amounts, 'payment', unit_id)


def review_due_dates(invoices, start_date, end_date, limit=100, offset=0,
                     property_id=None, include_amounts=False, unit_id=None):
    """Summarize current invoice records by due date, not expected cash receipts."""
    return _review_dates(invoices, start_date, end_date, limit, offset, property_id, include_amounts, 'due', unit_id)


def _review_dates(invoices, start_date, end_date, limit, offset, property_id, include_amounts, date_kind, unit_id):
    start, end = _date(start_date), _date(end_date)
    if start > end:
        raise ValueError('start_date must not be after end_date')
    if not isinstance(invoices, list):
        raise ValueError('invoices must be a list')
    if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 500 and offset must be nonnegative')
    if property_id is not None and (not isinstance(property_id, str) or not property_id.strip()):
        raise ValueError('property_id must be a nonempty string or null')
    if unit_id is not None and (not isinstance(unit_id, str) or not unit_id.strip()):
        raise ValueError('unit_id must be a nonempty string or null')
    if type(include_amounts) is not bool:
        raise ValueError('include_amounts must be a boolean')
    seen, matches, months, properties, states, units = set(), [], {}, {}, {}, {}
    for invoice in invoices:
        if not isinstance(invoice, dict):
            raise ValueError('invoice records must be objects')
        ident = invoice.get('id')
        if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
            raise ValueError('invoice IDs must be present and distinct')
        seen.add(str(ident))
        charge = invoice.get('invoiceCharge')
        date_value = (invoice.get('dueDate') if date_kind == 'due' else
                      charge.get('paymentDate') if isinstance(charge, dict) else None)
        try:
            payment_date = transaction_date(date_value)
        except ValueError as exc:
            raise ValueError(f'invoices must have a valid {date_kind} date') from exc
        if not start <= payment_date <= end:
            raise ValueError(f'invoice {date_kind} date is outside the requested range')
        unit = invoice.get('propertyUnit')
        prop = unit.get('propertyId') if isinstance(unit, dict) else None
        prop = str(prop) if type(prop) in (str, int) and str(prop).strip() else None
        if property_id is not None and prop != property_id:
            continue
        invoice_unit_id = unit.get('unitId') if isinstance(unit, dict) else None
        if unit_id is not None and (type(invoice_unit_id) not in (str, int) or str(invoice_unit_id) != unit_id):
            continue
        month = payment_date.isoformat()[:7]
        state = invoice.get('state')
        state = state if isinstance(state, str) and state.strip() else None
        unit_key = _unit_key(prop, invoice_unit_id)
        for groups, key in ((months, month), (properties, prop), (states, state), (units, unit_key)):
            if key not in groups:
                groups[key] = {'count': 0, 'cents': 0}
            groups[key]['count'] += 1
        if include_amounts:
            cents = _cents(invoice.get('amount'))
            months[month]['cents'] += cents
            properties[prop]['cents'] += cents
            states[state]['cents'] += cents
            units[unit_key]['cents'] += cents
        matches.append((payment_date, str(ident), invoice))
    matches.sort(key=lambda row: (row[0], row[1]))
    def summary(key_name, key, group):
        row = {key_name: key, 'invoice_count': group['count']}
        if include_amounts:
            row['gross_invoice_amount'] = _format_cents(group['cents'])
        return row
    result = {'start_date': start_date, 'end_date': end_date, 'property_id': property_id, 'unit_id': unit_id,
              'source_rows': len(invoices), 'matched': len(matches), 'offset': offset,
              'truncated': offset + limit < len(matches),
              'months': [summary('month', key, months[key]) for key in sorted(months)],
              'properties': [summary('property_id', key, properties[key])
                             for key in sorted(properties, key=lambda value: (value is None, value or ''))],
              'states': [summary('state', key, states[key])
                         for key in sorted(states, key=lambda value: (value is None, value or ''))],
              'units': [{'property_id': key[0], **summary('unit_id', key[1], units[key])}
                        for key in sorted(units, key=_unit_sort)],
              'invoices': [invoice for _, _, invoice in matches[offset:offset + limit]],
              'note': ((('Due dates do not establish expected or received cash, outstanding balances, '
                         'or future invoice creation. ') if date_kind == 'due' else
                        ('Recorded payment dates and current invoice records do not establish payment settlement, '
                         'cash received, or historical status. ')) + 'Source completeness is not verified.')}
    if include_amounts:
        result['gross_invoice_amount'] = _format_cents(sum(group['cents'] for group in months.values()))
        result['note'] += ' Gross invoice amounts are face amounts, not payments or balances.'
    return result


def review_unit_leases(leases, unit_id, limit=100, offset=0):
    """Find returned leases for one unit without inferring occupancy."""
    if not isinstance(unit_id, str) or not unit_id.strip():
        raise ValueError('unit_id must be a nonempty string')
    if not isinstance(leases, list):
        raise ValueError('leases must be a list')
    if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 500 and offset must be nonnegative')
    seen, matches, states = set(), [], {}
    without_unit = 0
    for lease in leases:
        if not isinstance(lease, dict):
            raise ValueError('lease records must be objects')
        ident = lease.get('id')
        if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
            raise ValueError('lease IDs must be present and distinct')
        seen.add(str(ident))
        unit = lease.get('propertyUnitId')
        if type(unit) not in (str, int) or not str(unit).strip():
            without_unit += 1
            continue
        if str(unit) != unit_id:
            continue
        matches.append((str(ident), lease))
        state = lease.get('state')
        if not isinstance(state, str) or not state.strip():
            state = None
        states[state] = states.get(state, 0) + 1
    matches.sort(key=lambda item: item[0])
    return {'unit_id': unit_id, 'source_rows': len(leases), 'without_unit_id': without_unit,
            'matched': len(matches), 'offset': offset, 'truncated': offset + limit < len(matches),
            'states': [{'state': state, 'lease_count': states[state]}
                       for state in sorted(states, key=lambda value: (value is None, value or ''))],
            'leases': [lease for _, lease in matches[offset:offset + limit]],
            'note': ('Current source records do not establish occupancy, overlapping terms, or historical status. '
                     'Missing unit IDs are excluded; source completeness is not verified.')}


def review_lease_expirations(leases, start_date, end_date, limit=100, offset=0):
    start, end = _date(start_date), _date(end_date)
    if start > end:
        raise ValueError('start_date must not be after end_date')
    if not isinstance(leases, list):
        raise ValueError('leases must be a list')
    if type(limit) is not int or not 1 <= limit <= 500 or type(offset) is not int or offset < 0:
        raise ValueError('limit must be 1 to 500 and offset must be nonnegative')
    matches, seen = [], set()
    undated = 0
    for lease in leases:
        if not isinstance(lease, dict):
            raise ValueError('lease records must be objects')
        ident = lease.get('id')
        if type(ident) not in (str, int) or not str(ident).strip() or str(ident) in seen:
            raise ValueError('lease IDs must be present and distinct')
        seen.add(str(ident))
        if 'endDate' not in lease:
            raise ValueError('lease records must include endDate')
        if lease['endDate'] is None:
            undated += 1
            continue
        try:
            expiration = transaction_date(lease['endDate'])
        except ValueError as exc:
            raise ValueError('lease endDate must be a valid date, timestamp, or null') from exc
        if start <= expiration <= end:
            matches.append((expiration, str(ident), lease))
    matches.sort(key=lambda item: (item[0], item[1]))
    return {'start_date': start_date, 'end_date': end_date, 'source_rows': len(leases),
            'without_end_date': undated, 'matched': len(matches), 'offset': offset,
            'truncated': offset + limit < len(matches),
            'leases': [lease for _, _, lease in matches[offset:offset + limit]],
            'note': ('End dates and lease states reflect current source records, not a historical snapshot. '
                     'Missing end dates are counted separately; verify renewal terms and source completeness.')}


def review_invoice_aging(invoices, as_of_date, states, limit=100, offset=0, property_id=None, include_amounts=False, unit_id=None):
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
    if unit_id is not None and (not isinstance(unit_id, str) or not unit_id.strip()):
        raise ValueError('unit_id must be a nonempty string or null')
    if type(include_amounts) is not bool:
        raise ValueError('include_amounts must be a boolean')

    buckets = {'1_30': 0, '31_60': 0, '61_90': 0, 'over_90': 0}
    amounts = dict.fromkeys(buckets, 0)
    property_amounts = {}
    properties = {}
    units = {}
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
        invoice_unit_id = unit.get('unitId') if isinstance(unit, dict) else None
        if unit_id is not None and (type(invoice_unit_id) not in (str, int) or str(invoice_unit_id) != unit_id):
            continue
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
        unit_key = _unit_key(invoice_property_id, invoice_unit_id)
        if unit_key not in units:
            units[unit_key] = {'property_id': unit_key[0], 'unit_id': unit_key[1], 'matched': 0,
                               'bucket_counts': dict.fromkeys(buckets, 0), '_amounts': dict.fromkeys(buckets, 0)}
        units[unit_key]['matched'] += 1
        units[unit_key]['bucket_counts'][bucket] += 1
        if include_amounts:
            cents = _cents(invoice.get('amount'))
            amounts[bucket] += cents
            if invoice_property_id not in property_amounts:
                property_amounts[invoice_property_id] = dict.fromkeys(buckets, 0)
            property_amounts[invoice_property_id][bucket] += cents
            units[unit_key]['_amounts'][bucket] += cents
        matches.append({'days_past_due': days, 'bucket': bucket, 'invoice': invoice})
    matches.sort(key=lambda item: (-item['days_past_due'], str(item['invoice']['id'])))
    if include_amounts:
        for key, group in properties.items():
            group['gross_invoice_amount'] = _format_cents(sum(property_amounts[key].values()))
            group['gross_amount_by_bucket'] = {bucket: _format_cents(value) for bucket, value in property_amounts[key].items()}
    for group in units.values():
        unit_amounts = group.pop('_amounts')
        if include_amounts:
            group['gross_invoice_amount'] = _format_cents(sum(unit_amounts.values()))
            group['gross_amount_by_bucket'] = {bucket: _format_cents(value) for bucket, value in unit_amounts.items()}
    result = {'as_of_date': as_of_date, 'states': states, 'property_id': property_id, 'unit_id': unit_id, 'source_rows': len(invoices),
            'matched': len(matches), 'bucket_counts': buckets,
            'property_breakdown': [properties[key] for key in sorted(properties, key=lambda key: (key is None, key or ''))],
            'unit_breakdown': [units[key] for key in sorted(units, key=_unit_sort)],
            'offset': offset,
            'truncated': offset + limit < len(matches), 'invoices': matches[offset:offset + limit],
            'note': ('Current invoice states are used even for a past as-of date; this is not historical aging. '
                     'Review hidden invoices and payment details independently. Source completeness is not verified.')}
    if include_amounts:
        result['gross_invoice_amount'] = _format_cents(sum(amounts.values()))
        result['gross_amount_by_bucket'] = {bucket: _format_cents(value) for bucket, value in amounts.items()}
        result['note'] += (' Gross invoice amounts are not balances owed; payments and currency are not verified.')
    return result
