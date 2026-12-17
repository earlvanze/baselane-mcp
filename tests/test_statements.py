import json
import hashlib
import shutil
import subprocess
import unittest
from unittest.mock import MagicMock, patch

from baselane_mcp.statements import _SCRIPT, download_browser_statement, list_browser_statements


def opener(targets):
    obj = MagicMock()
    obj.open.return_value.__enter__.return_value.read.return_value = json.dumps(targets).encode()
    return obj


def socket(value):
    obj = MagicMock()
    obj.__enter__.return_value.recv.return_value = json.dumps({'id': 1, 'result': {'result': {'value': value}}})
    return obj


TARGET = {'type': 'page', 'url': 'https://app.baselane.com/banking/statements', 'id': 'tab1'}
FP = 'a' * 64


class StatementTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_current_statement_buttons_are_bound_to_row_and_label(self):
        harness = r'''
const nodeCrypto = require('crypto');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
global.location = {protocol:'https:', hostname:'app.baselane.com', port:'', pathname:'/banking/statements'};
let clicked = false;
let added = false;
const button = {value:'', innerText:'', isConnected:true, disabled:false, label:'synthetic label',
 querySelector:() => ({}), getClientRects:() => [1],
 getAttribute:n => n === 'data-testid' ? 'statement-download' : n === 'aria-label' ? button.label : null,
 click:() => {clicked = true;}};
const row = {tagName:'TR', id:'synthetic-row', innerText:'Account January', isConnected:true,
 contains:b => b === button, querySelectorAll:() => [button]};
button.parentElement = row;
const unrecognized = {getClientRects:() => [1], querySelectorAll:() => []};
global.document = {body:{innerText:'Account Name Statement Period Download'}, querySelectorAll:s => s.startsWith('button') ? [button] : ((input.change === 'partial' || added) ? [unrecognized] : [])};
Object.defineProperty(global, 'crypto', {value:{subtle:{digest:async (_, bytes) => {
 const hash = nodeCrypto.createHash('sha256').update(bytes).digest();
 if (input.change === 'label') button.label = 'changed';
 if (input.change === 'id') row.id = 'changed';
 if (input.change === 'text') row.innerText = 'changed';
 if (input.change === 'newrow') added = true;
 return hash;
}}}});
(async () => {const crypto = globalThis.crypto; const result = await eval(input.script); process.stdout.write(JSON.stringify({result, clicked}));})()
 .catch(() => process.exit(1));
'''
        fingerprint = hashlib.sha256(json.dumps(['synthetic-row', 'synthetic label', 'Account January'], separators=(',', ':')).encode()).hexdigest()
        script = _SCRIPT.replace('MODE', json.dumps('download'), 1).replace('WANTED', json.dumps(fingerprint), 1)
        for change in ('none', 'label', 'id', 'text', 'newrow', 'partial'):
            with self.subTest(change=change):
                result = subprocess.run(['node', '-e', harness], input=json.dumps({'script': script, 'change': change}),
                                        text=True, capture_output=True, check=True, timeout=10)
                result = json.loads(result.stdout)
                if change == 'none':
                    self.assertEqual(result, {'result': {'status': 'requested', 'fingerprint': fingerprint}, 'clicked': True})
                elif change == 'partial':
                    self.assertEqual(result, {'result': {'error': 'unrecognized_statement_row'}, 'clicked': False})
                else:
                    self.assertEqual(result, {'result': {'error': 'statements_changed'}, 'clicked': False})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_browser_script_rechecks_rows_after_async_hashing(self):
        harness = r'''
const nodeCrypto = require('crypto');
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
global.location = {protocol:'https:', hostname:'app.baselane.com', port:'', pathname:'/banking/statements'};
let clicked = false;
const button = {value:'account,period', innerText:'', isConnected:true, disabled:false,
 querySelector:() => ({}), getClientRects:() => [1], getAttribute:() => null, click:() => {clicked = true;}};
const row = {innerText:'Account January', isConnected:true, contains:b => b === button,
 querySelectorAll:() => [button]};
button.parentElement = row;
global.document = {body:{innerText:'Account Name Statement Period Download'}, querySelectorAll:s => s.startsWith('button') ? [button] : []};
Object.defineProperty(global, 'crypto', {value:{subtle:{digest:async (_, bytes) => {
 const hash = nodeCrypto.createHash('sha256').update(bytes).digest();
 if (input.change === 'value') button.value = 'other,period';
 if (input.change === 'text') row.innerText = 'Account February';
 if (input.change === 'page') location.pathname = '/other';
 return hash;
}}}});
(async () => {const crypto = globalThis.crypto; const result = await eval(input.script); process.stdout.write(JSON.stringify({result, clicked}));})()
 .catch(() => process.exit(1));
'''
        fingerprint = hashlib.sha256(json.dumps(['account,period', 'Account January'], separators=(',', ':')).encode()).hexdigest()
        script = _SCRIPT.replace('MODE', json.dumps('download'), 1).replace('WANTED', json.dumps(fingerprint), 1)
        for change in ('none', 'value', 'text', 'page'):
            with self.subTest(change=change):
                result = subprocess.run(['node', '-e', harness], input=json.dumps({'script': script, 'change': change}),
                                        text=True, capture_output=True, check=True, timeout=10)
                result = json.loads(result.stdout)
                if change == 'none':
                    self.assertEqual(result, {'result': {'status': 'requested', 'fingerprint': fingerprint}, 'clicked': True})
                else:
                    self.assertEqual(result, {'result': {'error': 'statements_changed'}, 'clicked': False})

    def test_selects_exact_page_and_returns_only_valid_rows(self):
        value = {'status': 'ok', 'statements': [{'fingerprint': FP, 'text': 'Account statement January'}]}
        ws = socket(value)
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', return_value=ws) as connect:
            self.assertEqual(list_browser_statements()['statements'], value['statements'])
            self.assertEqual(connect.call_args.args[0], 'ws://127.0.0.1:9222/devtools/page/tab1')
            self.assertIn('Runtime.evaluate', ws.__enter__.return_value.send.call_args.args[0])

    def test_rejects_multiple_tabs_and_foreign_host(self):
        for targets, expected in [([TARGET, TARGET], 'multiple_statements_tabs'), ([dict(TARGET, url='https://app.baselane.com.evil.test/banking/statements')], 'no_statements_tab')]:
            with self.subTest(expected=expected), patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener(targets)), patch('baselane_mcp.statements.connect') as connect:
                self.assertEqual(list_browser_statements()['error'], expected)
                connect.assert_not_called()

    def test_explicit_tab_selection_requires_statements_page(self):
        targets = [TARGET, dict(TARGET, id='tab2'), dict(TARGET, id='rent', url='https://app.baselane.com/rent')]
        value = {'status':'ok', 'statements':[]}
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener(targets)), \
             patch('baselane_mcp.statements.connect', return_value=socket(value)) as connect:
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'tab2'}):
                self.assertEqual(list_browser_statements()['status'], 'ok')
                self.assertTrue(connect.call_args.args[0].endswith('/tab2'))
            connect.reset_mock()
            for selected, error in [('rent','selected_browser_tab_not_found'), ('missing','selected_browser_tab_not_found'), ('../bad','invalid_cdp_target_id')]:
                with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':selected}):
                    self.assertEqual(list_browser_statements()['error'], error)
                    connect.assert_not_called()

    def test_download_requires_valid_fingerprint_and_confirmation(self):
        for fp, confirm in [(FP, False), ('bad', True)]:
            with self.assertRaises(ValueError):
                download_browser_statement(fp, confirm)
        ws = socket({'status': 'requested', 'fingerprint': FP})
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', return_value=ws):
            self.assertEqual(download_browser_statement(FP, True)['status'], 'requested')

    def test_rejects_unexpected_or_duplicate_rows(self):
        row = {'fingerprint': FP, 'text': 'statement'}
        for rows in [[row, row], [dict(row, secret='token')]]:
            with self.subTest(rows=rows), patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', return_value=socket({'status': 'ok', 'statements': rows})):
                self.assertEqual(list_browser_statements()['error'], 'browser_request_failed')

    def test_download_failure_is_uncertain(self):
        with patch('baselane_mcp.statements.urllib.request.build_opener', return_value=opener([TARGET])), patch('baselane_mcp.statements.connect', side_effect=TimeoutError):
            self.assertIn('unknown', download_browser_statement(FP, True)['note'])
