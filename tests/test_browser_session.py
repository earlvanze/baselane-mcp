import json
import shutil
import subprocess
import unittest
from unittest.mock import patch, MagicMock

from baselane_mcp.browser_session import check_browser_session, verify_connector_authentication


def browser(targets):
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(targets).encode()
    opener = MagicMock()
    opener.open.return_value = response
    return opener


class BrowserSessionTests(unittest.TestCase):
    def test_browser_url_must_be_exact_baselane_host(self):
        targets = [{'type': 'page', 'url': 'https://app.baselane.com.example.test/', 'id': 'a'}]
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)), patch('baselane_mcp.browser_session.connect') as ws:
            self.assertEqual(check_browser_session()['reason'], 'no_baselane_tab')
            ws.assert_not_called()

    def test_selected_tab_is_used_and_ineligible_tab_is_rejected(self):
        targets = [{'type':'page', 'url':'https://app.baselane.com/rent', 'id':'first'},
                   {'type':'page', 'url':'https://app.baselane.com/transactions', 'id':'second'},
                   {'type':'page', 'url':'https://app.baselane.com/login', 'id':'login'}]
        ws = MagicMock()
        ws.__enter__.return_value.recv.return_value = json.dumps({'id':1, 'result':{'result':{'value':True}}})
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)), \
             patch('baselane_mcp.browser_session.connect', return_value=ws) as connect:
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'second'}):
                self.assertEqual(check_browser_session()['status'], 'verified')
                self.assertTrue(connect.call_args.args[0].endswith('/second'))
            connect.reset_mock()
            for selected in ('missing', 'login'):
                with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':selected}):
                    self.assertEqual(check_browser_session(refresh=True)['reason'], 'selected_browser_tab_not_found')
                    connect.assert_not_called()
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'../bad'}):
                self.assertEqual(check_browser_session()['reason'], 'invalid_cdp_target_id')
                connect.assert_not_called()

    def test_login_tab_is_not_authentication(self):
        targets = [{'type': 'page', 'url': 'https://app.baselane.com/login', 'id': 'a'}]
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)):
            self.assertEqual(check_browser_session()['reason'], 'login_page')

    def test_read_only_browser_query_returns_boolean_only(self):
        targets = [{'type': 'page', 'url': 'https://app.baselane.com/transactions', 'id': 'abc'}]
        socket = MagicMock()
        socket.__enter__.return_value.recv.return_value = json.dumps({'id': 1, 'result': {'result': {'value': True}}})
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)), patch('baselane_mcp.browser_session.connect', return_value=socket) as connect:
            self.assertEqual(check_browser_session(), {'status': 'verified', 'method': 'browser_read_only_query'})
            self.assertEqual(connect.call_args.args[0], 'ws://127.0.0.1:9222/devtools/page/abc')
            sent = json.loads(socket.__enter__.return_value.send.call_args.args[0])
            self.assertEqual(sent['method'], 'Runtime.evaluate')
            self.assertNotIn('mutation', sent['params']['expression'].lower())

    def test_refresh_captures_only_correlated_graphql_appcheck(self):
        targets = [{'type': 'page', 'url': 'https://app.baselane.com/transactions', 'id': 'abc'}]
        messages = [
            {'id': 10, 'result': {}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'other', 'headers': {'x-firebase-appcheck': 'wrong'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'other', 'request': {'url': 'https://example.test/graphql', 'method': 'POST'}}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'actual', 'headers': {'X-Firebase-AppCheck': 'synthetic-appcheck', 'Cookie': 'synthetic-cookie'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'actual', 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
            {'id': 1, 'result': {'result': {'value': True}}},
        ]
        socket = MagicMock()
        socket.__enter__.return_value.recv.side_effect = [json.dumps(m) for m in messages]
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)), patch('baselane_mcp.browser_session.connect', return_value=socket):
            result = check_browser_session(refresh=True)
        self.assertEqual(result, {'status': 'verified', 'method': 'browser_read_only_query'})
        calls = [json.loads(c.args[0]) for c in socket.__enter__.return_value.send.call_args_list]
        self.assertEqual([c['method'] for c in calls], ['Network.enable', 'Page.reload', 'Runtime.evaluate'])
        self.assertIn('synthetic-appcheck', calls[-1]['params']['expression'])
        self.assertNotIn('synthetic-cookie', calls[-1]['params']['expression'])
        self.assertNotIn('synthetic-appcheck', json.dumps(result))

    def test_refresh_failure_does_not_expose_protocol_errors(self):
        targets = [{'type': 'page', 'url': 'https://app.baselane.com/transactions', 'id': 'abc'}]
        socket = MagicMock()
        socket.__enter__.return_value.recv.return_value = json.dumps({'id': 10, 'error': {'message': 'sensitive'}})
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)), patch('baselane_mcp.browser_session.connect', return_value=socket):
            self.assertEqual(check_browser_session(refresh=True), {'status': 'unverified', 'reason': 'browser_appcheck_unavailable'})

    def test_refresh_ignores_redirected_request_headers(self):
        from baselane_mcp.browser_session import _capture_appcheck_after_reload
        messages = [
            {'id': 10, 'result': {}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'a', 'request': {'url': 'https://other.invalid/', 'method': 'POST'}}},
            {'method': 'Network.requestWillBeSentExtraInfo', 'params': {'requestId': 'a', 'headers': {'x-firebase-appcheck': 'synthetic-check'}}},
            {'method': 'Network.requestWillBeSent', 'params': {'requestId': 'a', 'redirectResponse': {}, 'request': {'url': 'https://orchestration.baselane.com/graphql', 'method': 'POST'}}},
        ]
        socket = MagicMock()
        socket.recv.side_effect = [*(json.dumps(m) for m in messages), TimeoutError()]
        with self.assertRaises(TimeoutError):
            _capture_appcheck_after_reload(socket)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required to execute the browser expression')
    def test_browser_expression_rejects_navigation_before_or_during_query(self):
        targets = [{'type': 'page', 'url': 'https://app.baselane.com/transactions', 'id': 'abc'}]
        socket = MagicMock()
        socket.__enter__.return_value.recv.return_value = json.dumps({'id': 1, 'result': {'result': {'value': True}}})
        with patch('baselane_mcp.browser_session.urllib.request.build_opener', return_value=browser(targets)), \
                patch('baselane_mcp.browser_session.connect', return_value=socket):
            check_browser_session()
        sent = json.loads(socket.__enter__.return_value.send.call_args.args[0])
        expression = sent['params']['expression']
        script = """
const [origin, pathname, move] = process.argv.slice(1);
global.location = {origin, pathname};
global.fetch = async () => ({ok: true, json: async () => {
  if (move === 'yes') global.location = {origin: 'https://example.test', pathname: '/'};
  return {data: {bankAccounts: []}};
}});
(async () => process.stdout.write(JSON.stringify(await eval(process.env.TEST_EXPRESSION))))();
"""
        import os
        env = dict(os.environ, TEST_EXPRESSION=expression)
        for origin, path, move, expected in (
                ('https://app.baselane.com', '/transactions', 'no', True),
                ('https://example.test', '/transactions', 'no', False),
                ('https://app.baselane.com', '/login', 'no', False),
                ('https://app.baselane.com', '/transactions', 'yes', False)):
            with self.subTest(origin=origin, path=path, move=move):
                output = subprocess.check_output([shutil.which('node'), '-e', script, origin, path, move], env=env, text=True)
                self.assertEqual(json.loads(output), expected)

    def test_connector_result_does_not_expose_accounts(self):
        with patch('baselane_mcp.browser_session.Connector.from_environment') as factory:
            factory.return_value._request.return_value = {'data': {'bankAccounts': [{'accountName': 'private'}]}}
            self.assertEqual(verify_connector_authentication(), {'status': 'verified', 'method': 'connector_read_only_query'})
            factory.return_value._request.return_value = {'data': {'bankAccounts': []}, 'errors': [{'message': 'private'}]}
            self.assertEqual(verify_connector_authentication(), {'status': 'unverified', 'reason': 'connector_request_failed'})
            factory.return_value._request.side_effect = ValueError('private error')
            self.assertEqual(verify_connector_authentication(), {'status': 'unverified', 'reason': 'connector_request_failed'})
