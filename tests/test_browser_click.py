import json
import shutil
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from baselane_mcp.browser_click import _SCRIPT, _proposal_digest, apply, prepare, receipt, receipts


class BrowserClickTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_preview_click_and_stale_page(self):
        harness = r'''
const fs = require('fs');
const input = JSON.parse(fs.readFileSync(0,'utf8'));
const webcrypto = require('crypto').webcrypto;
Object.defineProperty(global, 'crypto', {value:{subtle:{digest:async (...args) => {
 const digest = await webcrypto.subtle.digest(...args);
 if (input.duringDigest) document.documentElement.outerHTML = '<html>changed</html>';
 return digest;
}}}});
global.location = {origin:'https://app.baselane.com', pathname:'/leases', href:'https://app.baselane.com/leases'};
global.getComputedStyle = el => ({visibility:'visible',display:'block',opacity:el.opacity || '1'});
let clicked = false;
const button = {tagName:'BUTTON', innerText:'Edit', isConnected:true, disabled:false,
 getAttribute:() => null, getClientRects:() => [1], closest:() => null, click:() => {clicked = true;}};
if (input.readOnly) {button.tagName='INPUT'; button.type='text'; button.readOnly=true; button.matches=() => false;
 button.getAttribute = key => key === 'placeholder' ? 'Search' : null;}
if (input.transparent) button.parentElement = {opacity:'0'};
global.document = {documentElement:{outerHTML: input.changed ? '<html>changed</html>' : '<html>original</html>'},
 querySelectorAll:s => s.startsWith('button,') ? [button] : []};
(async () => { const crypto = globalThis.crypto;
 process.stdout.write(JSON.stringify({result:await eval(input.script),clicked})); })();
'''
        def execute(args, changed=False, during_digest=False, read_only=False, transparent=False):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':expression, 'changed':changed, 'duringDigest':during_digest, 'readOnly':read_only, 'transparent':transparent}),
                                    text=True, encoding='utf-8', capture_output=True, check=True, timeout=30)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0})
        self.assertFalse(preview['clicked'])
        self.assertEqual(preview['result']['control']['label'], 'Edit')
        args = {'mode':'apply','index':0,'control':preview['result']['control'], 'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args), {'result':{'status':'requested'}, 'clicked':True})
        self.assertEqual(execute(args, changed=True), {'result':{'error':'page_changed'}, 'clicked':False})
        self.assertEqual(execute(args, during_digest=True), {'result':{'error':'page_changed'}, 'clicked':False})
        self.assertEqual(execute(args, transparent=True), {'result':{'error':'control_not_found'}, 'clicked':False})
        search = execute({'mode':'preview','index':0}, read_only=True)['result']
        self.assertEqual(search['control']['label'], 'Search')
        args = {'mode':'apply','index':0,'control':search['control'], 'snapshot':search['snapshot']}
        self.assertEqual(execute(args, read_only=True)['result'], {'status':'requested'})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_accessible_option_preview_and_click(self):
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/rent',href:'https://app.baselane.com/rent'};
global.getComputedStyle=()=>({visibility:'visible',display:'block',opacity:'1'});
let clicked=false;
const el={tagName:'DIV',innerText:'Choice',isConnected:true,disabled:false,
 getAttribute:k=>k==='role'?input.role:k==='aria-disabled'&&input.disabled?'true':null,
 getClientRects:()=>[1],closest:()=>null,matches:()=>false,click:()=>{clicked=true;}};
global.document={documentElement:{outerHTML:'<html>same</html>'},querySelectorAll:s=>s.startsWith('button,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),clicked})))();
'''
        def execute(args, role, disabled=False):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':expression,'role':role,'disabled':disabled}),
                                    text=True, encoding='utf-8', capture_output=True, check=True, timeout=30)
            return json.loads(result.stdout)
        for role in ('link','checkbox','radio','switch','option','menuitem','menuitemcheckbox','menuitemradio','tab','combobox'):
            with self.subTest(role=role):
                preview = execute({'mode':'preview','index':0},role)
                self.assertEqual(preview['result']['control']['kind'], 'role:' + role)
                self.assertEqual(preview['result']['control']['label'], 'Choice')
                args = {'mode':'apply','index':0,'control':preview['result']['control'],'snapshot':preview['result']['snapshot']}
                self.assertTrue(execute(args,role)['clicked'])
                self.assertEqual(execute(args,role,True)['result'], {'error':'control_unavailable'})
        self.assertEqual(execute({'mode':'preview','index':0},'note')['result'], {'error':'not_clickable'})

    def test_browser_control_selectors_stay_in_sync(self):
        import re
        from baselane_mcp import browser_controls, browser_field_value, browser_form_state, browser_options
        scripts = [_SCRIPT, browser_controls._SCRIPT, browser_field_value._SCRIPT, browser_form_state._SCRIPT, browser_options._SCRIPT]
        selectors = [re.search(r"shadowQuery\('(button,.*?)'\)", script).group(1) for script in scripts]
        self.assertEqual(len(set(selectors)), 1)
        self.assertIn('[role="link"]', selectors[0])
        self.assertIn('[role="option"]', selectors[0])
        self.assertIn('[role="combobox"]', selectors[0])

    def test_receipt_prevents_duplicate_and_ambiguous_retry(self):
        value = {'status':'ok','control':{'kind':'button','label':'Edit','disabled':False}, 'snapshot':'a'*64}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.browser_click._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_click._run', return_value=value):
            prepared = prepare(0, 'Open the edit screen')
            self.assertEqual(prepared['proposal']['control']['label'], 'Edit')
        proposal, digest = prepared['proposal'], prepared['sha256']
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_click._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_click._run', return_value={'error':'browser_request_failed'}) as run:
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal, digest)
            result = apply(Path(directory), proposal, digest, confirm=True)
            self.assertEqual(result['error'], 'click_outcome_uncertain')
            self.assertEqual(receipt(Path(directory), digest)['receipt']['status'], 'applying')
            self.assertEqual(receipts(Path(directory))['receipts'][0]['sha256'], digest)
            self.assertEqual(receipts(Path(directory), limit=1, offset=1)['receipts'], [])
            with self.assertRaises(ValueError):
                receipts(Path(directory), limit=True)
            with self.assertRaises(ValueError):
                apply(Path(directory), proposal, digest, confirm=True)
            revised = {**proposal, 'intent': 'Open edit again'}
            with self.assertRaises(ValueError):
                apply(Path(directory), revised, _proposal_digest(revised), confirm=True)
            self.assertEqual(run.call_count, 1)

    def test_modified_proposal_rejected_without_browser_access(self):
        with self.assertRaises(ValueError):
            apply(Path('/unused'), {'intent':'changed'}, 'a'*64, confirm=True)

    def test_concurrent_descriptions_cannot_click_same_snapshot_twice(self):
        value = {'status':'ok', 'control':{'kind':'button', 'label':'Submit', 'disabled':False}, 'snapshot':'a'*64}
        entered = threading.Event()
        release = threading.Event()
        def click(*args):
            entered.set()
            if not release.wait(5):
                raise TimeoutError('test did not release click')
            return {'status':'requested'}
        with tempfile.TemporaryDirectory() as directory, \
             patch('baselane_mcp.connector.windows_private', return_value=True), \
             patch('baselane_mcp.browser_click._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_click._run', return_value=value):
            first = prepare(0, 'Submit the form')
            second = prepare(0, 'Send the form')
            with patch('baselane_mcp.browser_click._run', side_effect=click) as run, ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(apply, Path(directory), first['proposal'], first['sha256'], True)
                try:
                    self.assertTrue(entered.wait(5))
                    b = pool.submit(apply, Path(directory), second['proposal'], second['sha256'], True)
                finally:
                    release.set()
                self.assertEqual(a.result(timeout=10)['status'], 'requested')
                with self.assertRaisesRegex(ValueError, 'distinct intent_id'):
                    b.result(timeout=10)
                self.assertEqual(run.call_count, 1)

    def test_repeated_click_requires_distinct_intent_and_uncertain_resolution(self):
        from baselane_mcp import browser_click, browser_point
        for module, args, control in (
            (browser_click, (0,), {'kind':'button','label':'Next','disabled':False}),
            (browser_point, (0.5, 0.5), {'kind':'point:'+'a'*64,'label':'Next','disabled':False}),
        ):
            with self.subTest(module=module.__name__), tempfile.TemporaryDirectory() as directory, \
                 patch('baselane_mcp.connector.windows_private', return_value=True), \
                 patch.object(module, '_browser_target', return_value=(9222, 'tab')), \
                 patch.object(module, '_run', return_value={'control':control, 'snapshot':'b'*64}) as run:
                state = Path(directory)
                first = module.prepare(*args, 'First')
                run.return_value = {'status':'requested'}
                self.assertEqual(module.apply(state, first['proposal'], first['sha256'], True)['status'], 'requested')
                run.return_value = {'control':control, 'snapshot':'b'*64}
                no_id = module.prepare(*args, 'Changed description')
                with self.assertRaises(ValueError): module.apply(state, no_id['proposal'], no_id['sha256'], True)
                second = module.prepare(*args, 'Second', 'second')
                run.return_value = {'error':'browser_request_failed'}
                self.assertEqual(module.apply(state, second['proposal'], second['sha256'], True)['error'], 'click_outcome_uncertain')
                run.return_value = {'control':control, 'snapshot':'b'*64}
                third = module.prepare(*args, 'Third', 'third')
                with self.assertRaises(ValueError): module.apply(state, third['proposal'], third['sha256'], True)
                with self.assertRaises(ValueError): browser_click.resolve_receipt(state, second['sha256'], 'verified_not_applied', 'Checked')
                with self.assertRaises(ValueError): browser_click.resolve_receipt(state, second['sha256'], 'unknown', 'Checked', True)
                browser_click.resolve_receipt(state, second['sha256'], 'verified_not_applied', 'Checked', True)
                self.assertEqual(browser_click.receipt(state, second['sha256'])['receipt']['resolution']['evidence'], 'Checked')
                with self.assertRaises(ValueError): browser_click.resolve_receipt(state, second['sha256'], 'verified_applied', 'Checked', True)
                reused = module.prepare(*args, 'Different wording', 'second')
                with self.assertRaises(ValueError): module.apply(state, reused['proposal'], reused['sha256'], True)
                run.return_value = {'status':'requested'}
                self.assertEqual(module.apply(state, third['proposal'], third['sha256'], True)['status'], 'requested')
                self.assertEqual(browser_click.receipts(state)['receipts'][1]['resolution']['outcome'], 'verified_not_applied')
                with self.assertRaises(ValueError): module.apply(state, second['proposal'], second['sha256'], True)
                for invalid in ('', 'bad id', 'x'*129, 1):
                    with self.assertRaises(ValueError): module.prepare(*args, 'Step', invalid)

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_dialog_option_is_previewed_and_clicked(self):
        harness = r'''
const fs=require('fs'); const input=JSON.parse(fs.readFileSync(0,'utf8'));
Object.defineProperty(global,'crypto',{value:require('crypto').webcrypto});
global.location={origin:'https://app.baselane.com',pathname:'/cashflow',href:'https://app.baselane.com/cashflow'};
global.getComputedStyle=()=>({visibility:'visible',display:'block'});
let clicked=false;
const el={tagName:'DIV',innerText:'Last 7 days',isConnected:true,disabled:false,
 getAttribute:()=>null,getClientRects:()=>[1],closest:()=>null,matches:()=>true,click:()=>{clicked=true;}};
global.document={documentElement:{outerHTML:'<html>same</html>'},querySelectorAll:s=>s.startsWith('button,')?[el]:[]};
(async()=>process.stdout.write(JSON.stringify({result:await eval(input.script),clicked})))();
'''
        def execute(args):
            expression = _SCRIPT.replace('ARGS', json.dumps(args), 1)
            result = subprocess.run(['node','-e',harness], input=json.dumps({'script':expression}),
                                    text=True, encoding='utf-8', capture_output=True, check=True, timeout=30)
            return json.loads(result.stdout)
        preview = execute({'mode':'preview','index':0})
        self.assertEqual(preview['result']['control']['label'], 'Last 7 days')
        self.assertFalse(preview['clicked'])
        args = {'mode':'apply','index':0,'control':preview['result']['control'], 'snapshot':preview['result']['snapshot']}
        self.assertEqual(execute(args), {'result':{'status':'requested'}, 'clicked':True})
