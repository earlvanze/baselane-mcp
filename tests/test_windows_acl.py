import os
import tempfile
import unittest
from pathlib import Path


@unittest.skipUnless(os.name == 'nt', 'Windows ACL test')
class WindowsAclTests(unittest.TestCase):
    def test_rejects_access_granted_to_everyone(self):
        import win32api
        import win32security
        from baselane_mcp.platform_support import windows_private
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'headers.json'
            path.write_text('{}')
            token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
            user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
            acl = win32security.ACL()
            acl.AddAccessAllowedAce(win32security.ACL_REVISION, 0x1f01ff, user)
            win32security.SetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
                win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION | win32security.PROTECTED_DACL_SECURITY_INFORMATION,
                user, None, acl, None)
            self.assertTrue(windows_private(path))
            everyone = win32security.CreateWellKnownSid(win32security.WinWorldSid, None)
            acl.AddAccessAllowedAce(win32security.ACL_REVISION, 0x120089, everyone)
            win32security.SetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
                win32security.DACL_SECURITY_INFORMATION, None, None, acl, None)
            self.assertFalse(windows_private(path))
