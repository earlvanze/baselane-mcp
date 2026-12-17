import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from baselane_mcp import browser_multi_upload as multi, browser_upload as single


class MultiUploadTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_selects_all_files_and_rejects_non_multiple_input(self):
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/transactions',href:'https://app.baselane.com/transactions'};
global.Event=class {constructor(type){this.type=type;}};
global.File=class {constructor(parts,name,options){this.bytes=[...parts[0]];this.name=name;this.type=options.type;}};
global.DataTransfer=class {constructor(){this.files=[];this.items={add:f=>this.files.push(f)};}};
const field={tagName:'INPUT',type:'file',multiple:input.multiple,isConnected:true,disabled:false,id:'upload',labels:[],value:'',events:[],files:[],getAttribute:()=>null,matches:()=>false,dispatchEvent(e){this.events.push(e.type);}};
global.document={documentElement:{outerHTML:'<html>same</html>'},querySelectorAll:()=>[field]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),files:field.files,events:field.events})))();
'''
        def execute(args, multiple=True):
            expression = multi._SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':expression,'multiple':multiple}), text=True, capture_output=True, check=True, timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0})['result']
        self.assertEqual(preview['status'], 'ok')
        self.assertEqual(execute({'mode':'preview','index':0}, False)['result']['error'], 'not_clickable')
        args = {'mode':'apply','index':0,'control':preview['control'],'snapshot':preview['snapshot'], 'files':[
            {'filename':'a.txt','mime_type':'text/plain','content':'YQ=='}, {'filename':'b.txt','mime_type':'text/plain','content':'Yg=='}]}
        selected = execute(args)
        self.assertEqual([x['bytes'] for x in selected['files']], [[97], [98]])
        self.assertEqual(selected['events'], ['input','change'])
        self.assertEqual(execute(args, False)['result']['error'], 'not_clickable')

    def test_content_limits_receipt_and_single_upload_duplicate_guard(self):
        response={'control':{'kind':'input:file','label':'Receipts','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch.object(multi, '_browser_target', return_value=(9222,'tab')), \
             patch.object(single, '_browser_target', return_value=(9222,'tab')), \
             patch.object(multi, '_run', return_value=response), \
             patch.object(single, '_run', return_value=response):
            state=Path(directory)
            a,b=state/'a.txt',state/'b.txt'
            a.write_bytes(b'one'); b.write_bytes(b'two')
            paths=[str(a),str(b)]
            with patch.dict('os.environ', {'BASELANE_MAX_UPLOAD_BYTES':'5'}), self.assertRaises(ValueError):
                multi.prepare(0,paths,'Attach files')
            proposal=multi.prepare(0,paths,'Attach files')
            one=single.prepare(0,str(a),'Attach one')
            b.write_bytes(b'new')
            with self.assertRaises(ValueError): multi.apply(state,proposal['proposal'],proposal['sha256'],True)

            b.write_bytes(b'two')
            with patch.object(multi, '_run', return_value={'error':'browser_request_failed'}) as run:
                self.assertEqual(multi.apply(state,proposal['proposal'],proposal['sha256'],True)['error'], 'file_selection_outcome_uncertain')
                sent=run.call_args.args[2]['files']
                self.assertEqual([f['content'] for f in sent], ['b25l','dHdv'])
            saved=single.receipt(state,proposal['sha256'])['receipt']
            self.assertEqual(saved['status'],'applying')
            self.assertNotIn('b25l',json.dumps(saved))
            with self.assertRaises(ValueError): single.apply(state,one['proposal'],one['sha256'],True)
            with self.assertRaises(ValueError): multi.apply(state,proposal['proposal'],proposal['sha256'],True)

    def test_uncertain_multi_selection_blocks_single_until_resolved(self):
        response={'control':{'kind':'input:file','label':'Receipts','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch.object(multi, '_browser_target', return_value=(9222,'tab')), \
             patch.object(single, '_browser_target', return_value=(9222,'tab')), \
             patch.object(multi, '_run', return_value=response), \
             patch.object(single, '_run', return_value=response):
            state=Path(directory)
            a,b=state/'a.txt',state/'b.txt'
            a.write_bytes(b'one'); b.write_bytes(b'two')
            first=multi.prepare(0,[str(a),str(b)],'Attach both')
            next_action=single.prepare(0,str(b),'Attach missing file','later')
            with patch.object(multi,'_run',return_value={'error':'browser_request_failed'}):
                self.assertEqual(multi.apply(state,first['proposal'],first['sha256'],True)['error'],'file_selection_outcome_uncertain')
            with self.assertRaises(ValueError): single.apply(state,next_action['proposal'],next_action['sha256'],True)
            with self.assertRaises(ValueError): single.resolve_receipt(state,first['sha256'],'verified_partially_applied','Checked')
            with self.assertRaises(ValueError): single.resolve_receipt(state,first['sha256'],'unknown','Checked',True)
            single.resolve_receipt(state,first['sha256'],'verified_partially_applied','First file present; second absent',True)
            self.assertEqual(single.receipts(state)['receipts'][0]['resolution']['outcome'],'verified_partially_applied')
            with self.assertRaises(ValueError): single.resolve_receipt(state,first['sha256'],'verified_applied','Checked',True)
            with self.assertRaises(ValueError): multi.apply(state,first['proposal'],first['sha256'],True)
            no_id=single.prepare(0,str(b),'Attach missing file')
            with self.assertRaises(ValueError): single.apply(state,no_id['proposal'],no_id['sha256'],True)
            with patch.object(single,'_run',return_value={'status':'requested'}):
                self.assertEqual(single.apply(state,next_action['proposal'],next_action['sha256'],True)['status'],'requested')
            reused=single.prepare(0,str(b),'Different words','later')
            with self.assertRaises(ValueError): single.apply(state,reused['proposal'],reused['sha256'],True)
