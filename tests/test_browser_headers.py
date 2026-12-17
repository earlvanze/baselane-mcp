import json
import unittest
from unittest.mock import MagicMock, patch

from baselane_mcp.browser_headers import capture_browser_headers


class BrowserHeadersTests(unittest.TestCase):
    def run_capture(self, events, target_url='https://app.baselane.com/transactions'):
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps([
            {'type': 'page', 'id': 'abc', 'url': target_url}
        ]).encode()
        opener = MagicMock()
        opener.open.return_value = response
        socket = MagicMock()
        socket.__enter__.return_value.recv.side_effect = [json.dumps(event) for event in events]
        with patch('baselane_mcp.browser_headers.urllib.request.build_opener', return_value=opener), \
             patch('baselane_mcp.browser_headers.connect', return_value=socket):
            return capture_browser_headers(9222)

    def test_capture_selects_only_configured_eligible_tab(self):
        targets = [{'type':'page', 'id':'first', 'url':'https://app.baselane.com/rent'},
                   {'type':'page', 'id':'second', 'url':'https://app.baselane.com/transactions'},
                   {'type':'page', 'id':'login', 'url':'https://app.baselane.com/login'}]
        response = MagicMock()
        response.__enter__.return_value.read.return_value = json.dumps(targets).encode()
        opener = MagicMock()
        opener.open.return_value = response
        ws = MagicMock()
        ws.__enter__.return_value.recv.return_value = json.dumps({'id':1, 'result':{'result':{'value':False}}})
        with patch('baselane_mcp.browser_headers.urllib.request.build_opener', return_value=opener), \
             patch('baselane_mcp.browser_headers.connect', return_value=ws) as connect:
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'second'}), self.assertRaises(ValueError):
                capture_browser_headers(9222)
            self.assertTrue(connect.call_args.args[0].endswith('/second'))
            connect.reset_mock()
            for selected in ('missing', 'login', '../bad'):
                with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':selected}), self.assertRaises(ValueError):
                    capture_browser_headers(9222)
                connect.assert_not_called()

    def test_only_correlated_endpoint_headers_are_returned(self):
        events = [
            {'id': 1, 'result': {'result': {'value': True}}},
            {'id': 2, 'result': {}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'other', 'headers': {'cookie': 'wrong', 'x-firebase-appcheck': 'wrong'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'other', 'request': {'url': 'https://other.invalid/graphql', 'method': 'POST'}}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'actual', 'headers': {'Cookie': 'synthetic-cookie', 'X-Firebase-AppCheck': 'synthetic-check', 'unrelated': 'ignored'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'actual', 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
            {'id': 4, 'result': {'result': {'value': True}}},
        ]
        self.assertEqual(self.run_capture(events), {'cookie': 'synthetic-cookie', 'x-firebase-appcheck': 'synthetic-check'})

    def test_rejects_non_baselane_target_and_navigation(self):
        with self.assertRaises(ValueError):
            self.run_capture([], 'https://app.baselane.com.example.invalid/')
        events = [{'id': 1, 'result': {'result': {'value': False}}}]
        with self.assertRaises(ValueError):
            self.run_capture(events)

    def test_does_not_accept_credentials_from_other_requests(self):
        events = [
            {'id': 1, 'result': {'result': {'value': True}}}, {'id': 2, 'result': {}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'a', 'headers': {'cookie': 'synthetic-cookie'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'a', 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'b', 'headers': {'x-firebase-appcheck': 'synthetic-check'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'b', 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
        ]
        with self.assertRaises((ValueError, StopIteration)):
            self.run_capture(events)

    def test_rejects_navigation_after_capture(self):
        events = [
            {'id': 1, 'result': {'result': {'value': True}}}, {'id': 2, 'result': {}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'a', 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'a', 'headers': {'cookie': 'synthetic-cookie', 'x-firebase-appcheck': 'synthetic-check'}}},
            {'id': 4, 'result': {'result': {'value': False}}},
        ]
        with self.assertRaises(ValueError):
            self.run_capture(events)

    def test_redirected_request_cannot_supply_headers(self):
        events = [
            {'id': 1, 'result': {'result': {'value': True}}}, {'id': 2, 'result': {}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'a', 'request': {'url': 'https://other.invalid/', 'method': 'POST'}}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'a', 'headers': {'cookie': 'synthetic-cookie', 'x-firebase-appcheck': 'synthetic-check'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'a', 'redirectResponse': {}, 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
            {'id': 4, 'result': {'result': {'value': True}}},
        ]
        with self.assertRaises((ValueError, StopIteration)):
            self.run_capture(events)
        events[-1:] = [
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'b', 'headers': {'cookie': 'fresh-cookie', 'x-firebase-appcheck': 'fresh-check'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'b', 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
            {'id': 4, 'result': {'result': {'value': True}}},
        ]
        self.assertEqual(self.run_capture(events), {'cookie': 'fresh-cookie', 'x-firebase-appcheck': 'fresh-check'})


if __name__ == '__main__':
    unittest.main()
