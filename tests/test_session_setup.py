import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.session_setup import main, write_headers
from baselane_mcp.retag import RetagError


class SessionSetupTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name) / 'private'
        if os.name == 'nt':
            mock = patch('baselane_mcp.connector.windows_private', return_value=True)
            mock.start(); self.addCleanup(mock.stop)

    def test_create_private_file_and_refuse_overwrite(self):
        path, state = write_headers(self.directory, {'cookie': 'synthetic-cookie', 'x-firebase-appcheck': 'synthetic-check'})
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'synthetic-cookie', 'x-firebase-appcheck': 'synthetic-check'})
        self.assertTrue(state.is_dir())
        if os.name != 'nt':
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(state.stat().st_mode & 0o777, 0o700)
        with self.assertRaises(FileExistsError):
            write_headers(self.directory, {'cookie': 'replacement'})
        self.assertEqual(json.loads(path.read_text())['cookie'], 'synthetic-cookie')

    def test_refresh_replaces_headers_and_preserves_receipts(self):
        path, state = write_headers(self.directory, {'cookie': 'old'})
        receipt = state / 'receipt.txt'
        receipt.write_text('existing state')
        self.assertEqual(write_headers(self.directory, {'authorization': 'new'}, refresh=True), (path, state))
        self.assertEqual(json.loads(path.read_text()), {'authorization': 'new'})
        self.assertEqual(receipt.read_text(), 'existing state')
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ['headers.json', 'state'])

    def test_refresh_failure_preserves_existing_headers(self):
        path, _ = write_headers(self.directory, {'cookie': 'old'})
        with patch('baselane_mcp.session_setup.os.replace', side_effect=OSError('failure')):
            with self.assertRaises(OSError):
                write_headers(self.directory, {'cookie': 'new'}, refresh=True)
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'old'})
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ['headers.json', 'state'])

    def test_refresh_requires_existing_private_session(self):
        with self.assertRaises(ValueError):
            write_headers(self.directory, {'cookie': 'new'}, refresh=True)
        self.assertFalse(self.directory.exists())
        path, _ = write_headers(self.directory, {'cookie': 'old'})
        if os.name != 'nt':
            path.unlink()
            path.symlink_to(self.directory / 'elsewhere')
            with self.assertRaises(RetagError):
                write_headers(self.directory, {'cookie': 'new'}, refresh=True)
            self.assertFalse((self.directory / 'elsewhere').exists())

    def test_invalid_headers_and_symlink_are_rejected(self):
        for headers in ({}, {'cookie': 'fake\nheader'}, {'cookie': 'value', 'unexpected': 'value'}):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                write_headers(self.directory, headers)
        if os.name != 'nt':
            self.directory.mkdir(mode=0o700)
            (self.directory / 'headers.json').symlink_to(self.directory / 'elsewhere')
            with self.assertRaises(FileExistsError):
                write_headers(self.directory, {'cookie': 'synthetic'})
            self.assertFalse((self.directory / 'elsewhere').exists())

    def test_cli_prints_only_paths_and_does_not_verify_by_default(self):
        out, err = io.StringIO(), io.StringIO()
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory)]), patch('sys.stdin.isatty', return_value=True), patch('sys.stderr.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['secret-value', '', 'another-secret', '']), patch('baselane_mcp.session_setup.Connector') as connector, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            # redirect_stderr replaces sys.stderr after the patch; mark the stream as a terminal.
            err.isatty = lambda: True
            main()
        self.assertNotIn('secret-value', out.getvalue() + err.getvalue())
        self.assertNotIn('another-secret', out.getvalue() + err.getvalue())
        connector.assert_not_called()
        self.assertTrue((self.directory / 'headers.json').exists())

    def test_cli_refresh_uses_masked_input(self):
        path, state = write_headers(self.directory, {'cookie': 'old'})
        (state / 'receipt.txt').write_text('retained')
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--refresh']), patch('sys.stdin.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            main()
        self.assertNotIn('new-secret', out.getvalue() + err.getvalue())
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'new-secret'})
        self.assertEqual((state / 'receipt.txt').read_text(), 'retained')

    def test_verified_refresh_preserves_old_headers_on_failed_check(self):
        path, state = write_headers(self.directory, {'cookie': 'old'})
        (state / 'receipt.txt').write_text('retained')
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--refresh', '--verify']), patch('sys.stdin.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), patch('baselane_mcp.session_setup.Connector') as connector, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            connector.return_value._request.return_value = {'errors': [{'message': 'sensitive-detail'}]}
            with self.assertRaises(SystemExit) as result:
                main()
        self.assertEqual(result.exception.code, 1)
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'old'})
        self.assertEqual((state / 'receipt.txt').read_text(), 'retained')
        self.assertEqual(sorted(p.name for p in self.directory.iterdir()), ['headers.json', 'state'])
        self.assertNotIn('new-secret', out.getvalue() + err.getvalue())
        self.assertNotIn('sensitive-detail', out.getvalue() + err.getvalue())

    def test_verified_refresh_checks_staged_headers_before_replacement(self):
        path, state = write_headers(self.directory, {'cookie': 'old'})
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        def verify(staged_path, state_path):
            self.assertNotEqual(staged_path, path)
            self.assertEqual(state_path, state)
            self.assertEqual(json.loads(staged_path.read_text()), {'cookie': 'new-secret'})
            self.assertEqual(json.loads(path.read_text()), {'cookie': 'old'})
            return {'data': {'bankAccounts': []}}
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--refresh', '--verify']), patch('sys.stdin.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), patch('baselane_mcp.session_setup.Connector') as connector, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            connector.side_effect = lambda staged_path, state_path: type('FakeConnector', (), {'_request': lambda self, query: verify(staged_path, state_path)})()
            main()
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'new-secret'})
        self.assertIn('verified', out.getvalue())

    def test_verified_refresh_uses_staged_headers_with_connector(self):
        path, _ = write_headers(self.directory, {'cookie': 'old'})
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--refresh', '--verify']), patch('sys.stdin.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), patch('baselane_mcp.connector.urllib.request.build_opener') as build_opener, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            response = build_opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"data":{"bankAccounts":[]}}'
            main()
        request = build_opener.return_value.open.call_args.args[0]
        self.assertEqual(request.get_header('Cookie'), 'new-secret')
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'new-secret'})
        self.assertNotIn('new-secret', out.getvalue() + err.getvalue())

    def test_workspace_guard_checks_staged_refresh_even_without_verify_flag(self):
        path, state = write_headers(self.directory, {'cookie': 'old'})
        (state / 'receipt.txt').write_text('retained')
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch.dict(os.environ, {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'}), \
             patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--refresh']), \
             patch('sys.stdin.isatty', return_value=True), \
             patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), \
             patch('baselane_mcp.connector.urllib.request.build_opener') as build_opener, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            response = build_opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"data":{"currentWorkspace":{"id":"other"}}}'
            with self.assertRaises(SystemExit) as result:
                main()
        self.assertEqual(result.exception.code, 1)
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'old'})
        self.assertEqual((state / 'receipt.txt').read_text(), 'retained')
        self.assertEqual(build_opener.return_value.open.call_count, 1)
        self.assertNotIn('new-secret', out.getvalue() + err.getvalue())
        self.assertNotIn('other', out.getvalue() + err.getvalue())

    def test_workspace_guard_allows_matching_refresh_after_account_verification(self):
        path, _ = write_headers(self.directory, {'cookie': 'old'})
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch.dict(os.environ, {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'}), \
             patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--refresh']), \
             patch('sys.stdin.isatty', return_value=True), \
             patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), \
             patch('baselane_mcp.connector.urllib.request.build_opener') as build_opener, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            response = build_opener.return_value.open.return_value.__enter__.return_value
            response.read.side_effect = [b'{"data":{"currentWorkspace":{"id":"expected"}}}',
                                        b'{"data":{"bankAccounts":[]}}']
            main()
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'new-secret'})
        self.assertEqual(build_opener.return_value.open.call_count, 2)
        self.assertIn('configured workspace verified', out.getvalue())

    def test_workspace_guard_removes_new_headers_when_workspace_is_unverified(self):
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch.dict(os.environ, {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'}), \
             patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory)]), \
             patch('sys.stdin.isatty', return_value=True), \
             patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['new-secret', '', '', '']), \
             patch('baselane_mcp.connector.urllib.request.build_opener') as build_opener, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            build_opener.return_value.open.return_value.__enter__.return_value.read.return_value = b'{"data":{"currentWorkspace":null}}'
            with self.assertRaises(SystemExit) as result:
                main()
        self.assertEqual(result.exception.code, 1)
        self.assertFalse((self.directory / 'headers.json').exists())
        self.assertTrue((self.directory / 'state').is_dir())



    def test_cli_refuses_noninteractive_input_before_prompting(self):
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory)]), patch('sys.stdin.isatty', return_value=False), patch('baselane_mcp.session_setup.getpass.getpass') as prompt, contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit):
                main()
            prompt.assert_not_called()
        self.assertFalse(self.directory.exists())

    def test_verify_uses_fixed_read_only_query_without_printing_accounts(self):
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--verify']), patch('sys.stdin.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['secret-value', '', '', '']), patch('baselane_mcp.session_setup.Connector') as connector, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            connector.return_value._request.return_value = {'data': {'bankAccounts': [{'id': 'private-id'}]}}
            main()
            payload = connector.return_value._request.call_args.args[0]
            self.assertEqual(payload['operationName'], 'BankAccountsActive')
            self.assertNotIn('mutation', payload['query'].lower())
        self.assertNotIn('secret-value', out.getvalue() + err.getvalue())
        self.assertNotIn('private-id', out.getvalue() + err.getvalue())
        self.assertIn('verified', out.getvalue())

    def test_verify_rejects_partial_response_with_graphql_errors(self):
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--verify']), patch('sys.stdin.isatty', return_value=True), patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['secret-value', '', '', '']), patch('baselane_mcp.session_setup.Connector') as connector, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            connector.return_value._request.return_value = {'data': {'bankAccounts': []}, 'errors': [{'message': 'sensitive-detail'}]}
            with self.assertRaises(SystemExit) as result:
                main()
        self.assertEqual(result.exception.code, 1)
        self.assertIn('unverified', err.getvalue())
        self.assertNotIn('sensitive-detail', err.getvalue())
        self.assertFalse((self.directory / 'headers.json').exists())
        self.assertTrue((self.directory / 'state').is_dir())
        self.assertNotIn('BASELANE_HEADERS_FILE', out.getvalue())
        self.assertNotIn('created', out.getvalue())

        # A corrected initial setup can be retried without a refresh or cleanup.
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--verify']), \
             patch('sys.stdin.isatty', return_value=True), \
             patch('baselane_mcp.session_setup.getpass.getpass', side_effect=['corrected', '', '', '']), \
             patch('baselane_mcp.session_setup.Connector') as connector, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            connector.return_value._request.return_value = {'data': {'bankAccounts': []}}
            main()
        self.assertTrue((self.directory / 'headers.json').exists())
        self.assertIn('verified', out.getvalue())

    def test_insecure_file_is_removed_before_any_secret_is_written(self):
        with patch('baselane_mcp.session_setup._private_file', side_effect=ValueError('bad acl')):
            with self.assertRaises(ValueError):
                write_headers(self.directory, {'cookie': 'synthetic'})
        self.assertFalse((self.directory / 'headers.json').exists())

    def test_browser_setup_verifies_and_never_prints_captured_headers(self):
        out, err = io.StringIO(), io.StringIO()
        err.isatty = lambda: True
        with patch('sys.argv', ['baselane-session-setup', '--directory', str(self.directory), '--from-browser']), \
             patch('sys.stdin.isatty', return_value=True), \
             patch('baselane_mcp.session_setup.capture_browser_headers', return_value={'cookie': 'synthetic-cookie', 'x-firebase-appcheck': 'synthetic-check'}) as capture, \
             patch('baselane_mcp.session_setup.Connector') as connector, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            connector.return_value._request.return_value = {'data': {'bankAccounts': []}}
            main()
        capture.assert_called_once()
        self.assertIn('verified', out.getvalue())
        self.assertNotIn('synthetic-cookie', out.getvalue() + err.getvalue())
        self.assertNotIn('synthetic-check', out.getvalue() + err.getvalue())

    def test_unattended_browser_refresh_verifies_workspace_and_preserves_state(self):
        path, state = write_headers(self.directory, {'cookie': 'old'})
        (state / 'receipt.txt').write_text('retained')
        argv = ['baselane-session-setup', '--directory', str(self.directory), '--from-browser',
                '--refresh', '--non-interactive']
        out, err = io.StringIO(), io.StringIO()
        with patch.dict(os.environ, {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'}), \
             patch('sys.argv', argv), patch('sys.stdin.isatty', return_value=False), \
             patch('baselane_mcp.session_setup.capture_browser_headers', return_value={'cookie': 'new-secret'}), \
             patch('baselane_mcp.connector.urllib.request.build_opener') as opener, \
             patch('baselane_mcp.session_setup.getpass.getpass') as prompt, \
             contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.side_effect = [b'{"data":{"currentWorkspace":{"id":"expected"}}}',
                                         b'{"data":{"bankAccounts":[]}}']
            main()
            prompt.assert_not_called()
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'new-secret'})
        self.assertEqual((state / 'receipt.txt').read_text(), 'retained')
        self.assertNotIn('new-secret', out.getvalue() + err.getvalue())
        self.assertEqual(opener.return_value.open.call_count, 2)

    def test_unattended_refresh_fails_closed_before_capture_and_on_wrong_workspace(self):
        path, _ = write_headers(self.directory, {'cookie': 'old'})
        base = ['baselane-session-setup', '--directory', str(self.directory), '--non-interactive']
        for flags, env in ((['--refresh', '--from-browser'], {}),
                           (['--refresh'], {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'}),
                           (['--from-browser'], {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'})):
            with self.subTest(flags=flags), patch.dict(os.environ, env, clear=True), \
                 patch('sys.argv', base + flags), \
                 patch('baselane_mcp.session_setup.capture_browser_headers') as capture, \
                 contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                main()
            capture.assert_not_called()
        with patch.dict(os.environ, {'BASELANE_EXPECTED_WORKSPACE_ID': 'expected'}), \
             patch('sys.argv', base + ['--refresh', '--from-browser']), \
             patch('baselane_mcp.session_setup.capture_browser_headers', return_value={'cookie': 'new-secret'}), \
             patch('baselane_mcp.connector.urllib.request.build_opener') as opener, \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            response = opener.return_value.open.return_value.__enter__.return_value
            response.read.return_value = b'{"data":{"currentWorkspace":{"id":"other"}}}'
            with self.assertRaises(SystemExit) as result:
                main()
            self.assertEqual(result.exception.code, 1)
        self.assertEqual(json.loads(path.read_text()), {'cookie': 'old'})

    def test_failed_browser_setup_does_not_replace_or_leave_credentials(self):
        for refresh in (False, True):
            with self.subTest(refresh=refresh):
                if refresh:
                    path, _ = write_headers(self.directory, {'cookie': 'old'})
                out, err = io.StringIO(), io.StringIO()
                err.isatty = lambda: True
                argv = ['baselane-session-setup', '--directory', str(self.directory), '--from-browser']
                if refresh:
                    argv.append('--refresh')
                with patch('sys.argv', argv), patch('sys.stdin.isatty', return_value=True), \
                     patch('baselane_mcp.session_setup.capture_browser_headers', return_value={'cookie': 'synthetic-cookie'}), \
                     patch('baselane_mcp.session_setup.Connector') as connector, \
                     contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                    connector.return_value._request.side_effect = ValueError('private')
                    with self.assertRaises(SystemExit) as result:
                        main()
                self.assertEqual(result.exception.code, 1)
                if refresh:
                    self.assertEqual(json.loads(path.read_text()), {'cookie': 'old'})
                else:
                    self.assertFalse((self.directory / 'headers.json').exists())
