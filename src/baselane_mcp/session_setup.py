"""Interactive local creation of a private Baselane connector headers file."""
import argparse
import getpass
import json
import os
from pathlib import Path
import sys
import tempfile
import warnings

from baselane_mcp.browser_session import _account_query, _account_query_succeeded
from baselane_mcp.browser_headers import capture_browser_headers
from baselane_mcp.connector import Connector, _private_file, _state_directory

_HEADER_NAMES = ('cookie', 'authorization', 'x-firebase-appcheck', 'x-firebase-gmpid')


class VerificationFailed(Exception):
    """The staged or newly created session could not be verified."""


def _verify_headers(path: Path, state: Path) -> None:
    try:
        expected = os.environ.get('BASELANE_EXPECTED_WORKSPACE_ID')
        connector = Connector(path, state, expected) if expected is not None else Connector(path, state)
        result = connector._request(_account_query())
        if not _account_query_succeeded(result):
            raise ValueError()
    except Exception:
        raise VerificationFailed() from None


def write_headers(directory: Path, headers: dict[str, str], refresh: bool = False,
                  verify_before_replace: bool = False) -> tuple[Path, Path]:
    """Create a session, or explicitly replace its headers while retaining state."""
    if not directory.is_absolute():
        raise ValueError('directory must be an absolute path')
    if not isinstance(headers, dict) or set(headers) - set(_HEADER_NAMES):
        raise ValueError('unsupported header')
    if any(not isinstance(value, str) or not value or len(value) > 32768 or
           any(ord(char) < 32 or ord(char) == 127 for char in value) for value in headers.values()):
        raise ValueError('headers must be nonempty single-line values')
    if not (headers.get('cookie') or headers.get('authorization')):
        raise ValueError('cookie or authorization is required')
    if refresh and (not directory.is_dir() or not (directory / 'state').is_dir()):
        raise ValueError('refresh requires an existing session and state directory')
    _state_directory(directory)
    state_dir = directory / 'state'
    _state_directory(state_dir)
    path = directory / 'headers.json'
    if refresh:
        _private_file(path)
        fd, temp_path = tempfile.mkstemp(prefix='.headers-', dir=directory)
        destination = Path(temp_path)
    else:
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, 'O_NOFOLLOW', 0), 0o600)
        destination = path
    try:
        # On Windows, ensure the inherited ACL is private before writing secrets.
        _private_file(destination)
        with os.fdopen(fd, 'w', encoding='utf-8') as file:
            fd = -1
            json.dump(headers, file, ensure_ascii=True)
            file.flush()
            os.fsync(file.fileno())
        if verify_before_replace:
            _verify_headers(destination, state_dir)
        if refresh:
            _private_file(path)
            os.replace(destination, path)
    except BaseException:
        if fd != -1:
            os.close(fd)
        # Remove only the new file created by this invocation.
        try:
            destination.unlink()
        except OSError:
            pass
        raise
    return path, state_dir


def main() -> None:
    parser = argparse.ArgumentParser(description='Create a private Baselane headers file from a browser or masked terminal input.')
    parser.add_argument('--directory', type=Path, required=True, help='Absolute path to a private per-account directory')
    parser.add_argument('--verify', action='store_true', help='Run one read-only account query; verify before replacing headers during refresh')
    parser.add_argument('--refresh', action='store_true', help='Replace existing headers while keeping the state directory')
    parser.add_argument('--from-browser', action='store_true', help='Reload one signed-in local Baselane tab and capture its session headers; always verifies')
    parser.add_argument('--non-interactive', action='store_true', help='Allow unattended browser refresh with a configured expected workspace ID')
    args = parser.parse_args()
    workspace_guard = 'BASELANE_EXPECTED_WORKSPACE_ID' in os.environ
    expected_workspace = os.environ.get('BASELANE_EXPECTED_WORKSPACE_ID', '')
    if args.non_interactive and (not args.from_browser or not args.refresh or not expected_workspace
                                 or expected_workspace.strip() != expected_workspace):
        parser.error('--non-interactive requires --from-browser, --refresh, and BASELANE_EXPECTED_WORKSPACE_ID')
    if not args.non_interactive and (not sys.stdin.isatty() or not sys.stderr.isatty()):
        print('A local interactive terminal is required.', file=sys.stderr)
        raise SystemExit(2)
    if not args.directory.is_absolute():
        print('Directory must be an absolute path.', file=sys.stderr)
        raise SystemExit(2)
    try:
        # Check file existence before requesting credentials; O_EXCL also closes races.
        if args.refresh:
            if not args.directory.is_dir() or not (args.directory / 'state').is_dir():
                raise ValueError('session and state directory must already exist')
            _state_directory(args.directory)
            _state_directory(args.directory / 'state')
            _private_file(args.directory / 'headers.json')
        else:
            if os.path.lexists(args.directory / 'headers.json'):
                raise FileExistsError()
            _state_directory(args.directory)
            _state_directory(args.directory / 'state')
        if args.from_browser:
            print('Reloading the signed-in Baselane tab to capture session headers.', file=sys.stderr)
            headers = capture_browser_headers(int(os.environ.get('BASELANE_CDP_PORT', '9222')))
        else:
            print('Paste header values privately. Leave unavailable fields empty.', file=sys.stderr)
            headers = {}
            with warnings.catch_warnings():
                warnings.simplefilter('error', getpass.GetPassWarning)
                for name in _HEADER_NAMES:
                    value = getpass.getpass(f'{name}: ')
                    if value:
                        headers[name] = value
        path, state = write_headers(args.directory, headers, refresh=args.refresh,
                                    verify_before_replace=args.from_browser or workspace_guard or (args.refresh and args.verify))
    except VerificationFailed:
        print('Authentication unverified. Any existing headers and state were retained; check the session and required headers.', file=sys.stderr)
        raise SystemExit(1) from None
    except (Exception, KeyboardInterrupt):
        # Never include exception text: it might contain a pasted value.
        print('Setup failed. Check directory privacy, header values, and whether the session exists as expected.', file=sys.stderr)
        raise SystemExit(2) from None
    print('Private headers refreshed; existing state retained.' if args.refresh else 'Private headers file and state directory created.')
    print(json.dumps({'BASELANE_HEADERS_FILE': str(path), 'BASELANE_STATE_DIR': str(state)}, indent=2))
    if args.verify or args.from_browser or workspace_guard:
        if not args.refresh and not args.from_browser and not workspace_guard:
            try:
                _verify_headers(path, state)
            except VerificationFailed:
                print('Authentication unverified. Check the session and required headers; no account records were displayed.', file=sys.stderr)
                raise SystemExit(1) from None
        print('Authentication and configured workspace verified with read-only queries.' if workspace_guard
              else 'Authentication verified with a read-only query.')


if __name__ == '__main__':
    main()
