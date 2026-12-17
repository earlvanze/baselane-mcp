import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_text import _SCRIPT, inspect_browser_text
from test_statements import socket


class BrowserTextTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_visible_text_excludes_hidden_and_editable_content(self):
        harness = r'''
const fs = require('fs');
global.location = {origin:'https://app.baselane.com', pathname:'/cashflow'};
global.NodeFilter = {SHOW_ELEMENT:1, SHOW_TEXT:4};
global.getComputedStyle = p => ({visibility:p.hidden ? 'hidden' : 'visible', display:'block'});
function node(value, excluded=false, hidden=false) { return {nodeValue:value, parentElement:{hidden,
 getRootNode:()=>({}), closest:() => excluded ? {} : null, getClientRects:() => [1]}}; }
const nodes = [node(' Rent   received '), node('PRIVATE INPUT', true), node('HIDDEN', false, true), node('😀 $100')];
global.document = {body:{}, createTreeWalker:() => ({nextNode:() => nodes.shift() || null})};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0, 'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '5').replace('PAGE_LIMIT', '10')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, encoding='utf-8', capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout), {'status': 'ok', 'total': 20, 'offset': 5, 'text': 'received 😀', 'truncated': False})

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_open_shadow_text_and_hidden_hosts(self):
        harness = r'''
const fs=require('fs');
global.location={origin:'https://app.baselane.com',pathname:'/rent'};
global.NodeFilter={SHOW_ELEMENT:1,SHOW_TEXT:4};
global.getComputedStyle=el=>({visibility:'visible',display:'block',opacity:el.transparent?'0':'1'});
const doc={};
function element(root, opts={}) { return {nodeType:1, parentElement:null, tagName:'DIV',
 getRootNode:()=>root, closest:()=>opts.excluded?{}:null, getClientRects:()=>[1], ...opts}; }
function text(value,parent) { return {nodeType:3,nodeValue:value,parentElement:parent}; }
const body=element(doc), host=element(doc), hiddenHost=element(doc,{excluded:true});
const shadow={host}, hiddenShadow={host:hiddenHost}; host.shadowRoot=shadow; hiddenHost.shadowRoot=hiddenShadow;
const inner=element(shadow), nested=element(shadow), nestedShadow={host:nested}; nested.shadowRoot=nestedShadow;
const nestedInner=element(nestedShadow), hiddenInner=element(hiddenShadow);
const direct={nodeType:3,nodeValue:'Direct',parentElement:null,parentNode:shadow};
const undisplayed={nodeType:3,nodeValue:'Unassigned',parentElement:host,parentNode:host,assignedSlot:null};
const lists=new Map([[body,[text('Outside',body),host,undisplayed,hiddenHost]],
 [shadow,[direct,text('Shadow',inner),nested]], [nestedShadow,[text('Nested',nestedInner)]],
 [hiddenShadow,[text('Secret',hiddenInner)]]]);
global.document={body,createTreeWalker:root=>{let i=0; const nodes=lists.get(root)||[]; return {nextNode:()=>nodes[i++]||null};}};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout)['text'], 'Outside Direct Shadow Nested')

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_slotted_text_obeys_rendered_ancestors(self):
        harness = r'''
const fs=require('fs');
global.location={origin:'https://app.baselane.com',pathname:'/rent'};
global.NodeFilter={SHOW_ELEMENT:1,SHOW_TEXT:4};
global.getComputedStyle=el=>({visibility:el.invisible?'hidden':'visible',display:el.hidden?'none':'block',opacity:'1'});
const doc={};
function el(root, opts={}) {return {nodeType:1,tagName:'DIV',parentElement:null,
 getRootNode:()=>root,closest:()=>null,getClientRects:()=>[1],...opts};}
const body=el(doc),host=el(doc),shadow={host}; host.shadowRoot=shadow;
const visibleSlot=el(shadow,{tagName:'SLOT',assignedNodes:()=>[1]});
const hiddenContainer=el(shadow,{hidden:true});
const hiddenSlot=el(shadow,{tagName:'SLOT',parentElement:hiddenContainer,assignedNodes:()=>[1]});
const assignedElement=el(doc,{parentElement:host,assignedSlot:hiddenSlot});
const invisibleAncestor=el(doc,{invisible:true}), visibleChild=el(doc,{parentElement:invisibleAncestor});
const nodes=[host,
 {nodeType:3,nodeValue:'Visible',parentElement:host,parentNode:host,assignedSlot:visibleSlot},
 {nodeType:3,nodeValue:'Hidden direct',parentElement:host,parentNode:host,assignedSlot:hiddenSlot},
 assignedElement,{nodeType:3,nodeValue:'Hidden child',parentElement:assignedElement,parentNode:assignedElement},
 invisibleAncestor,visibleChild,{nodeType:3,nodeValue:'Visible child',parentElement:visibleChild,parentNode:visibleChild}];
const fallback={nodeType:3,nodeValue:'Hidden fallback',parentElement:visibleSlot,parentNode:visibleSlot};
const lists=new Map([[body,nodes],[shadow,[visibleSlot,fallback,hiddenContainer,hiddenSlot]]]);
global.document={body,createTreeWalker:root=>{let i=0; const list=lists.get(root)||[];return {nextNode:()=>list[i++]||null};}};
process.stdout.write(JSON.stringify(eval(fs.readFileSync(0,'utf8'))));
'''
        expression = _SCRIPT.replace('PAGE_OFFSET', '0').replace('PAGE_LIMIT', '100')
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout)['text'], 'Visible Visible child')

    def test_response_validation_and_unicode_pagination(self):
        value = {'status': 'ok', 'total': 2, 'offset': 0, 'text': '😀x', 'truncated': False}
        with patch('baselane_mcp.browser_text._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_text.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_text(limit=2)['text'], '😀x')
        value['text'] = 'x'
        with patch('baselane_mcp.browser_text._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_text.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_text(limit=2)['error'], 'browser_request_failed')

    def test_bad_arguments_rejected(self):
        for offset, limit in [(-1, 1), (True, 1), (0, 0), (0, 10001)]:
            with self.subTest(offset=offset, limit=limit), self.assertRaises(ValueError):
                inspect_browser_text(offset, limit)
