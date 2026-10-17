"""Anbindung an den Windows Service Control Manager (optionale pywin32-Abhängigkeit)."""
import sys
import threading

import servicemanager
import win32service
import win32serviceutil

from . import background, core
from .service_runner import run_service_loop


class FolderRaiderService(win32serviceutil.ServiceFramework):
    _svc_name_ = "FolderRaider"
    _svc_display_name_ = core.APP_NAME
    _svc_description_ = "Verschiebt Dateien aus konfigurierten Quellordnern in einen zentralen Zielordner."
    if getattr(sys, "frozen", False):
        _exe_name_ = sys.executable

    def __init__(self, args):
        super().__init__(args)
        self.stop_event = threading.Event()

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING, waitHint=60000)
        self.stop_event.set()

    def SvcDoRun(self):
        try:
            core.setup_logging(background.service_data_dir() / "logs")
            with background.WindowsMutex(background.SERVICE_MUTEX):
                run_service_loop(self.stop_event)
        except Exception:
            core.logger.exception("Windows-Dienst abgebrochen")
            servicemanager.LogErrorMsg("Folder Raider wurde abgebrochen. Details in den Dienstprotokollen.")
            raise


def main():
    if getattr(sys, "frozen", False) and len(sys.argv) == 1:
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(FolderRaiderService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(FolderRaiderService)
