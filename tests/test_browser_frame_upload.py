import json
import shutil
import subprocess
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_frame_upload import _SCRIPT, inspect, prepare, apply
from baselane_mcp.browser_upload import receipt, resolve_receipt


class FrameUploadTests(unittest.TestCase):
    def setUp(self):
        # These tests mock CDP command responses; connection routing has its own tests.
        isolation = patch('baselane_mcp.browser_frame_connection._isolated_context', side_effect=lambda session, frame_id: session)
        isolation.start()
        self.addCleanup(isolation.stop)

    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_script_selects_files_and_rejects_stale_or_nonmultiple(self):
        harness = r'''
const fs=require('fs'); const d=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',href:'https://vendor.example/form'};
let events=[]; let el={tagName:'INPUT',type:'file',multiple:d.multiple,disabled:false,isConnected:true,
 getAttribute:k=>k==='aria-label'?'Upload':null,matches:()=>false,dispatchEvent:e=>events.push(e.type)};
global.document={documentElement:{outerHTML:d.changed?'<html>changed</html>':'<html>same</html>'},querySelectorAll:()=>[el]};
global.DataTransfer=class {constructor(){this.files=[];this.items={add:f=>this.files.push(f)}}};
global.File=class {constructor(bytes,name,options){this.name=name;this.type=options.type;this.bytes=Array.from(bytes[0])}};
global.Event=class {constructor(type){this.type=type}};
(async()=>process.stdout.write(JSON.stringify({result:await eval(d.script),events,files:el.files||[]})))();
'''
        def execute(args, changed=False, multiple=True):
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':_SCRIPT.replace('ARGS',json.dumps(args),1),'changed':changed,'multiple':multiple}), text=True,capture_output=True,check=True,timeout=10)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0,'count':2})['result']
        args = {'mode':'apply','index':0,'count':2,'control':preview['control'],'snapshot':preview['snapshot'],
                'files':[{'filename':'one.txt','mime_type':'text/plain','content':'YQ=='},{'filename':'two.txt','mime_type':'text/plain','content':'Yg=='}]}
        result = execute(args)
        self.assertEqual(result['result'], {'status':'requested'})
        self.assertEqual(result['events'], ['input','change'])
        self.assertEqual([f['name'] for f in result['files']], ['one.txt','two.txt'])
        self.assertEqual([f['bytes'] for f in result['files']], [[97],[98]])
        self.assertEqual(execute(args, changed=True)['result'], {'error':'page_changed'})
        self.assertEqual(execute(args, multiple=False)['result'], {'error':'not_clickable'})

    def test_concurrent_selections_dispatch_once(self):
        preview = {'status':'ok','control':{'kind':'input:file','label':'Upload','disabled':False},'snapshot':'a'*64}
        entered, release = threading.Event(), threading.Event()
        def dispatch(*args):
            entered.set()
            if not release.wait(5): raise TimeoutError('dispatch was not released')
            return {'status':'requested'}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_upload._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_upload.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_upload._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_upload._parent_snapshot',return_value='b'*64), \
             patch('baselane_mcp.browser_frame_upload._run',return_value=preview):
            path = Path(directory)/'document.txt'; path.write_text('contents')
            first = prepare(0,0,[str(path)],'Attach document')
            second = prepare(0,0,[str(path)],'Attach same document again')
            with patch('baselane_mcp.browser_frame_upload._run',side_effect=dispatch) as run, ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(apply,Path(directory),first['proposal'],first['sha256'],True)
                try:
                    self.assertTrue(entered.wait(5))
                    b = pool.submit(apply,Path(directory),second['proposal'],second['sha256'],True)
                finally:
                    release.set()
                self.assertEqual(a.result(timeout=10)['status'],'requested')
                with self.assertRaisesRegex(ValueError,'distinct intent_id'): b.result(timeout=10)
                self.assertEqual(run.call_count,1)

    def test_inventory_rejects_changed_frame_and_returns_hidden_inputs(self):
        data = {'status':'ok','total':1,'offset':0,'inputs':[{'label':'Upload','disabled':False,'multiple':True,'accept':'application/pdf','visible':False}]}
        origin = {'result':{'value':'https://vendor.example'}}
        inventory = {'result':{'value':data}}
        with patch('baselane_mcp.browser_frame_upload._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_upload.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_upload._frame_identity',return_value=('frame',42)) as identity, \
             patch('baselane_mcp.browser_frame_upload._call',side_effect=[origin,inventory,origin,origin,inventory,origin]):
            self.assertEqual(inspect(0),data)
            identity.side_effect = [('frame',42),('other',43)]
            self.assertEqual(inspect(0),{'error':'frame_inspection_failed'})

    def test_changed_files_and_frame_block_dispatch_and_uncertain_retry(self):
        preview = {'status':'ok','control':{'kind':'input:file','label':'Upload','disabled':False},'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private',return_value=True), \
             patch('baselane_mcp.browser_frame_upload._browser_target',return_value=(9222,'tab')), \
             patch('baselane_mcp.browser_frame_upload.connect',side_effect=lambda *a,**k:nullcontext(object())), \
             patch('baselane_mcp.browser_frame_upload._frame_identity',return_value=('frame',42)), \
             patch('baselane_mcp.browser_frame_upload._parent_snapshot',return_value='b'*64) as snapshot, \
             patch('baselane_mcp.browser_frame_upload._run',return_value=preview) as run:
            path = Path(directory)/'document.txt'; path.write_text('before')
            first = prepare(0,0,[str(path)],'Attach document','first')
            second = prepare(0,0,[str(path)],'Attach document again','second')
            run.reset_mock()
            with self.assertRaises(ValueError): apply(Path(directory),first['proposal'],first['sha256'])
            path.write_text('after')
            with self.assertRaisesRegex(ValueError,'files changed'): apply(Path(directory),first['proposal'],first['sha256'],True)
            run.assert_not_called()
            path.write_text('before'); snapshot.return_value='c'*64
            self.assertEqual(apply(Path(directory),first['proposal'],first['sha256'],True)['error'],'file_selection_outcome_uncertain')
            run.assert_not_called()
            self.assertEqual(receipt(Path(directory),first['sha256'])['receipt']['status'],'applying')
            with self.assertRaisesRegex(ValueError,'uncertain'): apply(Path(directory),second['proposal'],second['sha256'],True)
            with self.assertRaisesRegex(ValueError,'partial'): resolve_receipt(Path(directory),first['sha256'],'verified_partially_applied','Checked',True)
            resolve_receipt(Path(directory),first['sha256'],'verified_not_applied','Checked',True)
            snapshot.return_value='b'*64; run.return_value={'status':'requested'}
            self.assertEqual(apply(Path(directory),second['proposal'],second['sha256'],True)['status'],'requested')
