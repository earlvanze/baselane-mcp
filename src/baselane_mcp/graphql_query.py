"""Execute a parsed, read-only GraphQL document through the fixed connector."""
import json
from typing import Any, Callable

from graphql import GraphQLError, OperationType, parse
from graphql.language.ast import FragmentDefinitionNode, OperationDefinitionNode


def run_query(request: Callable[[dict[str, Any]], dict[str, Any]], query: str,
              variables: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run exactly one query operation; mutations and subscriptions are rejected."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError('query must be a nonempty GraphQL document')
    if variables is not None and not isinstance(variables, dict):
        raise ValueError('variables must be a JSON object or null')
    try:
        json.dumps(variables, allow_nan=False)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError('variables must contain JSON values') from exc
    try:
        document = parse(query)
    except (GraphQLError, RecursionError) as exc:
        raise ValueError('invalid GraphQL document') from exc
    operations = [node for node in document.definitions if isinstance(node, OperationDefinitionNode)]
    if (len(operations) != 1 or operations[0].operation is not OperationType.QUERY
            or any(not isinstance(node, (OperationDefinitionNode, FragmentDefinitionNode))
                   for node in document.definitions)):
        raise ValueError('document must contain exactly one query operation and no mutations or subscriptions')
    payload = {'query': query, 'variables': variables or {}}
    if operations[0].name is not None:
        payload['operationName'] = operations[0].name.value
    response = request(payload)
    if (not isinstance(response, dict) or response.get('errors')
            or not isinstance(response.get('data'), dict)):
        raise ValueError('GraphQL query response is incomplete or returned errors')
    return {'data': response['data'], 'note': 'Unofficial API; results may contain private account data.'}
