import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch
import uuid

from folder_raider import background, core


class AutostartTests(unittest.TestCase):
    def test_source_command_uses_absolute_quoted_paths(self):
        with patch.object(sys, "executable", r"C:\Python Test\python.exe"), \
                patch.object(Path, "is_file", return_value=True):
            command = background.autostart_command()
        self.assertTrue(command.startswith('"C:\\Python Test\\pythonw.exe" '))
        self.assertIn("main.py", command)
        self.assertTrue(command.endswith(" --background"))

    def test_frozen_command_uses_exe(self):
        with patch.object(sys, "frozen", True, create=True), \
                patch.object(sys, "executable", r"C:\Program Files\Folder Raider\FolderRaider.exe"):
            self.assertEqual(background.autostart_command(),
                             '"C:\\Program Files\\Folder Raider\\FolderRaider.exe" --background')

    def test_enable_and_disable_only_our_registry_value(self):
        registry = MagicMock()
        with patch.dict(sys.modules, {"winreg": registry}), \
                patch.object(background, "autostart_command", return_value='"app.exe" --background'):
            background.set_autostart(True)
            registry.SetValueEx.assert_called_once_with(
                registry.CreateKeyEx.return_value.__enter__.return_value,
                background.RUN_VALUE, 0, registry.REG_SZ, '"app.exe" --background')
            background.set_autostart(False)
            self.assertEqual(registry.DeleteValue.call_args.args[1], background.RUN_VALUE)

    def test_read_registry_and_missing_entry(self):
        registry = MagicMock()
        with patch.dict(sys.modules, {"winreg": registry}), \
                patch.object(background, "autostart_command", return_value="ours"):
            registry.QueryValueEx.return_value = ("ours", 1)
            self.assertTrue(background.autostart_enabled())
            registry.QueryValueEx.return_value = ("another-installation", 1)
            self.assertFalse(background.autostart_enabled())
            registry.QueryValueEx.side_effect = FileNotFoundError
            self.assertFalse(background.autostart_enabled())

    def test_registry_failure_is_not_swallowed(self):
        registry = MagicMock()
        registry.CreateKeyEx.side_effect = PermissionError("denied")
        with patch.dict(sys.modules, {"winreg": registry}):
            with self.assertRaises(PermissionError):
                background.set_autostart(True)


@unittest.skipUnless(os.name == "nt", "Windows-Kernelsperre")
class MutexTests(unittest.TestCase):
    def test_service_marker_is_visible_only_while_service_holds_it(self):
        name = r"Global\FolderRaider.Test.Service." + uuid.uuid4().hex
        with patch.object(background, "SERVICE_MUTEX", name):
            self.assertFalse(background.service_active())
            with background.WindowsMutex(name):
                self.assertTrue(background.service_active())
            self.assertFalse(background.service_active())

    def test_transfer_lock_excludes_other_process_and_releases_after_error(self):
        name = r"Global\FolderRaider.Test." + uuid.uuid4().hex
        script = (
            "from folder_raider.background import WindowsMutex, TransferBusyError\n"
            "import sys\n"
            "try:\n"
            "    with WindowsMutex(sys.argv[1]): pass\n"
            "except TransferBusyError:\n"
            "    sys.exit(23)\n"
        )
        with self.assertRaises(RuntimeError):
            with background.WindowsMutex(name):
                child = subprocess.run([sys.executable, "-c", script, name], timeout=10, capture_output=True)
                self.assertEqual(child.returncode, 23, child.stderr)
                raise RuntimeError("test")
        child = subprocess.run([sys.executable, "-c", script, name], timeout=10, capture_output=True)
        self.assertEqual(child.returncode, 0, child.stderr)

    def test_service_blocks_desktop_even_after_transfer_lock_is_acquired(self):
        with patch.object(background, "service_active", return_value=True), \
                patch.object(core, "run_transfer") as transfer:
            with self.assertRaises(background.TransferBusyError):
                background.run_locked_transfer(core.Config(), desktop=True)
            transfer.assert_not_called()
