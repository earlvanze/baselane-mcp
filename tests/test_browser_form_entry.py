import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_form_entry import _SCRIPT, apply, prepare, receipt, receipts, resolve_receipt


class FormEntryTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_range_and_color_preview_and_apply(self):
        harness = r'''
const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
global.Event=class {constructor(type){this.type=type}};
class Field {
 constructor(){this.tagName='INPUT';this.type=data.type;this._value=data.initial;this.isConnected=true;this.disabled=false;this.readOnly=false;this.autocomplete='';this.events=[];}
 get value(){return this._value;} set value(v){this._value=(this.type==='range' && (!/^\d+$/.test(v) || +v>100)) || (this.type==='color' && !/^#[0-9a-f]{6}$/.test(v)) ? 'normalized' : v;}
 getAttribute(k){return k==='aria-label'?'Setting':null;} getClientRects(){return [1];} closest(){return null;}
 cloneNode(){return new Field();} dispatchEvent(e){this.events.push(e.type);}
}
global.HTMLInputElement=Field;global.HTMLTextAreaElement=class {};const field=new Field();
global.document={documentElement:{outerHTML:'<html></html>'},querySelectorAll:s=>s.startsWith('button,')||s.startsWith('input,')?[field]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(data.script),value:field.value,events:field.events})))();
'''
        def execute(kind, initial, args):
            result = subprocess.run(['node', '-e', harness], input=json.dumps({
                'script': _SCRIPT.replace('ARGS', json.dumps(args), 1), 'type': kind, 'initial': initial}),
                text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        for kind, initial, value, invalid in [('range', '20', '60', '150'), ('color', '#000000', '#abcdef', 'red')]:
            with self.subTest(kind=kind):
                preview = execute(kind, initial, {'mode':'preview','index':0,'value':value})
                self.assertEqual(preview['value'], initial)
                args = {'mode':'apply','index':0,'value':value,'control':preview['result']['control'],
                        'snapshot':preview['result']['snapshot']}
                applied = execute(kind, initial, args)
                self.assertEqual((applied['value'], applied['events'], applied['result']['status']),
                                 (value, ['input','change'], 'requested'))
                self.assertEqual(execute(kind, initial, {'mode':'preview','index':0,'value':invalid})['result'],
                                 {'error':'invalid_value'})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_contenteditable_preview_apply_and_protected_children(self):
        harness = r'''
const data=JSON.parse(require('fs').readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
global.Event=class {constructor(type){this.type=type}};
const el={tagName:'DIV',isContentEditable:true,isConnected:true,disabled:false,textContent:'old',events:[],
 getAttribute:k=>k==='aria-label'?'Notes':k==='aria-readonly'&&data.readonly?'true':k==='contenteditable'?(data.inherited?null:data.invalid?'inherit':'true'):null,
 getClientRects:()=>[1],closest:()=>null,matches:()=>false,querySelector:()=>data.protected?{}:null,
 dispatchEvent(e){this.events.push(e.type)}};
global.document={documentElement:{outerHTML:data.changed?'<html>changed</html>':'<html>same</html>'},
 querySelectorAll:s=>s.startsWith('button,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(data.script),text:el.textContent,events:el.events})))();
'''
        def execute(args, **flags):
            script = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            output = subprocess.run(['node', '-e', harness], input=json.dumps({'script':script, **flags}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(output.stdout)
        preview = execute({'mode':'preview','index':0,'value':'new'})
        self.assertEqual(preview['text'], 'old')
        self.assertEqual(preview['result']['control']['label'], 'Notes')
        args = {'mode':'apply','index':0,'value':'new','control':preview['result']['control'],
                'snapshot':preview['result']['snapshot']}
        applied = execute(args)
        self.assertEqual((applied['text'],applied['events'],applied['result']['status']),
                         ('new',['input','change'],'requested'))
        self.assertEqual(execute(args, changed=True)['result'], {'error':'page_changed'})
        for flag in ('readonly','protected','inherited','invalid'):
            self.assertEqual(execute(args, **{flag:True})['result'], {'error':'not_editable'})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_preview_apply_and_stale_page(self):
        harness = r'''
const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global, 'crypto', {value:require('crypto').webcrypto});
global.location = {origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle = () => ({visibility:'visible',display:'block'});
global.Event = class { constructor(type) { this.type = type; } };
class Field { constructor() {this.tagName='INPUT';this.type='text';this.isContentEditable=!!input.inherited;this._value='old';this.isConnected=true;this.disabled=false;this.readOnly=false;this.autocomplete='';this.events=[];}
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
        def execute(args, changed=False, inherited=False):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':expression, 'changed':changed, 'inherited':inherited}),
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
        self.assertEqual(execute(args, inherited=True)['value'], 'new')

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_multi_select_preview_apply_and_disabled_options(self):
        harness = r'''
const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global, 'crypto', {value:require('crypto').webcrypto});
global.location = {origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle = () => ({visibility:'visible',display:'block'});
global.Event = class { constructor(type) { this.type = type; } };
const option = (value, selected, disabled=false) => ({value,selected,disabled,closest:()=>null});
const field = {tagName:'SELECT',type:'select-multiple',multiple:true,isConnected:true,disabled:false,readOnly:false,autocomplete:'',
 options:[option('a',true),option('b',false),option('locked',true,true),option('blocked',false,true)],events:[],
 get value() {return this.options.find(x => x.selected)?.value || '';},
 get selectedIndex() {return this.options.findIndex(x => x.selected);},
 getAttribute:k => k === 'aria-label' ? 'Choices' : null, getClientRects:()=>[1],closest:()=>null,
 dispatchEvent(event) {this.events.push(event.type);}};
global.document = {documentElement:{outerHTML:'<html>original</html>'},querySelectorAll:()=>[field]};
(async () => process.stdout.write(JSON.stringify({result:await eval(input.script),selected:field.options.filter(x=>x.selected).map(x=>x.value),events:field.events})))();
'''
        def execute(args):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':expression}),
                                    text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview', 'index':0, 'value':['b','locked']})
        self.assertEqual(preview['selected'], ['a','locked'])
        args = {'mode':'apply','index':0,'value':['b','locked'], 'control':preview['result']['control'], 'snapshot':preview['result']['snapshot']}
        applied = execute(args)
        self.assertEqual((applied['selected'],applied['events'],applied['result']['status']), (['b','locked'],['input','change'],'requested'))
        for invalid in (['b'], ['blocked','locked'], ['b','b','locked'], ['missing','locked'], 'b'):
            self.assertEqual(execute({'mode':'preview','index':0,'value':invalid})['result'], {'error':'invalid_value'})

    def test_multi_select_argument_validation(self):
        with patch('baselane_mcp.browser_form_entry._browser_target', return_value={'error':'no_baselane_tab'}):
            self.assertEqual(prepare(0, [], 'Clear choices'), {'error':'no_baselane_tab'})
            for value in (['same','same'], [42], ['x'] * 101, ['x' * 10001]):
                with self.subTest(value=value), self.assertRaises(ValueError):
                    prepare(0, value, 'Change choices')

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

    def test_uncertain_field_recovery_and_distinct_intent(self):
        preview = {'status':'ok','control':{'kind':'input:text','label':'Memo','disabled':False}, 'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_form_entry._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_form_entry._run', return_value=preview) as run:
            state = Path(directory)
            first = prepare(0, 'first', 'First change', 'first')
            second = prepare(0, 'second', 'Second change', 'second')
            same_intent = prepare(0, 'other', 'Another change', 'first')
            run.return_value = {'error':'browser_request_failed'}
            self.assertEqual(apply(state, first['proposal'], first['sha256'], True)['error'], 'field_change_outcome_uncertain')
            with self.assertRaises(ValueError):
                apply(state, second['proposal'], second['sha256'], True)
            with self.assertRaises(ValueError):
                resolve_receipt(state, first['sha256'], 'verified_not_applied', 'Checked live state')
            with self.assertRaises(ValueError):
                resolve_receipt(state, first['sha256'], 'verified_partially_applied', 'Checked live state', True)
            resolved = resolve_receipt(state, first['sha256'], 'verified_not_applied', 'Checked live state', True)
            self.assertEqual(resolved['receipt']['resolution']['outcome'], 'verified_not_applied')
            self.assertEqual(receipts(state)['receipts'][0]['resolution']['evidence'], 'Checked live state')
            with self.assertRaises(ValueError):
                resolve_receipt(state, first['sha256'], 'verified_applied', 'Checked again', True)
            for item in (first, same_intent):
                with self.assertRaises(ValueError):
                    apply(state, item['proposal'], item['sha256'], True)
            run.return_value = {'status':'requested'}
            self.assertEqual(apply(state, second['proposal'], second['sha256'], True)['status'], 'requested')
            with self.assertRaises(ValueError):
                resolve_receipt(state, second['sha256'], 'verified_applied', 'Checked live state', True)
