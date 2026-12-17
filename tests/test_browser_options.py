import unittest
from unittest.mock import patch

from baselane_mcp.browser_options import inspect
from test_statements import socket


class OptionsResponseTests(unittest.TestCase):
    def test_only_validated_fields_are_returned(self):
        value = {'status': 'ok', 'label': 'Category', 'multiple': False,
                 'total': 1, 'offset': 0, 'options': [
                     {'label': 'Rent', 'value': 'rent', 'disabled': False, 'selected': True}],
                 'unexpected': 'PRIVATE RESPONSE DATA'}
        with patch('baselane_mcp.browser_options._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_options.connect', return_value=socket(value)):
            result = inspect(0)
        self.assertEqual(result['options'], value['options'])
        self.assertNotIn('unexpected', result)
        value['offset'] = False
        with patch('baselane_mcp.browser_options._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_options.connect', return_value=socket(value)):
            self.assertEqual(inspect(0), {'error': 'browser_request_failed'})
