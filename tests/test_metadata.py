import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from baselane_mcp.metadata import list_properties, list_categories
from baselane_mcp.retag import RetagError


class MetadataTests(unittest.TestCase):
    def test_large_metadata_responses_are_not_limited_by_item_count(self):
        properties = [{'id': str(i), 'name': 'Property', 'address': None} for i in range(5101)]
        categories = [{'id': str(i), 'name': 'Category', 'subType': []} for i in range(5101)]
        self.assertEqual(len(list_properties(lambda _: {'data': {'property': properties}})['properties']), 5101)
        response = {'data': {'tag': [{'type': 'EXPENSE', 'subType': categories}]}}
        self.assertEqual(len(list_categories(lambda _: response)['categories']), 5101)

    def test_properties_and_categories_include_usable_ids(self):
        requests = []
        def request(payload):
            requests.append(payload)
            if payload['operationName'] == 'PropertyList':
                return {'data': {'property': [{'id': 42, 'name': 'Example', 'address': None}]}}
            return {'data': {'tag': [{'type': 'EXPENSE', 'subType': [
                {'id': '1', 'name': 'Repairs', 'subType': [
                    {'id': '2', 'name': 'Plumbing', 'subType': [{'id': '3', 'name': 'Fixtures'}]}]}]}]}}
        self.assertEqual(list_properties(request)['properties'][0]['id'], '42')
        categories = list_categories(request)['categories']
        self.assertEqual(categories[-1], {'id': '3', 'name': 'Fixtures', 'type': 'EXPENSE',
                                          'parent_path': ['Repairs', 'Plumbing']})
        self.assertEqual([r['operationName'] for r in requests], ['PropertyList', 'TagList'])

    def test_rejects_incomplete_or_duplicate_results(self):
        with self.assertRaises(RetagError):
            list_properties(lambda _: {'data': {'property': [{'id': '1', 'name': 'Example'}]}})
        with self.assertRaises(RetagError):
            list_categories(lambda _: {'data': {'tag': [{'type': 'x', 'subType': [{'id': '1', 'name': 'A'}]}]}})
        duplicate = {'id': '1', 'name': 'A', 'subType': []}
        with self.assertRaises(RetagError):
            list_categories(lambda _: {'data': {'tag': [{'type': 'x', 'subType': [duplicate, duplicate]}]}})

    def test_property_structured_address_and_invalid_address(self):
        address = {'address': '123 Example Road', 'city': 'Example', 'state': 'CA', 'unit': '', 'zipCode': '00000'}
        request = lambda _: {'data': {'property': [{'id': '1', 'name': 'Example', 'address': address}]}}
        self.assertEqual(list_properties(request)['properties'][0]['address'], address)
        for invalid in ([], {'city': []}, {'city': True}):
            with self.subTest(address=invalid), self.assertRaises(RetagError):
                list_properties(lambda _: {'data': {'property': [{'id': '1', 'name': 'Example', 'address': invalid}]}})

    def test_graphql_error_is_not_an_empty_list(self):
        with self.assertRaises(RetagError):
            list_categories(lambda _: {'errors': [{'message': 'failed'}], 'data': {'tag': []}})


if __name__ == '__main__':
    unittest.main()
