import json
import shutil
import subprocess
import unittest

from baselane_mcp.browser_form_entry import _SCRIPT


@unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
class SelectionTests(unittest.TestCase):
    def run_script(self, mode, kind, value, control=None, snapshot=None, disabled=False, duplicate=False):
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block'});
global.Event=class {constructor(type){this.type=type;}};
class Element {
 constructor(){this.tagName=input.kind==='select'?'SELECT':'INPUT';this.type=input.kind;this._value='old';this.checked=false;this.isConnected=true;this.disabled=false;this.readOnly=false;this.multiple=false;this.autocomplete='';this.events=[];
 this.options=[{value:'new',disabled:input.disabled,closest:()=>null},...(input.duplicate?[{value:'new',disabled:false,closest:()=>null}]:[])];}
 get value(){return this._value;} set value(v){this._value=v;}
 getAttribute(k){return k==='aria-label'?'Choice':null;} getClientRects(){return [1];} closest(){return null;}
 click(){this.checked=!this.checked;this.events.push('click');} dispatchEvent(e){this.events.push(e.type);}}
global.HTMLInputElement=Element;global.HTMLSelectElement=Element;global.HTMLTextAreaElement=Element;
const el=new Element(); global.document={documentElement:{outerHTML:'<html>same</html>'},querySelectorAll:s=>s.startsWith('button,')||s.startsWith('input,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),checked:el.checked,value:el.value,events:el.events})))();
'''
        args = {'mode':mode, 'index':0, 'value':value}
        if control is not None:
            args.update(control=control, snapshot=snapshot)
        payload = {'script':_SCRIPT.replace('ARGS', json.dumps(args), 1), 'kind':kind, 'disabled':disabled, 'duplicate':duplicate}
        result = subprocess.run(['node','-e',harness], input=json.dumps(payload), text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        return json.loads(result.stdout)

    def test_select_and_checkbox(self):
        for kind, value in [('select','new'), ('checkbox','true'), ('radio','true')]:
            with self.subTest(kind=kind):
                preview = self.run_script('preview', kind, value)
                self.assertEqual(preview['result']['status'], 'ok')
                applied = self.run_script('apply', kind, value, preview['result']['control'], preview['result']['snapshot'])
                self.assertEqual(applied['result']['status'], 'requested')
                if kind == 'select':
                    self.assertEqual((applied['value'], applied['events']), ('new', ['input','change']))
                else:
                    self.assertTrue(applied['checked'])
                    self.assertEqual(applied['events'], ['click'])

    def test_invalid_selections_do_not_mutate(self):
        for kwargs in ({'disabled':True}, {'duplicate':True}):
            self.assertEqual(self.run_script('preview','select','new', **kwargs)['result'], {'error':'invalid_value'})
        self.assertEqual(self.run_script('preview','radio','false')['result'], {'error':'invalid_value'})

    def test_option_inventory_paginates_and_exposes_labels(self):
        from baselane_mcp.browser_options import _SCRIPT as options_script
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
global.location={origin:'https://app.baselane.com',pathname:'/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block'});
const options=[{textContent:'First choice',value:'one',disabled:false,selected:true,closest:()=>null},
 {textContent:'Second choice',value:'two',disabled:true,selected:false,closest:()=>null}];
const el={tagName:'SELECT',options,multiple:false,getAttribute:k=> k === 'aria-label' ? 'Category' : null,getClientRects:()=>[1],closest:()=>null};
global.document={querySelectorAll:()=>[el]};
process.stdout.write(JSON.stringify(eval(input.script)));
'''
        expression = options_script.replace('ARGS', json.dumps({'index':0,'offset':1,'limit':1}), 1)
        result = subprocess.run(['node','-e',harness], input=json.dumps({'script':expression}), text=True,
                                encoding='utf-8', capture_output=True, check=True, timeout=10)
        value = json.loads(result.stdout)
        self.assertEqual(value['total'], 2)
        self.assertEqual(value['options'], [{'label':'Second choice','value':'two','disabled':True,'selected':False}])
