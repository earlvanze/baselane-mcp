import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_navigation import navigate_browser_section, navigate_browser_path
from test_statements import opener, socket


class BrowserNavigationTests(unittest.TestCase):
    def test_requires_explicit_confirmation_and_known_destination(self):
        for section, confirm in [('rent', False), ('https://example.com', True), ('rent', 1)]:
            with self.subTest(section=section, confirm=confirm), self.assertRaises(ValueError):
                navigate_browser_section(section, confirm)

    def test_relative_path_navigation_requires_confirmation_and_rejects_external_urls(self):
        for path, confirm in [('/properties', False), ('//other.example/path', True),
                              ('https://other.example', True), ('/\\other.example', True),
                              ('/path\nother', True), ('', True), ('/' + 'a' * 2048, True),
                              ('/properties', 1)]:
            with self.subTest(path=path, confirm=confirm), self.assertRaises(ValueError):
                navigate_browser_path(path, confirm)
        target = {'type':'page', 'url':'https://app.baselane.com/leases', 'id':'tab1'}
        ws = socket({'status':'requested'})
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_navigation.connect', return_value=ws):
            self.assertEqual(navigate_browser_path('/properties?filter=active#details', True)['status'], 'requested')
        expression = json.loads(ws.__enter__.return_value.send.call_args.args[0])['params']['expression']
        self.assertIn('https://app.baselane.com/properties?filter=active#details', expression)

    def test_selects_one_tab_and_sends_only_fixed_destination(self):
        target = {'type': 'page', 'url': 'https://app.baselane.com/leases', 'id': 'tab1'}
        ws = socket({'status': 'requested'})
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_navigation.connect', return_value=ws):
            result = navigate_browser_section('statements', True)
        self.assertEqual(result['status'], 'requested')
        payload = json.loads(ws.__enter__.return_value.send.call_args.args[0])
        self.assertIn('https://app.baselane.com/banking/statements', payload['params']['expression'])
        self.assertNotIn(target['url'], payload['params']['expression'])

    def test_wrong_page_and_uncertain_outcome(self):
        target = {'type': 'page', 'url': 'https://app.baselane.com/leases', 'id': 'tab1'}
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_navigation.connect', return_value=socket({'error': 'wrong_page'})):
            self.assertEqual(navigate_browser_section('rent', True)['error'], 'wrong_page')
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_navigation.connect', side_effect=RuntimeError()):
            self.assertEqual(navigate_browser_section('rent', True)['error'], 'navigation_unconfirmed')

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_script_navigates_only_from_baselane(self):
        target = {'type': 'page', 'url': 'https://app.baselane.com/leases', 'id': 'tab1'}
        ws = socket({'status': 'requested'})
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_navigation.connect', return_value=ws):
            navigate_browser_section('statements', True)
        expression = json.loads(ws.__enter__.return_value.send.call_args.args[0])['params']['expression']
        harness = r"""
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
let destination = null;
global.location = {origin:input.origin, pathname:input.path, assign:u => {destination=u}};
process.stdout.write(JSON.stringify({result:eval(input.expression), destination}));
"""
        for origin, path, expected in [('https://app.baselane.com', '/leases', True),
                                       ('https://other.example', '/leases', False),
                                       ('https://app.baselane.com', '/login', False)]:
            result = subprocess.run(['node', '-e', harness], input=json.dumps(
                {'origin': origin, 'path': path, 'expression': expression}), text=True,
                capture_output=True, check=True, timeout=10)
            value = json.loads(result.stdout)
            self.assertEqual(value['destination'] == 'https://app.baselane.com/banking/statements', expected)
            self.assertEqual(value['result'], {'status': 'requested'} if expected else {'error': 'wrong_page'})

    def test_available_sections_have_fixed_destinations(self):
        expected = {'dashboard': '/dashboard', 'cards': '/banking/cards', 'rent': '/leases',
                    'payments': '/leases', 'lease_agreements': '/lease_agreement',
                    'tenants': '/tenants', 'loans': '/loans', 'statements': '/banking/statements',
                    'transactions': '/transactions', 'reports': '/cashflow', 'tax_center': '/tax-center'}
        target = {'type': 'page', 'url': 'https://app.baselane.com/leases', 'id': 'tab1'}
        for section, path in expected.items():
            with self.subTest(section=section):
                ws = socket({'status': 'requested'})
                with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
                     patch('baselane_mcp.browser_navigation.connect', return_value=ws):
                    self.assertEqual(navigate_browser_section(section, True)['section'], section)
                expression = json.loads(ws.__enter__.return_value.send.call_args.args[0])['params']['expression']
                self.assertIn('https://app.baselane.com' + path, expression)
