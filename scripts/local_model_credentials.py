"""Store the launcher's DashScope key in the current Windows user's vault."""

import ctypes
from ctypes import wintypes
import hashlib
import os


CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class _Credential(ctypes.Structure):
    _fields_ = [
        ('Flags', wintypes.DWORD),
        ('Type', wintypes.DWORD),
        ('TargetName', wintypes.LPWSTR),
        ('Comment', wintypes.LPWSTR),
        ('LastWritten', wintypes.FILETIME),
        ('CredentialBlobSize', wintypes.DWORD),
        ('CredentialBlob', ctypes.c_void_p),
        ('Persist', wintypes.DWORD),
        ('AttributeCount', wintypes.DWORD),
        ('Attributes', ctypes.c_void_p),
        ('TargetAlias', wintypes.LPWSTR),
        ('UserName', wintypes.LPWSTR),
    ]


_CredentialPointer = ctypes.POINTER(_Credential)


def _target(root):
    project = os.path.normcase(str(root.resolve())).encode('utf-8')
    return 'DHU-Journal-Agent/DashScope/' + hashlib.sha256(project).hexdigest()[:24]


def _api():
    if os.name != 'nt':
        raise RuntimeError('Windows Credential Manager is only available on Windows.')
    api = ctypes.WinDLL('Advapi32.dll', use_last_error=True)
    api.CredReadW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_CredentialPointer)]
    api.CredReadW.restype = wintypes.BOOL
    api.CredWriteW.argtypes = [_CredentialPointer, wintypes.DWORD]
    api.CredWriteW.restype = wintypes.BOOL
    api.CredDeleteW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD]
    api.CredDeleteW.restype = wintypes.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    api.CredFree.restype = None
    return api


def _valid_key(key):
    return 1 <= len(key) <= 512 and all('!' <= character <= '~' for character in key)


def _credential_error(action, code):
    return RuntimeError(f'Windows Credential Manager could not {action} the project key (error {code}).')


def read_dashscope_key(root):
    api = _api()
    pointer = _CredentialPointer()
    if not api.CredReadW(_target(root), CRED_TYPE_GENERIC, 0, ctypes.byref(pointer)):
        code = ctypes.get_last_error()
        if code == ERROR_NOT_FOUND:
            return None
        raise _credential_error('read', code)
    try:
        credential = pointer.contents
        if not credential.CredentialBlob or not 1 <= credential.CredentialBlobSize <= 512:
            raise RuntimeError('Saved project key is invalid. Replace it with --save-key.')
        key = ctypes.string_at(credential.CredentialBlob, credential.CredentialBlobSize).decode('ascii', errors='replace')
        if not _valid_key(key):
            raise RuntimeError('Saved project key is invalid. Replace it with --save-key.')
        return key
    finally:
        api.CredFree(pointer)


def save_dashscope_key(root, key):
    if not _valid_key(key):
        raise RuntimeError('Invalid DashScope key: use a non-empty key without whitespace.')
    api = _api()
    blob = ctypes.create_string_buffer(key.encode('ascii'))
    try:
        credential = _Credential(Type=CRED_TYPE_GENERIC, TargetName=_target(root), UserName='DashScope',
                                 CredentialBlobSize=len(key), CredentialBlob=ctypes.addressof(blob),
                                 Persist=CRED_PERSIST_LOCAL_MACHINE)
        if not api.CredWriteW(ctypes.byref(credential), 0):
            raise _credential_error('save', ctypes.get_last_error())
    finally:
        ctypes.memset(blob, 0, ctypes.sizeof(blob))


def forget_dashscope_key(root):
    if _api().CredDeleteW(_target(root), CRED_TYPE_GENERIC, 0):
        return True
    code = ctypes.get_last_error()
    if code == ERROR_NOT_FOUND:
        return False
    raise _credential_error('remove', code)
