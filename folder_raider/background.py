"""Windows-Integration ohne Qt: Autostart und prozessübergreifende Übertragungssperre."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import threading
from typing import Callable

from . import core

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Folder Raider"
SERVICE_MUTEX = r"Global\FolderRaider.Service"
TRANSFER_MUTEX = r"Global\FolderRaider.Transfer"


def autostart_command() -> str:
    if getattr(sys, "frozen", False):
        args = [sys.executable, "--background"]
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        if not pythonw.is_file():
            raise OSError("pythonw.exe wurde neben dem Python-Interpreter nicht gefunden.")
        args = [str(pythonw), str(Path(__file__).resolve().parent.parent / "main.py"), "--background"]
    return subprocess.list2cmdline(args)


def autostart_enabled() -> bool:
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
    except FileNotFoundError:
        return False
    return value == autostart_command()


def set_autostart(enabled: bool) -> None:
    import winreg
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass  # Bereits deaktiviert.


def service_data_dir() -> Path:
    return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / core.APP_NAME


def _kernel32():
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.ReleaseMutex.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    return kernel


def service_active() -> bool:
    kernel = _kernel32()
    handle = kernel.OpenMutexW(0x00100000, False, SERVICE_MUTEX)  # SYNCHRONIZE
    if handle:
        kernel.CloseHandle(handle)
        return True
    error = ctypes.get_last_error()
    if error == 5:
        return True  # Dienstkonto besitzt die Sperre; Zugriff auf das Handle ist nicht nötig.
    if error == 2:
        return False
    raise ctypes.WinError(error)


class TransferBusyError(OSError):
    pass


class WindowsMutex:
    """Kernel-Sperre, die Windows auch nach einem Prozessabsturz freigibt."""

    def __init__(self, name: str):
        self.name = name
        self.handle = None
        self.kernel = _kernel32()

    def __enter__(self):
        self.handle = self.kernel.CreateMutexW(None, False, self.name)
        if not self.handle:
            error = ctypes.get_last_error()
            if error == 5:
                raise TransferBusyError("Eine andere Instanz oder der Dienst hält die Übertragungssperre.")
            raise ctypes.WinError(error)
        result = self.kernel.WaitForSingleObject(self.handle, 0)
        if result not in (0, 0x80):  # WAIT_OBJECT_0 / WAIT_ABANDONED
            error = ctypes.get_last_error()
            self.kernel.CloseHandle(self.handle)
            self.handle = None
            if result == 0x102:
                raise TransferBusyError("Eine andere Instanz überträgt bereits Dateien.")
            raise ctypes.WinError(error)
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.kernel.ReleaseMutex(self.handle)
        self.kernel.CloseHandle(self.handle)
        self.handle = None


def run_locked_transfer(config: core.Config, on_event: Callable[[core.TransferEvent], None] | None = None,
                        cancel: threading.Event | None = None, *, desktop: bool = False) -> core.TransferSummary:
    with WindowsMutex(TRANSFER_MUTEX):
        if desktop and service_active():
            raise TransferBusyError("Der Windows-Dienst übernimmt die Übertragung.")
        return core.run_transfer(config, on_event, cancel)
