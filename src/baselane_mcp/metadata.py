"""Read property and transaction category identifiers from Baselane."""
from __future__ import annotations

from typing import Any, Callable

from baselane_mcp.retag import RetagError

_PROPERTY_QUERY = 'query PropertyList { property { id name address } }'
_TAG_QUERY = 'query TagList { tag { type subType { id name subType { id name subType { id name } } } } }'
_MAX_ROWS = 5000


def _data(request: Callable[[dict[str, Any]], dict[str, Any]], name: str, query: str, field: str) -> list[Any]:
    response = request({'operationName': name, 'variables': {}, 'query': query})
    if not isinstance(response, dict) or response.get('errors') or not isinstance(response.get('data'), dict):
        raise RetagError('metadata request failed')
    rows = response['data'].get(field)
    if not isinstance(rows, list) or len(rows) > _MAX_ROWS:
        raise RetagError('metadata response is missing or too large')
    return rows


def list_properties(request: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    result = []
    seen = set()
    for row in _data(request, 'PropertyList', _PROPERTY_QUERY, 'property'):
        address = row.get('address') if isinstance(row, dict) else None
        valid_address = (address is None or isinstance(address, str) or
                         (isinstance(address, dict) and all(isinstance(key, str) and
                          (value is None or isinstance(value, str)) for key, value in address.items())))
        if (not isinstance(row, dict) or type(row.get('id')) not in (str, int) or not str(row['id']).strip()
                or not isinstance(row.get('name'), (str, type(None)))
                or not valid_address
                or 'name' not in row or 'address' not in row):
            raise RetagError('incomplete property metadata')
        identifier = str(row['id'])
        if identifier in seen:
            raise RetagError('duplicate property ID in metadata')
        seen.add(identifier)
        result.append({'id': identifier, 'name': row['name'], 'address': row['address']})
    return {'properties': result}


def list_categories(request: Callable[[dict[str, Any]], dict[str, Any]]) -> dict[str, Any]:
    """Flatten the category hierarchy while retaining its type and parent path."""
    result: list[dict[str, Any]] = []
    seen: set[str] = set()

    def visit(children: Any, category_type: str, path: list[str], depth: int) -> None:
        if not isinstance(children, list):
            raise RetagError('incomplete category metadata')
        for node in children:
            if (not isinstance(node, dict) or type(node.get('id')) not in (str, int) or not str(node['id']).strip()
                    or not isinstance(node.get('name'), str) or not node['name'].strip()):
                raise RetagError('incomplete category metadata')
            identifier = str(node['id'])
            if identifier in seen or len(result) >= _MAX_ROWS:
                raise RetagError('duplicate or excessive category metadata')
            seen.add(identifier)
            name = node['name']
            result.append({'id': identifier, 'name': name, 'type': category_type, 'parent_path': path})
            if depth < 3:
                if 'subType' not in node:
                    raise RetagError('incomplete category hierarchy')
                visit(node['subType'] if node['subType'] is not None else [], category_type, path + [name], depth + 1)

    for group in _data(request, 'TagList', _TAG_QUERY, 'tag'):
        if not isinstance(group, dict) or not isinstance(group.get('type'), str) or 'subType' not in group:
            raise RetagError('incomplete category group')
        visit(group['subType'] if group['subType'] is not None else [], group['type'], [], 1)
    return {'categories': result, 'max_depth': 3}
