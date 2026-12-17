import json
import shutil
import subprocess
import unittest

from baselane_mcp import browser_frame_click, browser_frame_controls, browser_frame_entry, browser_frame_field, browser_frame_state


@unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute browser scripts')
class FrameShadowTests(unittest.TestCase):
    def test_inventory_field_entry_and_shadow_snapshot(self):
        harness = r'''
const fs=require('fs');const scripts=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/form'};global.innerWidth=500;global.innerHeight=500;
global.getComputedStyle=x=>({visibility:'visible',display:'block',opacity:x.opacity||'1'});
global.Event=class {constructor(type,opts){this.type=type;Object.assign(this,opts)}};
class Input {constructor(){this.tagName='INPUT';this.type='text';this._value='before';this.labels=[];this.isConnected=true;this.disabled=false;this.name='';this.id='';this.autocomplete=''}
 get value(){return this._value} set value(v){this._value=v} getAttribute(k){return k==='aria-labelledby'?'memo-label':null}
 getBoundingClientRect(){return {left:0,top:0,right:40,bottom:20,width:40,height:20}} closest(){return null} matches(){return false}
 cloneNode(){return new Input()} dispatchEvent(e){this.events.push(e)}}
global.HTMLInputElement=Input;const field=new Input();field.events=[];
const button={tagName:'BUTTON',innerText:'Save',labels:[],isConnected:true,disabled:false,getAttribute:()=>null,
 getBoundingClientRect:()=>({left:0,top:30,right:40,bottom:50,width:40,height:20}),closest:()=>null,matches:()=>false,click(){this.clicked=true}};
const host={tagName:'DIV',closest:()=>null};const label={textContent:'Memo'};
const root={host,innerHTML:'<input><button>Save</button>',getElementById:id=>id==='memo-label'?label:null,
 querySelectorAll:s=>s==='*'?[field,button]:s.startsWith('button,')?[field,button]:s==='input,textarea,select'?[field]:[]};
host.shadowRoot=root;field.getRootNode=button.getRootNode=()=>root;
global.document={documentElement:{outerHTML:'<html>stable</html>'},querySelectorAll:s=>s==='*'?[host]:[],getElementById:()=>null};
(async()=>{let inventory=eval(scripts.inventory),read=eval(scripts.field);
 let preview=await eval(scripts.click.replace('ARGS',JSON.stringify({mode:'preview',index:1})));
 field.value='changed';let stale=await eval(scripts.click.replace('ARGS',JSON.stringify({mode:'apply',index:1,control:preview.control,snapshot:preview.snapshot})));
 let edit=await eval(scripts.entry.replace('ARGS',JSON.stringify({mode:'preview',index:0,value:'new'})));
 let applied=await eval(scripts.entry.replace('ARGS',JSON.stringify({mode:'apply',index:0,value:'new',control:edit.control,snapshot:edit.snapshot})));
 let edited=field.value;label.textContent='Bank account number';let sensitive=eval(scripts.field);field.type='number';field.value='123456';let sensitiveState=eval(scripts.state);
 process.stdout.write(JSON.stringify({inventory,read,stale,applied,sensitive,sensitiveState,edited,events:field.events.map(e=>[e.type,e.bubbles,e.composed])}));
})().catch(e=>{console.error(e);process.exit(1)});
'''
        scripts = {
            'inventory': browser_frame_controls._CONTROLS.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100'),
            'field': browser_frame_field._FIELD.replace('CONTROL_INDEX', '0'),
            'state': browser_frame_state._STATE.replace('CONTROL_INDEX', '0'),
            'click': browser_frame_click._CLICK,
            'entry': browser_frame_entry._SCRIPT,
        }
        result = subprocess.run(['node', '-e', harness], input=json.dumps(scripts), text=True, capture_output=True, check=True, timeout=10)
        value = json.loads(result.stdout)
        self.assertEqual([x['label'] for x in value['inventory']['controls']], ['Memo', 'Save'])
        self.assertEqual(value['read']['value'], 'before')
        self.assertEqual(value['stale'], {'error': 'page_changed'})
        self.assertEqual(value['applied'], {'status': 'requested'})
        self.assertEqual(value['edited'], 'new')
        self.assertEqual(value['sensitive'], {'error': 'sensitive_field'})
        self.assertEqual(value['sensitiveState'], {'error': 'sensitive_field'})
        self.assertEqual(value['events'], [['input', True, True], ['change', True, True]])
