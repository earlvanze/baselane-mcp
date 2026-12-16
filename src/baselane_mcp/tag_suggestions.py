"""Read-only merchant history for reviewing missing transaction tags."""
from collections import Counter, defaultdict

from baselane_mcp.service import InconsistentSnapshot, transaction_date
from baselane_mcp.tag_review import _arguments


def suggest_tags(rows, start_date, end_date, limit=100, offset=0):
    start, end = _arguments(start_date, end_date, False, limit, offset)
    if not isinstance(rows, list):
        raise ValueError('rows must be a list of transactions')
    history = defaultdict(lambda: {'propertyId': Counter(), 'tagId': Counter()})
    candidates = []
    seen = set()
    for row in rows:
        fields = ('id', 'date', 'merchantName', 'propertyId', 'tagId', 'pending', 'isSplit', 'isDeleted')
        if (not isinstance(row, dict) or any(field not in row for field in fields)
                or any(type(row[field]) is not bool for field in ('pending', 'isSplit', 'isDeleted'))):
            raise InconsistentSnapshot('transaction response lacks required suggestion fields')
        identifier = row['id']
        if type(identifier) not in (str, int) or not str(identifier).strip() or str(identifier) in seen:
            raise InconsistentSnapshot('missing, invalid or duplicate transaction ID')
        seen.add(str(identifier))
        if row['merchantName'] is not None and not isinstance(row['merchantName'], str):
            raise InconsistentSnapshot('invalid merchant name')
        tags = {}
        for field in ('propertyId', 'tagId'):
            value = row[field]
            if value is not None and type(value) not in (str, int):
                raise InconsistentSnapshot('invalid transaction tag identifier')
            tags[field] = str(value).strip() if value is not None else ''
        if row['pending'] or row['isSplit'] or row['isDeleted']:
            continue
        day = transaction_date(row['date'])
        merchant = ' '.join((row['merchantName'] or '').split()).casefold()
        if not merchant or day > end:
            continue
        for field, value in tags.items():
            if value:
                history[merchant][field][value] += 1
        if day >= start and not all(tags.values()):
            candidates.append((row, merchant, tags))

    candidates.sort(key=lambda candidate: str(candidate[0]['id']))
    result = []
    for row, merchant, tags in candidates:
        fields = {}
        for name, field in (('property', 'propertyId'), ('category', 'tagId')):
            if tags[field]:
                continue
            counts = history[merchant][field]
            options = [{'id': key, 'count': count} for key, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))]
            fields[name] = {'history': options,
                            'suggested_id': options[0]['id'] if len(options) == 1 and options[0]['count'] >= 2 else None}
        result.append({'transaction': row, 'missing_tags': fields})
    return {'start_date': start_date, 'end_date': end_date, 'matched': len(result), 'offset': offset,
            'truncated': offset + limit < len(result), 'candidates': result[offset:offset + limit],
            'source_rows': len(rows), 'note': 'Suggestions use exact normalized merchant history through end_date; review independently before retagging.'}
