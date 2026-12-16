import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class HistoryScrubTests(unittest.TestCase):
    def test_removed_content_is_found_without_printing_it(self):
        script = Path(__file__).resolve().parents[1] / 'tools' / 'scrub_history.py'
        with tempfile.TemporaryDirectory() as root:
            def git(*args):
                subprocess.run(['git', '-C', root, *args], check=True, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
            git('init')
            git('config', 'user.email', 'example@example.test')
            git('config', 'user.name', 'Example')
            marker = 'private' + '-historical-marker'
            path = Path(root) / 'data.txt'
            path.write_text(marker, encoding='utf-8')
            git('add', 'data.txt')
            git('commit', '-m', 'first')
            path.write_text('clean\n', encoding='utf-8')
            git('add', 'data.txt')
            git('commit', '-m', 'second')
            denylist = Path(root).parent / (Path(root).name + '-denylist')
            try:
                denylist.write_text(marker + '\n', encoding='utf-8')
                result = subprocess.run([sys.executable, str(script), '--root', root, '--denylist', str(denylist)],
                                        capture_output=True, text=True, env=os.environ.copy())
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn('denylist: 1', result.stdout)
                self.assertNotIn(marker, result.stdout + result.stderr)
            finally:
                denylist.unlink(missing_ok=True)


if __name__ == '__main__':
    unittest.main()
