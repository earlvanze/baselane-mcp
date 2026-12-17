import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_form_entry import _SCRIPT, apply, prepare, receipt, receipts


class FormEntryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_preview_apply_and_stale_page(self):
        harness = r'''
const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global, 'crypto', {value:require('crypto').webcrypto});
global.location = {origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle = () => ({visibility:'visible',display:'block'});
global.Event = class { constructor(type) { this.type = type; } };
class Field { constructor() {this.tagName='INPUT';this.type='text';this._value='old';this.isConnected=true;this.disabled=false;this.readOnly=false;this.autocomplete='';this.events=[];}
 get value() {return this._value;} set value(v) {this._value=v;}
 getAttribute(k) {return k === 'placeholder' ? 'Memo' : null;}
 getClientRects() {return [1];} closest() {return null;} cloneNode() {return new Field();}
 dispatchEvent(event) {this.events.push(event.type);} }
global.HTMLInputElement = Field; global.HTMLTextAreaElement = class {};
const field = new Field();
global.document = {documentElement:{outerHTML:input.changed ? '<html>changed</html>' : '<html>original</html>'},
 querySelectorAll:s => s.startsWith('button,') || s.startsWith('input,') ? [field] : []};
(async () => process.stdout.write(JSON.stringify({result:await eval(input.script),value:field.value,events:field.events})))();
'''
        def execute(args, changed=False):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':expression, 'changed':changed}),
                                    text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview', 'index':0, 'value':'new'})
        self.assertEqual(preview['value'], 'old')
        self.assertEqual(preview['result']['control']['kind'], 'input:text')
        self.assertEqual(preview['result']['control']['label'], 'Memo')
        args = {'mode':'apply', 'index':0, 'value':'new', 'control':preview['result']['control'], 'snapshot':preview['result']['snapshot']}
        applied = execute(args)
        self.assertEqual((applied['value'], applied['events'], applied['result']['status']), ('new', ['input','change'], 'requested'))
        self.assertEqual(execute(args, changed=True)['result'], {'error':'page_changed'})

    def test_approval_receipt_and_duplicate_prevention(self):
        value = {'status':'ok','control':{'kind':'input:text','label':'Memo','disabled':False}, 'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_form_entry._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_form_entry._run', return_value=value):
            proposal = prepare(0, 'new value', 'Change memo')
            other = prepare(0, 'other value', 'Change memo again')
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal['proposal'], proposal['sha256'])
            with patch('baselane_mcp.browser_form_entry._run', return_value={'error':'browser_request_failed'}) as run:
                self.assertEqual(apply(Path(directory), proposal['proposal'], proposal['sha256'], True)['error'], 'field_change_outcome_uncertain')
                self.assertEqual(receipt(Path(directory), proposal['sha256'])['receipt']['status'], 'applying')
                self.assertEqual(receipts(Path(directory))['total'], 1)
                with self.assertRaises(ValueError):
                    apply(Path(directory), other['proposal'], other['sha256'], True)
                self.assertEqual(run.call_count, 1)
