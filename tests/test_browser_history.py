import json
import unittest
from unittest.mock import MagicMock, patch

from baselane_mcp.browser_history import inspect_history, navigate_history


class HistoryTests(unittest.TestCase):
    def setUp(self):
        self.history = {'currentIndex': 1, 'entries': [
            {'id': 5, 'url': 'https://app.baselane.com/transactions?private=secret#fragment'},
            {'id': 6, 'url': 'https://app.baselane.com/leases'},
            {'id': 7, 'url': 'https://external.example/'},
        ]}
        self.ws = MagicMock()
        self.socket = MagicMock()
        self.socket.__enter__.return_value = self.ws
        self.ws.recv.side_effect = self.response
        self.target_patch = patch('baselane_mcp.browser_history._browser_target', return_value=(9222, 'tab1'))
        self.connect_patch = patch('baselane_mcp.browser_history.connect', return_value=self.socket)
        self.target_patch.start()
        self.connect_patch.start()
        self.addCleanup(self.target_patch.stop)
        self.addCleanup(self.connect_patch.stop)

    def response(self, **kwargs):
        request = json.loads(self.ws.send.call_args.args[0])
        result = self.history if request['method'] == 'Page.getNavigationHistory' else {}
        return json.dumps({'id': request['id'], 'result': result})

    def test_preview_and_navigate_exact_entry_without_exposing_query(self):
        result = inspect_history()
        self.assertEqual(result['back']['path'], '/transactions')
        self.assertTrue(result['back']['has_query'])
        self.assertTrue(result['back']['has_fragment'])
        self.assertIsNone(result['forward'])
        self.assertNotIn('secret', json.dumps(result))
        digest = result['back']['sha256']
        result = navigate_history('back', digest, True)
        self.assertEqual(result['status'], 'requested')
        request = json.loads(self.ws.send.call_args.args[0])
        self.assertEqual((request['method'], request['params']), ('Page.navigateToHistoryEntry', {'entryId': 5}))

    def test_changed_history_or_other_target_does_not_navigate(self):
        digest = inspect_history()['back']['sha256']
        self.history['entries'][0]['url'] += 'changed'
        self.assertEqual(navigate_history('back', digest, True), {'error': 'history_changed'})
        self.assertEqual(json.loads(self.ws.send.call_args.args[0])['method'], 'Page.getNavigationHistory')
        self.history['entries'][0]['url'] = 'https://app.baselane.com/login'
        self.assertIsNone(inspect_history()['back'])
        self.target_patch.stop()
        with patch('baselane_mcp.browser_history._browser_target', return_value=(9222, 'tab2')):
            self.history['entries'][0]['url'] = 'https://app.baselane.com/transactions?private=secret#fragment'
            self.assertEqual(navigate_history('back', digest, True), {'error': 'history_changed'})

    def test_confirmation_and_uncertain_outcome(self):
        digest = inspect_history()['back']['sha256']
        with self.assertRaises(ValueError):
            navigate_history('back', digest, False)
        def fail_on_navigation(**kwargs):
            request = json.loads(self.ws.send.call_args.args[0])
            if request['method'] == 'Page.navigateToHistoryEntry':
                raise TimeoutError()
            return self.response(**kwargs)
        self.ws.recv.side_effect = fail_on_navigation
        self.assertEqual(navigate_history('back', digest, True)['error'], 'navigation_unconfirmed')

    def test_malformed_current_history_is_not_used(self):
        self.history['entries'][1]['url'] = 'https://other.example/'
        self.assertEqual(inspect_history(), {'error': 'history_unavailable'})


if __name__ == '__main__':
    unittest.main()
