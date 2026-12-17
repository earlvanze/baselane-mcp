import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools import scrub_gate


class PrivacyScanTests(unittest.TestCase):
    def test_synthetic_label_does_not_exempt_secret_shape(self):
        value = 'gh' + 'p_' + 'a' * 24
        findings = scrub_gate.scan_text('input.txt', 'example credential: ' + value)
        self.assertEqual([finding[2] for finding in findings], ['secret_shape'])
        self.assertNotIn(value, repr(findings))
        self.assertEqual(scrub_gate.scan_text('input.txt', 'example credential: ' + value + ' # scrub: allow (fixture)'), [])

    def test_denylist_match_and_cli_do_not_echo_sensitive_value(self):
        value = 'private' + 'identifier'
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'denylist'
            path.write_text(value, encoding='utf-8')
            findings = scrub_gate.scan_text('input.txt', 'example ' + value, scrub_gate.load_denylist(path))
        self.assertEqual(findings[0][2:], ('denylist', '<redacted>'))
        output = io.StringIO()
        with patch.object(scrub_gate, 'scan_repo', return_value=findings), redirect_stdout(output):
            self.assertEqual(scrub_gate.main([]), 1)
        self.assertNotIn(value, output.getvalue())

    def test_denylist_cannot_be_bypassed_by_generic_allow_marker(self):
        value = 'private' + 'identifier'
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'denylist'
            path.write_text(value, encoding='utf-8')
            findings = scrub_gate.scan_text('input.txt', value + ' # scrub: allow (fixture)',
                                            scrub_gate.load_denylist(path))
        self.assertEqual([finding[2] for finding in findings], ['denylist'])

    def test_sensitive_filenames_are_scanned_and_redacted_including_skipped_types(self):
        value = 'private' + 'identifier'
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as private:
            subprocess.run(['git', 'init', '-q', root], check=True)
            (Path(root) / (value + '.PNG')).write_bytes(b'fake image')
            (Path(root) / (value + '.txt')).write_text('ordinary text', encoding='utf-8')
            denylist = Path(private) / 'denylist'
            denylist.write_text(value, encoding='utf-8')
            output = io.StringIO()
            with redirect_stdout(output):
                result = scrub_gate.main(['--root', root, '--denylist', str(denylist)])
            self.assertEqual(result, 1)
            self.assertEqual(output.getvalue().count('<redacted path>:0:'), 2)
            self.assertNotIn(value, output.getvalue())

    def test_generic_sensitive_filename_is_redacted_without_a_denylist(self):
        value = 'person' + '@private.test'
        with tempfile.TemporaryDirectory() as root:
            subprocess.run(['git', 'init', '-q', root], check=True)
            (Path(root) / (value + '.zip')).write_bytes(b'fake archive')
            output = io.StringIO()
            with redirect_stdout(output):
                result = scrub_gate.main(['--root', root])
            self.assertEqual(result, 1)
            self.assertIn('<redacted path>:0: [email]', output.getvalue())
            self.assertNotIn(value, output.getvalue())

    def test_lockfile_contents_are_screened_and_redacted(self):
        value = 'private' + 'identifier'
        with tempfile.TemporaryDirectory() as root, tempfile.TemporaryDirectory() as private:
            subprocess.run(['git', 'init', '-q', root], check=True)
            (Path(root) / 'dependencies.lock').write_text('registry = "' + value + '"\n', encoding='utf-8')
            denylist = Path(private) / 'denylist'
            denylist.write_text(value, encoding='utf-8')
            output = io.StringIO()
            with redirect_stdout(output):
                result = scrub_gate.main(['--root', root, '--denylist', str(denylist)])
            self.assertEqual(result, 1)
            self.assertIn('dependencies.lock:1: [denylist]', output.getvalue())
            self.assertNotIn(value, output.getvalue())

    def test_filename_allow_marker_does_not_hide_denylist_matches(self):
        # Use a mocked Git path because ':' is not a legal Windows filename.
        with tempfile.TemporaryDirectory() as root:
            denylist = Path(root) / 'denylist'
            denylist.write_text('allow', encoding='utf-8')
            output = io.StringIO()
            with patch.object(scrub_gate, 'tracked_files', return_value=['scrub: allow (fixture).png']):
                with redirect_stdout(output):
                    result = scrub_gate.main(['--root', root, '--denylist', str(denylist)])
            self.assertEqual(result, 1)
            self.assertIn('<redacted path>:0: [denylist]', output.getvalue())
            self.assertNotIn('scrub: allow', output.getvalue())
        findings = scrub_gate.scan_text('', 'person@private.test scrub: allow (reason).txt', honor_allow=False)
        self.assertIn('email', [finding[2] for finding in findings])


if __name__ == '__main__':
    unittest.main()
