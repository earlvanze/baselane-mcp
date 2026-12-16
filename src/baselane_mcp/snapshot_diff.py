"""Compare caller-supplied transaction snapshots without connecting to Baselane."""
import json

from baselane_mcp.service import InconsistentSnapshot


def compare_snapshots(before, after, limit=100, offset=0):
    if type(limit) is not int or not 1 <= limit <= 500:
        raise ValueError('limit must be from 1 to 500')
    if type(offset) is not int or offset < 0:
        raise ValueError('offset must be a nonnegative integer')

    def index(rows):
        if not isinstance(rows, list):
            raise InconsistentSnapshot('each snapshot must be an array')
        result = {}
        for row in rows:
            if (not isinstance(row, dict) or type(row.get('id')) not in (str, int)
                    or not str(row['id']).strip() or str(row['id']) in result):
                raise InconsistentSnapshot('snapshot has missing, invalid or duplicate transaction IDs')
            try:
                json.dumps(row, sort_keys=True, allow_nan=False)
            except (TypeError, ValueError) as exc:
                raise InconsistentSnapshot('snapshot contains invalid JSON values') from exc
            result[str(row['id'])] = row
        return result

    old, new = index(before), index(after)
    changes = []
    for identifier in sorted(old.keys() | new.keys()):
        if identifier not in old:
            changes.append({'id': identifier, 'type': 'added', 'transaction': new[identifier]})
        elif identifier not in new:
            changes.append({'id': identifier, 'type': 'removed', 'transaction': old[identifier]})
        else:
            fields = []
            for key in sorted(old[identifier].keys() | new[identifier].keys()):
                was, now = key in old[identifier], key in new[identifier]
                if was != now or (was and json.dumps(old[identifier][key], sort_keys=True, allow_nan=False) !=
                                  json.dumps(new[identifier][key], sort_keys=True, allow_nan=False)):
                    fields.append({'field': key, 'before_present': was, 'before': old[identifier].get(key),
                                   'after_present': now, 'after': new[identifier].get(key)})
            if fields:
                changes.append({'id': identifier, 'type': 'changed', 'fields': fields})
    counts = {kind: sum(item['type'] == kind for item in changes) for kind in ('added', 'removed', 'changed')}
    return {'counts': counts, 'matched': len(changes), 'offset': offset,
            'truncated': offset + limit < len(changes), 'changes': changes[offset:offset + limit],
            'note': 'Caller-supplied snapshots may be incomplete or stale; removal does not prove deletion.'}
