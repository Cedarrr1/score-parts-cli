"""DeepSeek credentials encrypted for the signed-in Windows user."""
import ctypes
import os
from ctypes import wintypes



class Blob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", ctypes.c_void_p)]


def _crypt(data, protect):
    buffer = ctypes.create_string_buffer(data)
    source = Blob(len(data), ctypes.addressof(buffer))
    target = Blob()
    dll = ctypes.WinDLL("crypt32", use_last_error=True)
    operation = dll.CryptProtectData if protect else dll.CryptUnprotectData
    if not operation(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(target)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return ctypes.string_at(target.data, target.size)
    finally:
        ctypes.windll.kernel32.LocalFree(ctypes.c_void_p(target.data))


REGISTRY_PATH = r"Software\ScoreParts\Agent"


def save_key(key):
    import winreg
    encrypted = _crypt(key.strip().encode(), True)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH) as record:
        winreg.SetValueEx(record, "DeepSeek", 0, winreg.REG_BINARY, encrypted)


def load_key():
    if os.name != "nt":
        return None
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGISTRY_PATH) as record:
            encrypted, _ = winreg.QueryValueEx(record, "DeepSeek")
    except FileNotFoundError:
        return None
    return _crypt(encrypted, False).decode()
