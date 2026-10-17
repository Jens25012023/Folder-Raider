import os
from pathlib import Path
import subprocess
import unittest


@unittest.skipUnless(os.name == "nt", "Windows-Installer")
class InstallerHelperTests(unittest.TestCase):
    def run_helper(self, action, service="none", process=False, missing=False):
        script = Path(__file__).resolve().parent.parent / "installer" / "service.ps1"
        install_dir = r"C:\Program Files\Folder Raider"
        wrapper = r"""
$ErrorActionPreference = 'Stop'
function Get-Service {
    param($Name, $ErrorAction)
    if ($env:FR_TEST_SERVICE -eq 'none') { return }
    $status = if ($env:FR_TEST_SERVICE -eq 'running') { 'Running' } else { 'Stopped' }
    [pscustomobject]@{ Name = 'FolderRaider'; Status = $status }
}
function Get-CimInstance {
    param($ClassName, $Filter)
    $path = if ($env:FR_TEST_SERVICE -eq 'foreign') {
        '"C:\Other\Service.exe"'
    } else {
        '"C:\Program Files\Folder Raider\Service\FolderRaiderService.exe"'
    }
    [pscustomobject]@{ PathName = $path }
}
function Get-Process {
    param($ErrorAction)
    if ($env:FR_TEST_PROCESS -eq 'yes') {
        [pscustomobject]@{ Path = 'C:\Program Files\Folder Raider\FolderRaider.exe' }
    }
}
function Test-Path {
    param($LiteralPath, $PathType)
    return $env:FR_TEST_MISSING -ne 'yes'
}
function New-Service {
    param($Name, $BinaryPathName, $DisplayName, $Description, $StartupType)
    if ($Name -ne 'FolderRaider' -or $StartupType -ne 'Manual' -or
        $BinaryPathName -ne '"C:\Program Files\Folder Raider\Service\FolderRaiderService.exe"') {
        throw 'Incorrect service registration'
    }
    Write-Host 'REGISTERED_MANUAL'
}
& $env:FR_TEST_SCRIPT -Action $env:FR_TEST_ACTION -InstallDir $env:FR_TEST_DIR
exit $LASTEXITCODE
"""
        env = dict(os.environ, FR_TEST_SCRIPT=str(script), FR_TEST_DIR=install_dir,
                   FR_TEST_ACTION=action, FR_TEST_SERVICE=service,
                   FR_TEST_PROCESS="yes" if process else "no", FR_TEST_MISSING="yes" if missing else "no")
        return subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", wrapper],
            env=env, capture_output=True, timeout=30)

    def test_clean_machine_passes_preflight(self):
        result = self.run_helper("Check")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_running_app_or_service_blocks_replacement(self):
        for service, process in (("running", False), ("none", True)):
            with self.subTest(service=service, process=process):
                result = self.run_helper("Check", service, process)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"Tray", result.stderr)

    def test_foreign_service_is_never_modified(self):
        for action in ("Check", "Install", "Uninstall"):
            with self.subTest(action=action):
                result = self.run_helper(action, "foreign")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(b"anderer", result.stderr)

    def test_initial_install_registers_manual_service(self):
        result = self.run_helper("Install")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(b"REGISTERED_MANUAL", result.stdout)

    def test_update_keeps_existing_service_configuration(self):
        result = self.run_helper("Install", "stopped")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn(b"REGISTERED_MANUAL", result.stdout)

    def test_missing_service_binary_fails_explicitly(self):
        result = self.run_helper("Install", missing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"fehlt", result.stderr)

    def test_absent_service_uninstall_is_idempotent(self):
        result = self.run_helper("Uninstall")
        self.assertEqual(result.returncode, 0, result.stderr)
