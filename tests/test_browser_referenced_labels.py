import json
import shutil
import subprocess
import unittest

from baselane_mcp import browser_click, browser_controls, browser_field_value, browser_form_entry, browser_form_state, browser_options


@unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute browser scripts')
class ReferencedLabelTests(unittest.TestCase):
    def test_title_only_button_is_inventoried_and_clickable(self):
        harness = r'''
const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0, 'utf8'));
Object.defineProperty(global, 'crypto', {value:require('crypto').webcrypto});
global.location = {origin:'https://app.baselane.com', pathname:'/rent', href:'https://app.baselane.com/rent'};
global.getComputedStyle = () => ({visibility:'visible', display:'block', opacity:'1'});
const el = {tagName:'BUTTON', innerText:'  ', labels:[], disabled:false, isConnected:true,
 getAttribute:k => k === 'title' ? 'Open menu' : null, getClientRects:() => [1],
 closest:() => null, matches:() => false, click(){this.clicked=true}};
global.document = {documentElement:{outerHTML:'<html>same</html>'},
 querySelectorAll:s => s.startsWith('button,') ? [el] : []};
(async () => {const inventory=eval(input.inventory); const preview=await eval(input.preview);
 const args={mode:'apply',index:0,control:preview.control,snapshot:preview.snapshot};
 const applied=await eval(input.click.replace('ARGS',JSON.stringify(args)));
 process.stdout.write(JSON.stringify({inventory,preview,applied,clicked:el.clicked}));})();
'''
        value = {'inventory':browser_controls._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100'),
                 'preview':browser_click._SCRIPT.replace('ARGS', json.dumps({'mode':'preview','index':0}), 1),
                 'click':browser_click._SCRIPT}
        result = subprocess.run(['node', '-e', harness], input=json.dumps(value), text=True,
                                capture_output=True, check=True, timeout=10)
        result = json.loads(result.stdout)
        self.assertEqual(result['inventory']['controls'][0]['label'], 'Open menu')
        self.assertEqual(result['preview']['control']['label'], 'Open menu')
        self.assertEqual(result['applied'], {'status':'requested'})
        self.assertTrue(result['clicked'])

    def run_script(self, script, kind='text', sensitive=False):
        harness = r'''
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
Object.defineProperty(global, 'crypto', {value:require('crypto').webcrypto});
global.location = {origin:'https://app.baselane.com', pathname:'/rent', href:'https://app.baselane.com/rent'};
global.getComputedStyle = () => ({visibility:'visible', display:'block', opacity:'1'});
const el = {tagName:input.kind === 'select' ? 'SELECT' : input.kind === 'button' ? 'BUTTON' : 'INPUT',
 type:input.kind === 'button' ? '' : input.kind, name:'', id:'', autocomplete:'', value:'example',
 innerText:'', labels:[], disabled:false, readOnly:false, isConnected:true, selectedOptions:[], options:[],
 getAttribute:k => k === 'aria-labelledby' ? 'first second missing' : k === 'aria-label' ? 'Fallback' : null,
 getClientRects:() => [1], closest:() => null, matches:() => false, cloneNode:() => ({value:''})};
global.document = {documentElement:{outerHTML:'<html>same</html>'},
 getElementById:id => id === 'first' ? {textContent:input.sensitive ? 'Account' : 'Rental'} : id === 'second' ? {textContent:input.sensitive ? 'number' : 'status'} : null,
 querySelectorAll:s => s.startsWith('button,') ? [el] : []};
(async () => process.stdout.write(JSON.stringify(await eval(input.script))))();
'''
        result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':script, 'kind':kind, 'sensitive':sensitive}),
                                text=True, capture_output=True, check=True, timeout=10)
        return json.loads(result.stdout)

    def test_inventory_and_action_previews_use_the_same_referenced_label(self):
        controls = browser_controls._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        self.assertEqual(self.run_script(controls, 'button')['controls'][0]['label'], 'Rental status')
        click = browser_click._SCRIPT.replace('ARGS', json.dumps({'mode':'preview', 'index':0}), 1)
        self.assertEqual(self.run_script(click, 'button')['control']['label'], 'Rental status')
        field = browser_form_entry._SCRIPT.replace('ARGS', json.dumps({'mode':'preview', 'index':0, 'value':'new'}), 1)
        self.assertEqual(self.run_script(field)['control']['label'], 'Rental status')
        options = browser_options._SCRIPT.replace('ARGS', json.dumps({'index':0, 'offset':0, 'limit':10}), 1)
        self.assertEqual(self.run_script(options, 'select')['label'], 'Rental status')
        state = browser_form_state._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        self.assertEqual(self.run_script(state, 'select')['fields'][0]['label'], 'Rental status')
        value = browser_field_value._SCRIPT.replace('CONTROL_INDEX', '0')
        self.assertEqual(self.run_script(value)['label'], 'Rental status')

    def test_sensitive_referenced_label_blocks_field_and_form_state_reads(self):
        value = browser_field_value._SCRIPT.replace('CONTROL_INDEX', '0')
        self.assertEqual(self.run_script(value, sensitive=True), {'error':'sensitive_field'})
        state = browser_form_state._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        self.assertEqual(self.run_script(state, 'select', sensitive=True)['fields'], [])
