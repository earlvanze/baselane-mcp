import json
import shutil
import subprocess
import unittest

from baselane_mcp import browser_click, browser_controls, browser_field_value, browser_form_entry


@unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute browser scripts')
class ShadowControlTests(unittest.TestCase):
    def test_inventory_field_entry_and_stale_shadow_snapshot(self):
        harness = r'''
const fs = require('fs'); const scripts = JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle=x=>({visibility:'visible',display:'block',opacity:x.opacity || '1'});
global.Event=class {constructor(type,options){this.type=type;Object.assign(this,options)}};
class Input {constructor(){this.tagName='INPUT';this.type='text';this._value='before';this.labels=[];this.isConnected=true;this.disabled=false;this.name='';this.id='';this.autocomplete=''}
 get value(){return this._value} set value(v){this._value=v} getAttribute(k){return k==='aria-label'?'Memo':null}
 getClientRects(){return [1]} closest(){return null} matches(){return false} cloneNode(){return new Input()} dispatchEvent(e){this.events.push(e)} }
global.HTMLInputElement=Input; const field=new Input();field.events=[];
const button={tagName:'BUTTON',innerText:'Save',labels:[],isConnected:true,disabled:false, getAttribute:()=>null,
 getClientRects:()=>[1],closest:()=>null,matches:()=>false,click(){this.clicked=true}};
const host={tagName:'DIV',closest:()=>null};
const root={host,innerHTML:'<input><button>Save</button>',querySelectorAll:s=>s==='*'?[field,button]:s.startsWith('button,')?[field,button]:s==='input, textarea, select'?[field]:[]};
host.shadowRoot=root;field.getRootNode=button.getRootNode=()=>root;
global.document={documentElement:{outerHTML:'<html>stable</html>'},querySelectorAll:s=>s==='*'?[host]:[],getElementById:()=>null};
(async()=>{const inv=eval(scripts.inventory); const read=eval(scripts.field); const preview=await eval(scripts.preview);
field.value='changed';const stale=await eval(scripts.click.replace('ARGS',JSON.stringify({mode:'apply',index:1,control:preview.control,snapshot:preview.snapshot})));
const edit=await eval(scripts.entry.replace('ARGS',JSON.stringify({mode:'preview',index:0,value:'new'})));
const applied=await eval(scripts.entry.replace('ARGS',JSON.stringify({mode:'apply',index:0,value:'new',control:edit.control,snapshot:edit.snapshot})));
process.stdout.write(JSON.stringify({inv,read,stale,applied,value:field.value,events:field.events.map(e=>[e.type,e.bubbles,e.composed])}));})().catch(e=>{console.error(e);process.exit(1)});
'''
        scripts = {
            'inventory': browser_controls._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100'),
            'field': browser_field_value._SCRIPT.replace('CONTROL_INDEX', '0'),
            'preview': browser_click._SCRIPT.replace('ARGS', json.dumps({'mode': 'preview', 'index': 1}), 1),
            'click': browser_click._SCRIPT,
            'entry': browser_form_entry._SCRIPT,
        }
        result = subprocess.run(['node', '-e', harness], input=json.dumps(scripts), text=True, capture_output=True, check=True, timeout=10)
        value = json.loads(result.stdout)
        self.assertEqual([x['label'] for x in value['inv']['controls']], ['Memo', 'Save'])
        self.assertEqual(value['read']['value'], 'before')
        self.assertEqual(value['stale'], {'error': 'page_changed'})
        self.assertEqual(value['applied'], {'status': 'requested'})
        self.assertEqual(value['value'], 'new')
        self.assertEqual(value['events'], [['input', True, True], ['change', True, True]])

    def test_inert_shadow_hosts_and_hidden_slots_are_excluded(self):
        harness = r'''
const fs=require('fs');const script=fs.readFileSync(0,'utf8');
global.location={origin:'https://app.baselane.com',pathname:'/rent'};
global.getComputedStyle=x=>({visibility:x.visibility || 'visible',display:'block',opacity:x.opacity || '1'});
const makeButton=()=>({tagName:'BUTTON',innerText:'Private',disabled:false,labels:[],getAttribute:()=>null,
 getClientRects:()=>[1],closest:()=>null,matches:()=>false});
const host={tagName:'DIV',closest:()=>({})};
const hidden=makeButton(); const root={host,querySelectorAll:s=>s==='*'?[hidden]:[hidden]};
host.shadowRoot=root;hidden.getRootNode=()=>root;
const slot={tagName:'SLOT',visibility:'hidden',closest:()=>null,assignedNodes:()=>[slotted],getRootNode:()=>({})};
const slotted=makeButton();slotted.assignedSlot=slot;
global.document={querySelectorAll:s=>s==='*'?[host,slotted]:[slotted]};
process.stdout.write(JSON.stringify(eval(script)));
'''
        expression = browser_controls._SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout)['controls'], [])
