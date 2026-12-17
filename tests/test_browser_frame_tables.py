import json
import shutil
import subprocess
import unittest
from contextlib import nullcontext
from unittest.mock import patch

from baselane_mcp.browser_frame_tables import _FRAME_SCRIPT, inspect
from baselane_mcp.browser_controls import _configured_target_id
from baselane_mcp.server import inspect_browser_frame_table


class FrameTableTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to execute the browser script')
    def test_embedded_origin_and_missing_table(self):
        expression = (_FRAME_SCRIPT.replace('TABLE_INDEX', '0').replace('PAGE_OFFSET', '0')
                      .replace('PAGE_LIMIT', '20').replace('INCLUDE_ARIA_HIDDEN', 'false'))
        harness = "global.self={get origin(){return global.location.origin}};global.location={origin:'https://vendor.example',pathname:'/document'}; global.document={querySelectorAll:()=>[]}; process.stdout.write(JSON.stringify(eval(require('fs').readFileSync(0,'utf8'))));"
        result = subprocess.run(['node', '-e', harness], input=expression, text=True, capture_output=True, check=True, timeout=10)
        self.assertEqual(json.loads(result.stdout), {'origin': 'https://vendor.example', 'error': 'table_not_found', 'total_tables': 0})

    def run_inspect(self, changed=False, navigated=False, malformed=False):
        value = {'origin': 'https://vendor.example', 'status': 'ok', 'total_tables': 1,
                 'table_index': 0, 'total_rows': 1, 'offset': 0,
                 'rows': [{'index': 0, 'cells': [{'text': 'one', 'truncated': False}], 'cells_truncated': False}]}
        if malformed:
            value['rows'][0]['cells'][0]['truncated'] = 'no'
        responses = [{'result': {'value': value}}, {'result': {'value': 'https://other.example' if navigated else 'https://vendor.example'}}]
        identities = [('frame', 1), ('frame', 2 if changed else 1)]
        with patch('baselane_mcp.browser_frame_tables._browser_target', return_value=(9222, 'tab')), \
             patch('baselane_mcp.browser_frame_tables.connect', return_value=nullcontext(object())), \
             patch('baselane_mcp.browser_frame_tables.frame_connection', return_value=nullcontext(object())), \
             patch('baselane_mcp.browser_frame_tables._frame_identity', side_effect=identities), \
             patch('baselane_mcp.browser_frame_tables._call', side_effect=responses):
            return inspect(0)

    def test_frame_identity_origin_and_response_validation(self):
        self.assertEqual(self.run_inspect()['rows'][0]['cells'][0]['text'], 'one')
        for kwargs in ({'changed': True}, {'navigated': True}, {'malformed': True}):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.run_inspect(**kwargs), {'error': 'frame_inspection_failed'})

    def test_arguments_and_wrapper_target(self):
        for args in ((True,), (-1,), (0, -1), (0, 0, -1), (0, 0, 0, 21), (0, 0, 0, 1, 'yes')):
            with self.subTest(args=args), self.assertRaises(ValueError):
                inspect(*args)
        with patch('baselane_mcp.server._inspect_browser_frame_table', side_effect=lambda *a: (_configured_target_id(), *a)):
            self.assertEqual(inspect_browser_frame_table(2, 1, 3, 4, target_id='tab-123', include_aria_hidden=True),
                             ('tab-123', 2, 1, 3, 4, True))
