import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_controls import _SCRIPT, _browser_target, inspect_browser_controls, list_browser_tabs
from test_statements import opener, socket


class BrowserControlTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_browser_script_lists_visible_controls_without_values(self):
        harness = r'''
const fs = require('fs');
const script = fs.readFileSync(0, 'utf8');
global.location = {origin:'https://app.baselane.com', pathname:'/rent'};
global.getComputedStyle = x => ({visibility: x.visible ? 'visible' : 'hidden', display:'block', opacity:x.opacity || '1'});
function element(tag, type, text, visible=true) {
 return {tagName:tag, type, innerText:text, value:'PRIVATE_VALUE', visible, disabled:false,
   labels:[], getClientRects:() => [1], closest:() => null, getAttribute:() => null, matches:() => false};
}
const textInput = element('INPUT', 'text', '');
textInput.getAttribute = key => key === 'placeholder' ? 'Search transactions' : null;
const hiddenPanel = {visible:true, opacity:'0'};
const obscured = element('INPUT', 'text', ''); obscured.parentElement = hiddenPanel;
const checkbox = element('INPUT', 'checkbox', ''); checkbox.opacity = '0';
const nodes = [element('BUTTON', '', 'Edit invoice'), textInput,
 obscured, checkbox, element('INPUT', 'password', ''), element('INPUT', 'file', ''), element('BUTTON', '', 'Hidden', false)];
global.document = {querySelectorAll:() => nodes};
process.stdout.write(JSON.stringify(eval(script)));
'''
        result = subprocess.run(['node', '-e', harness], input=_SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '200'), text=True, capture_output=True,
                                check=True, timeout=10)
        self.assertNotIn('PRIVATE_VALUE', result.stdout)
        self.assertEqual(json.loads(result.stdout), {'status': 'ok', 'total': 3, 'offset': 0, 'controls': [
            {'kind': 'button', 'label': 'Edit invoice', 'disabled': False},
            {'kind': 'input:text', 'label': 'Search transactions', 'disabled': False},
            {'kind': 'input:checkbox', 'label': '', 'disabled': False}]})

    def test_browser_target_and_result_validation(self):
        target = {'type': 'page', 'url': 'https://app.baselane.com/rent', 'id': 'tab1'}
        value = {'status': 'ok', 'total': 1, 'offset': 0, 'controls': [{'kind': 'button', 'label': 'Edit', 'disabled': False}]}
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_controls.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_controls()['controls'], value['controls'])
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target, target])):
            self.assertEqual(inspect_browser_controls()['error'], 'multiple_baselane_tabs')
        value['controls'][0]['value'] = 'secret'
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_controls.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_controls()['error'], 'browser_request_failed')

    def test_explicit_tab_selection_and_privacy(self):
        pages = [
            {'type':'page', 'url':'https://app.baselane.com/rent?secret=private#fragment', 'id':'rent-tab'},
            {'type':'page', 'url':'https://app.baselane.com/transactions', 'id':'transactions-tab'},
            {'type':'page', 'url':'https://example.com/', 'id':'external'},
            {'type':'page', 'url':'https://app.baselane.com/login', 'id':'login'},
        ]
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener(pages)), \
             patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'rent-tab'}):
            self.assertEqual(_browser_target(), (9222, 'rent-tab'))
            self.assertEqual(list_browser_tabs(), {'tabs':[
                {'target_id':'rent-tab', 'path':'/rent'},
                {'target_id':'transactions-tab', 'path':'/transactions'}]})
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener(pages)):
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'external'}):
                self.assertEqual(_browser_target(), {'error':'selected_browser_tab_not_found'})
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'missing'}):
                self.assertEqual(_browser_target(), {'error':'selected_browser_tab_not_found'})
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'../bad'}):
                self.assertEqual(_browser_target(), {'error':'invalid_cdp_target_id'})
            with patch.dict('os.environ', {'BASELANE_CDP_TARGET_ID':'rent-tab'}):
                with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([pages[0],pages[0]])):
                    self.assertEqual(_browser_target(), {'error':'multiple_baselane_tabs'})
                    self.assertEqual(list_browser_tabs(), {'error':'invalid_browser_target'})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_large_page_can_be_paged_without_exposing_values(self):
        harness = r"""
const fs = require('fs');
global.location = {origin:'https://app.baselane.com', pathname:'/rent'};
global.getComputedStyle = () => ({visibility:'visible', display:'block'});
global.document = {querySelectorAll:() => Array.from({length: 450}, (_, i) => ({
 tagName:'BUTTON', innerText:'Control ' + i, value:'PRIVATE_VALUE', disabled:false,
 getClientRects:() => [1], closest:() => null, getAttribute:() => null}))};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0, 'utf8'))));
"""
        expression = _SCRIPT.replace('PAGE_OFFSET', '200').replace('PAGE_LIMIT', '200')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, capture_output=True, check=True, timeout=10)
        self.assertNotIn('PRIVATE_VALUE', result.stdout)
        page = json.loads(result.stdout)
        self.assertEqual((page['total'], page['offset'], len(page['controls'])), (450, 200, 200))
        self.assertEqual(page['controls'][0]['label'], 'Control 200')
        self.assertEqual(page['controls'][-1]['label'], 'Control 399')

    def test_invalid_page_arguments_fail_before_browser_access(self):
        for offset, limit in [(-1, 1), (True, 1), (0, 0), (0, 201), (0, True)]:
            with self.subTest(offset=offset, limit=limit), self.assertRaises(ValueError):
                inspect_browser_controls(offset=offset, limit=limit)

    def test_rejects_inconsistent_page_response(self):
        target = {'type': 'page', 'url': 'https://app.baselane.com/rent', 'id': 'tab1'}
        value = {'status': 'ok', 'total': 0, 'offset': 0, 'controls': [{'kind': 'button', 'label': 'Edit', 'disabled': False}]}
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_controls.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_controls()['error'], 'browser_request_failed')
