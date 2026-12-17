import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from baselane_mcp.browser_link import _SCRIPT, inspect_browser_link_path
from test_statements import socket


class BrowserLinkTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js required')
    def test_link_paths_hide_query_and_fragment_and_reject_external_links(self):
        harness = r'''
const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
global.location = {origin:'https://app.baselane.com', pathname:'/rent', href:'https://app.baselane.com/rent'};
global.getComputedStyle = () => ({visibility:'visible',display:'block',opacity:'1'});
const el = {tagName:input.tag, type:'', getAttribute:k=>k==='href'?input.href:null,
 hasAttribute:k=>k==='href', getClientRects:()=>[1], closest:()=>null};
global.document = {querySelectorAll:()=>[el]};
process.stdout.write(JSON.stringify(eval(input.script)));
'''
        def execute(href, tag='A'):
            result = subprocess.run(['node', '-e', harness], input=json.dumps({'script':_SCRIPT.replace('CONTROL_INDEX', '0'), 'href':href, 'tag':tag}),
                                    text=True, capture_output=True, check=True, timeout=10)
            self.assertNotIn('private-value', result.stdout)
            return json.loads(result.stdout)
        self.assertEqual(execute('/properties/123?token=private-value#private-value'),
                         {'status':'ok','index':0,'path':'/properties/123','has_query':True,'has_fragment':True})
        self.assertEqual(execute('https://outside.example/private-value'), {'error':'external_link'})
        self.assertEqual(execute('javascript:alert(1)'), {'error':'external_link'})
        self.assertEqual(execute('/path', 'BUTTON'), {'error':'not_link'})
        self.assertEqual(execute('//app.baselane.com//path'), {'error':'unsupported_path'})

    def test_result_validation_and_bad_index(self):
        value = {'status':'ok','index':3,'path':'/properties','has_query':True,'has_fragment':False}
        with patch('baselane_mcp.browser_link._browser_target', return_value=(9222,'tab')), patch('baselane_mcp.browser_link.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_link_path(3)['path'], '/properties')
        value['path'] = '/properties?token=private-value'
        with patch('baselane_mcp.browser_link._browser_target', return_value=(9222,'tab')), patch('baselane_mcp.browser_link.connect', return_value=socket(value)):
            self.assertEqual(inspect_browser_link_path(3), {'error':'browser_request_failed'})
        for index in (-1, True, 1_000_000_001):
            with self.assertRaises(ValueError):
                inspect_browser_link_path(index)
