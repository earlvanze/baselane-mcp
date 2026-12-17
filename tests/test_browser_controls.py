import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_controls import _SCRIPT, inspect_browser_controls
from test_statements import opener, socket


class BrowserControlTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_browser_script_lists_visible_controls_without_values(self):
        harness = r'''
const fs = require('fs');
const script = fs.readFileSync(0, 'utf8');
global.location = {origin:'https://app.baselane.com', pathname:'/rent'};
global.getComputedStyle = x => ({visibility: x.visible ? 'visible' : 'hidden', display:'block'});
function element(tag, type, text, visible=true) {
 return {tagName:tag, type, innerText:text, value:'PRIVATE_VALUE', visible, disabled:false,
   labels:[], getClientRects:() => [1], closest:() => null, getAttribute:() => null};
}
const nodes = [element('BUTTON', '', 'Edit invoice'), element('INPUT', 'text', ''),
 element('INPUT', 'password', ''), element('INPUT', 'file', ''), element('BUTTON', '', 'Hidden', false)];
global.document = {querySelectorAll:() => nodes};
process.stdout.write(JSON.stringify(eval(script)));
'''
        result = subprocess.run(['node', '-e', harness], input=_SCRIPT, text=True, capture_output=True,
                                check=True, timeout=10)
        self.assertNotIn('PRIVATE_VALUE', result.stdout)
        self.assertEqual(json.loads(result.stdout), {'status': 'ok', 'controls': [
            {'kind': 'button', 'label': 'Edit invoice', 'disabled': False},
            {'kind': 'input:text', 'label': '', 'disabled': False}]})

    def test_browser_target_and_result_validation(self):
        target = {'type': 'page', 'url': 'https://app.baselane.com/rent', 'id': 'tab1'}
        value = {'status': 'ok', 'controls': [{'kind': 'button', 'label': 'Edit', 'disabled': False}]}
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_controls.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_controls()['controls'], value['controls'])
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target, target])):
            self.assertEqual(inspect_browser_controls()['error'], 'multiple_baselane_tabs')
        value['controls'][0]['value'] = 'secret'
        with patch('baselane_mcp.browser_controls.urllib.request.build_opener', return_value=opener([target])), \
             patch('baselane_mcp.browser_controls.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_controls()['error'], 'browser_request_failed')
