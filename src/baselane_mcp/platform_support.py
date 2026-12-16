"""Platform-specific locking and Windows private-file checks."""
import errno
import os
import time
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def locked(fd):
    if os.name == 'nt':
        import msvcrt
        while True:
            try:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                break
            except OSError as exc:
                if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                    raise
                time.sleep(0.1)
        try:
            yield
        finally:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)


def windows_private(path: Path) -> bool:
    """Fail closed unless Windows ACL grants access only to the owner and system administrators."""
    import win32api
    import win32security
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32security.TOKEN_QUERY)
    current = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    sd = win32security.GetNamedSecurityInfo(str(path), win32security.SE_FILE_OBJECT,
        win32security.OWNER_SECURITY_INFORMATION | win32security.DACL_SECURITY_INFORMATION)
    current_sid = win32security.ConvertSidToStringSid(current)
    if win32security.ConvertSidToStringSid(sd.GetSecurityDescriptorOwner()) != current_sid:
        return False
    acl = sd.GetSecurityDescriptorDacl()
    if acl is None:
        return False
    allowed = {current_sid, 'S-1-5-18', 'S-1-5-32-544'}
    for index in range(acl.GetAceCount()):
        ace = acl.GetAce(index)
        if ace[0][0] != win32security.ACCESS_DENIED_ACE_TYPE:
            if ace[0][0] != win32security.ACCESS_ALLOWED_ACE_TYPE or win32security.ConvertSidToStringSid(ace[-1]) not in allowed:
                return False
    return True
