import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_upload import _INVENTORY, _SCRIPT, apply, prepare, receipt, receipts
from baselane_mcp.browser_frame_upload import _SCRIPT as _FRAME_SCRIPT


class UploadTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_shadow_file_inventory_and_selection_use_same_index(self):
        harness = r'''
const fs=require('fs'); const scripts=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://app.baselane.com',pathname:'/transactions',href:'https://app.baselane.com/transactions'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
global.Event=class {constructor(type,options){this.type=type;Object.assign(this,options)}};
global.File=class {constructor(parts,name){this.name=name}};
global.DataTransfer=class {constructor(){this.files=[];this.items={add:f=>this.files.push(f)}}};
const host={parentElement:null,closest:()=>false,getRootNode:()=>document};
const root={host,innerHTML:'original',getElementById:id=>id==='label'?{textContent:'Shadow receipt'}:null,
 querySelectorAll:s=>s==='*'?[]:s.includes('input')?[field]:[]};
host.shadowRoot=root;
const field={tagName:'INPUT',type:'file',isConnected:true,disabled:false,multiple:true,labels:[],files:[],value:'',parentElement:null,
 getRootNode:()=>root,getAttribute:k=>k==='aria-labelledby'?'label':null,matches:()=>false,closest:()=>false,
 getClientRects:()=>[{}],events:[],dispatchEvent(e){this.events.push([e.type,e.bubbles,e.composed])}};
global.document={documentElement:{outerHTML:'<html></html>'},querySelectorAll:s=>s==='*'?[host]:[],getElementById:()=>null};
(async()=>{const inventory=eval(scripts.inventory);const top=await eval(scripts.top);const frame=await eval(scripts.frame);
 const applyArgs={mode:'apply',index:0,control:top.control,snapshot:top.snapshot,filename:'fixture.txt',mime_type:'text/plain',content:'YQ=='};
 const applied=await eval(scripts.topTemplate.replace('ARGS',JSON.stringify(applyArgs)));
 const frameArgs={mode:'apply',index:0,count:1,control:frame.control,snapshot:frame.snapshot,files:[{filename:'frame.txt',mime_type:'text/plain',content:'YQ=='}]};
 const frameApplied=await eval(scripts.frameTemplate.replace('ARGS',JSON.stringify(frameArgs)));
 root.innerHTML='changed'; const stale=await eval(scripts.topTemplate.replace('ARGS',JSON.stringify(applyArgs)));
 const frameStale=await eval(scripts.frameTemplate.replace('ARGS',JSON.stringify(frameArgs)));
 process.stdout.write(JSON.stringify({inventory,top,frame,applied,frameApplied,stale,frameStale,events:field.events,files:field.files.map(f=>f.name)}));})();
'''
        scripts = {'inventory': _INVENTORY.replace('OFFSET', '0').replace('LIMIT', '100'),
                   'top': _SCRIPT.replace('ARGS', json.dumps({'mode':'preview','index':0}), 1),
                   'topTemplate': _SCRIPT,
                   'frame': _FRAME_SCRIPT.replace('ARGS', json.dumps({'mode':'preview','index':0,'count':1}), 1),
                   'frameTemplate': _FRAME_SCRIPT}
        result = subprocess.run(['node', '-e', harness], input=json.dumps(scripts), text=True,
                                capture_output=True, check=True, timeout=10)
        value = json.loads(result.stdout)
        self.assertEqual(value['inventory']['inputs'][0]['label'], 'Shadow receipt')
        self.assertEqual(value['top']['control'], value['frame']['control'])
        self.assertEqual(value['top']['control']['label'], 'Shadow receipt')
        self.assertEqual(value['applied'], {'status':'requested'})
        self.assertEqual(value['frameApplied'], {'status':'requested'})
        self.assertEqual(value['stale'], {'error':'page_changed'})
        self.assertEqual(value['frameStale'], {'error':'page_changed'})
        self.assertEqual(value['files'], ['frame.txt'])
        self.assertEqual(value['events'], [['input', True, True], ['change', True, True]] * 2)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_preview_select_and_changed_page(self):
        harness = r'''
const fs = require('fs'); const input = JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global, 'crypto', {value:require('crypto').webcrypto});
global.location = {origin:'https://app.baselane.com',pathname:'/transactions',href:'https://app.baselane.com/transactions'};
global.Event = class { constructor(type) { this.type = type; } };
global.File = class { constructor(parts, name, options) {this.bytes = [...parts[0]];this.name = name;this.type = options.type;} };
global.DataTransfer = class { constructor() {this.files=[];this.items={add:f=>this.files.push(f)};} };
const field = {tagName:'INPUT',type:'file',isConnected:true,disabled:false,id:'upload',labels:[],value:'',events:[],files:[],
 getAttribute:()=>null,matches:()=>false,dispatchEvent(event) {this.events.push(event.type);}};
global.document = {documentElement:{outerHTML:input.changed ? '<html>changed</html>' : '<html>original</html>'},
 querySelectorAll:()=>[field]};
(async () => process.stdout.write(JSON.stringify({result:await eval(input.script),files:field.files,events:field.events})))();
'''
        def execute(args, changed=False):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':expression, 'changed':changed}),
                                    text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0})
        self.assertEqual(preview['files'], [])
        self.assertEqual(preview['result']['control'], {'kind':'input:file','label':'upload','disabled':False})
        args = {'mode':'apply','index':0,'control':preview['result']['control'],'snapshot':preview['result']['snapshot'],
                'filename':'receipt.txt','mime_type':'text/plain','content':'YWJj'}
        selected = execute(args)
        self.assertEqual(selected['result'], {'status':'requested'})
        self.assertEqual(selected['files'], [{'bytes':[97,98,99], 'name':'receipt.txt', 'type':'text/plain'}])
        self.assertEqual(selected['events'], ['input','change'])
        self.assertEqual(execute(args, changed=True)['result'], {'error':'page_changed'})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_inventory_lists_hidden_inputs_without_file_values(self):
        harness = r'''
const fs = require('fs'); const script = fs.readFileSync(0,'utf8');
global.location = {origin:'https://app.baselane.com',pathname:'/transactions'};
global.getComputedStyle = () => ({visibility:'visible',display:'none'});
const field = {id:'receipt', labels:[], disabled:false, multiple:true, value:'secret.pdf',
 getAttribute:k => k === 'accept' ? '.pdf' : null, matches:()=>false, getClientRects:()=>[]};
global.document = {querySelectorAll:()=>[field]};
process.stdout.write(JSON.stringify(eval(script)));
'''
        expression = _INVENTORY.replace('OFFSET', '0').replace('LIMIT', '100')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout), {'status':'ok','total':1,'offset':0,'inputs':[
            {'label':'receipt','disabled':False,'multiple':True,'accept':'.pdf','visible':False}]})

    def test_approval_content_verification_and_uncertain_receipt(self):
        value = {'status':'ok','control':{'kind':'input:file','label':'Receipt','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_upload._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_upload._run', return_value=value):
            path = Path(directory) / 'receipt.txt'
            path.write_bytes(b'private content')
            proposal = prepare(0, str(path), 'Attach receipt')
            other = prepare(0, str(path), 'Attach receipt again')
            self.assertNotIn('private content', json.dumps(proposal))
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal['proposal'], proposal['sha256'])
            path.write_bytes(b'different data!')
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal['proposal'], proposal['sha256'], True)
            path.write_bytes(b'private content')
            with patch('baselane_mcp.browser_upload._run', return_value={'error':'browser_request_failed'}) as run:
                self.assertEqual(apply(Path(directory), proposal['proposal'], proposal['sha256'], True)['error'], 'file_selection_outcome_uncertain')
                self.assertEqual(receipt(Path(directory), proposal['sha256'])['receipt']['status'], 'applying')
                self.assertEqual(receipts(Path(directory))['total'], 1)
                self.assertNotIn('private content', json.dumps(receipts(Path(directory))))
                with self.assertRaises(ValueError):
                    apply(Path(directory), other['proposal'], other['sha256'], True)
                self.assertEqual(run.call_count, 1)

    def test_successful_request_stores_metadata_only(self):
        value = {'status':'ok','control':{'kind':'input:file','label':'Receipt','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_upload._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_upload._run', return_value=value):
            path = Path(directory) / 'receipt.txt'
            path.write_bytes(b'confidential receipt')
            proposal = prepare(0, str(path), 'Attach receipt')
            with patch('baselane_mcp.browser_upload._run', return_value={'status':'requested'}) as run:
                self.assertEqual(apply(Path(directory), proposal['proposal'], proposal['sha256'], True)['status'], 'requested')
                self.assertEqual(run.call_args.args[2]['content'], 'Y29uZmlkZW50aWFsIHJlY2VpcHQ=')
            saved = receipt(Path(directory), proposal['sha256'])['receipt']
            self.assertEqual(saved['status'], 'requested')
            self.assertNotIn('confidential receipt', json.dumps(saved))
            self.assertNotIn('Y29uZmlkZW50aWFsIHJlY2VpcHQ=', json.dumps(saved))

    def test_configurable_size_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'receipt.txt'
            path.write_bytes(b'1234')
            with patch.dict(os.environ, {'BASELANE_MAX_UPLOAD_BYTES':'3'}), self.assertRaises(ValueError):
                prepare(0, str(path), 'Attach')
            with patch.dict(os.environ, {'BASELANE_MAX_UPLOAD_BYTES':'4'}), \
                 patch('baselane_mcp.browser_upload._browser_target', return_value={'error':'no_baselane_tab'}):
                self.assertEqual(prepare(0, str(path), 'Attach'), {'error':'no_baselane_tab'})
