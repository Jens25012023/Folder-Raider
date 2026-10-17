import importlib.util
import tempfile
from pathlib import Path
import threading
import unittest
from unittest.mock import patch

from folder_raider import core
from folder_raider.service_runner import run_service_loop


class StepStop:
    def __init__(self, steps=1, on_wait=None):
        self.steps = steps
        self.waits = []
        self.on_wait = on_wait

    def is_set(self):
        return len(self.waits) >= self.steps

    def wait(self, seconds):
        self.waits.append(seconds)
        if self.on_wait:
            self.on_wait()
        return self.is_set()


class ServiceRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.source, self.target = self.root / "source", self.root / "target"
        self.source.mkdir()
        self.target.mkdir()
        self.config = core.Config(
            settings=core.Settings(target_dir=str(self.target), min_file_age_seconds=0,
                                   subfolder_per_client=False),
            clients=[core.Client("PC", folders=[str(self.source)], file_patterns=["*.pdf"])])
        core.save_config(self.config, self.root)

    def test_real_headless_transfer_respects_filters(self):
        (self.source / "scan.pdf").write_text("scan")
        (self.source / "bleibt.txt").write_text("text")
        run_service_loop(StepStop(), self.root)
        self.assertTrue((self.target / "scan.pdf").exists())
        self.assertTrue((self.source / "bleibt.txt").exists())

    def test_auto_run_disabled_does_not_move_files(self):
        self.config.settings.auto_run = False
        core.save_config(self.config, self.root)
        with patch("folder_raider.background.run_locked_transfer") as transfer:
            run_service_loop(StepStop(), self.root)
        transfer.assert_not_called()

    def test_interval_and_configuration_reload(self):
        def update():
            if len(stop.waits) == 2:
                self.config.clients[0].file_patterns = ["*.jpg"]
                core.save_config(self.config, self.root)
        stop = StepStop(steps=3, on_wait=update)
        with patch("folder_raider.background.run_locked_transfer", return_value=core.TransferSummary()) as transfer:
            run_service_loop(stop, self.root)
        self.assertEqual(transfer.call_count, 2)
        self.assertEqual(transfer.call_args.args[0].clients[0].file_patterns, ["*.jpg"])

    def test_bad_configuration_is_logged_and_never_transferred(self):
        for payload in ("{broken", '{"clients":[{"file_patterns":"*.pdf"}]}'):
            with self.subTest(payload=payload):
                (self.root / core.CONFIG_FILE_NAME).write_text(payload)
                stop = StepStop()
                with patch("folder_raider.background.run_locked_transfer") as transfer, \
                        self.assertLogs(core.logger, level="ERROR"):
                    run_service_loop(stop, self.root)
                transfer.assert_not_called()
                self.assertEqual(stop.waits, [10])

    def test_stop_before_start_does_not_transfer(self):
        with patch("folder_raider.background.run_locked_transfer") as transfer:
            run_service_loop(StepStop(steps=0), self.root)
        transfer.assert_not_called()


@unittest.skipUnless(importlib.util.find_spec("win32serviceutil"), "Optionale Dienstabhängigkeit nicht installiert")
class WindowsServiceAdapterTests(unittest.TestCase):
    def setUp(self):
        from folder_raider import windows_service
        self.module = windows_service

    def test_stop_requests_graceful_shutdown(self):
        service = self.module.FolderRaiderService.__new__(self.module.FolderRaiderService)
        service.stop_event = threading.Event()
        with patch.object(service, "ReportServiceStatus") as report:
            service.SvcStop()
        self.assertTrue(service.stop_event.is_set())
        report.assert_called_once_with(self.module.win32service.SERVICE_STOP_PENDING, waitHint=60000)

    def test_scm_run_uses_service_configuration_and_lifetime_marker(self):
        service = self.module.FolderRaiderService.__new__(self.module.FolderRaiderService)
        service.stop_event = threading.Event()
        with patch.object(core, "setup_logging") as logging, \
                patch("folder_raider.background.WindowsMutex") as mutex, \
                patch.object(self.module, "run_service_loop") as run:
            service.SvcDoRun()
        logging.assert_called_once()
        mutex.assert_called_once_with(self.module.background.SERVICE_MUTEX)
        run.assert_called_once_with(service.stop_event)
