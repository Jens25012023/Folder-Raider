import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QSystemTrayIcon

from folder_raider import background, core
from folder_raider.app import ClientDialog, MainWindow


class BrandingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.env = patch.dict(os.environ, {"APPDATA": self.temp.name})
        self.env.start()
        self.addCleanup(self.env.stop)
        startup = patch.object(background, "autostart_enabled", return_value=False)
        startup.start()
        self.addCleanup(startup.stop)
        service = patch.object(background, "service_active", return_value=False)
        service.start()
        self.addCleanup(service.stop)
        log_file = Path(self.temp.name) / "logs" / "test.log"
        self.logging = patch.object(core, "setup_logging", return_value=log_file)
        self.logging.start()
        self.addCleanup(self.logging.stop)
        self.window = MainWindow()
        self.addCleanup(self.window.quit_app)
        self.page = self.window.settings_page

    def make_logo(self):
        path = Path(self.temp.name) / "original.png"
        image = QImage(80, 40, QImage.Format_ARGB32)
        image.fill(QColor("red"))
        self.assertTrue(image.save(str(path)))
        return path

    def test_name_and_optional_logo_default(self):
        self.assertEqual(core.APP_NAME, "Folder Raider")
        self.assertEqual(self.window.windowTitle(), "Folder Raider")
        self.assertEqual(core.data_dir().name, "Tackis Folder Raider")
        self.assertEqual(self.page.settings.logo_path, "")
        self.assertFalse(self.page.logo_remove.isEnabled())
        self.assertFalse(self.window.windowIcon().isNull())

    def test_import_restart_replace_and_remove(self):
        source = self.make_logo()
        self.page._import_logo(str(source))
        source.unlink()
        saved = core.load_config()
        self.assertEqual(saved.settings.logo_path, str(core.data_dir() / "logo.png"))
        self.assertTrue(Path(saved.settings.logo_path).exists())
        self.assertEqual(self.page.logo_preview.pixmap().size().toTuple(), (48, 24))
        self.assertEqual(self.window.windowIcon().pixmap(16, 16).toImage().pixelColor(0, 0), QColor("red"))

        reopened = MainWindow()
        try:
            self.assertEqual(reopened.config.settings.logo_path, saved.settings.logo_path)
            self.assertTrue(reopened.settings_page.logo_remove.isEnabled())
            self.assertEqual(reopened.windowIcon().pixmap(16, 16).toImage().pixelColor(0, 0), QColor("red"))
            reopened.settings_page._import_logo(saved.settings.logo_path)
            self.assertTrue(Path(saved.settings.logo_path).exists())
            reopened.settings_page.logo_remove.click()
            self.assertEqual(core.load_config().settings.logo_path, "")
            self.assertFalse(reopened.settings_page.logo_remove.isEnabled())
            self.assertFalse(reopened.windowIcon().isNull())
        finally:
            reopened.quit_app()

    def test_invalid_logo_leaves_previous_selection_unchanged(self):
        self.page._import_logo(str(self.make_logo()))
        previous = Path(self.page.settings.logo_path).read_bytes()
        with patch("folder_raider.app.InfoBar.error") as error:
            self.page._import_logo(str(Path(self.temp.name) / "missing.png"))
        error.assert_called_once()
        self.assertEqual(Path(self.page.settings.logo_path).read_bytes(), previous)

    def test_logo_write_failure_is_reported(self):
        with patch("folder_raider.app.QSaveFile") as output, patch("folder_raider.app.InfoBar.error") as error:
            output.return_value.open.return_value = False
            output.return_value.errorString.return_value = "Zugriff verweigert"
            self.page._import_logo(str(self.make_logo()))
        error.assert_called_once()
        self.assertEqual(self.page.settings.logo_path, "")
        self.assertFalse(self.page.logo_remove.isEnabled())

    def test_missing_saved_logo_warns_and_can_be_removed(self):
        self.window.config.settings.logo_path = str(Path(self.temp.name) / "missing.png")
        core.save_config(self.window.config)
        with patch("folder_raider.app.InfoBar.warning") as warning:
            reopened = MainWindow()
            try:
                self.app.processEvents()
                warning.assert_called_once()
                self.assertFalse(reopened.windowIcon().isNull())
                reopened.settings_page.logo_remove.click()
                self.assertEqual(core.load_config().settings.logo_path, "")
            finally:
                reopened.quit_app()

    def test_close_hides_to_tray_and_keeps_timer_running(self):
        self.window.show()
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=True), \
                patch.object(self.window.tray, "isVisible", return_value=True):
            self.assertFalse(self.window.close())
        self.assertFalse(self.window.isVisible())
        self.assertTrue(self.window.timer.isActive())
        self.assertFalse(self.window.cancel_event.is_set())
        self.window._tray_activated(QSystemTrayIcon.Trigger)
        self.assertTrue(self.window.isVisible())

    def test_close_without_tray_or_with_setting_off_shuts_down(self):
        self.window.config.settings.close_to_tray = False
        self.assertTrue(self.window.close())
        self.assertFalse(self.window.timer.isActive())
        self.assertTrue(self.window.cancel_event.is_set())

    def test_close_without_system_tray_never_hides_app(self):
        with patch.object(QSystemTrayIcon, "isSystemTrayAvailable", return_value=False):
            self.assertTrue(self.window.close())
        self.assertTrue(self.window.cancel_event.is_set())

    def test_notification_is_aggregated_and_optional(self):
        with patch.object(self.window.tray, "isVisible", return_value=True), \
                patch.object(QSystemTrayIcon, "supportsMessages", return_value=True), \
                patch.object(self.window.tray, "showMessage") as message:
            self.window._on_transfer_done(core.TransferSummary(moved=3, errors=1))
            message.assert_called_once()
            self.assertIn("3", message.call_args.args[1])
            self.assertEqual(message.call_args.args[2], QSystemTrayIcon.Critical)
            message.reset_mock()
            self.window._on_transfer_done(core.TransferSummary())
            message.assert_not_called()
            self.window.config.settings.notifications = False
            self.window._on_transfer_done(core.TransferSummary(moved=1))
            message.assert_not_called()

    def test_autostart_failure_reverts_switch_and_reports_error(self):
        with patch.object(background, "set_autostart", side_effect=PermissionError("denied")), \
                patch("folder_raider.app.InfoBar.error") as error:
            self.page.autostart_switch.setChecked(True)
        self.assertFalse(self.page.autostart_switch.isChecked())
        error.assert_called_once()

    def test_service_running_disables_manual_and_automatic_transfer(self):
        self.window.config.settings.target_dir = self.temp.name
        self.window.next_run = 0
        with patch.object(background, "service_active", return_value=True), \
                patch.object(self.window.transfer_pool, "submit") as submit:
            self.window._tick()
            self.window.start_transfer(manual=True)
        submit.assert_not_called()
        self.assertFalse(self.window.dashboard.run_button.isEnabled())
        self.assertFalse(self.window.tray_run.isEnabled())
        self.assertIn("Windows-Dienst aktiv", self.window.dashboard.status_label.text())

    def test_unknown_service_status_pauses_desktop(self):
        with patch.object(background, "service_active", side_effect=OSError("status failed")), \
                patch.object(self.window.transfer_pool, "submit") as submit:
            self.window._tick()
        submit.assert_not_called()
        self.assertFalse(self.window.dashboard.run_button.isEnabled())
        self.assertIn("unbekannt", self.window.dashboard.status_label.text())

    def test_client_filter_editor_validates_and_saves_patterns(self):
        client = core.Client("PC", folders=[self.temp.name])
        dialog = ClientDialog(client, False, self.window)
        dialog.filters_edit.setText("*.pdf; *.jpg")
        self.assertTrue(dialog.validate())
        self.assertEqual(client.file_patterns, ["*.pdf", "*.jpg"])
        dialog.filters_edit.setText(r"C:\*.pdf")
        self.assertFalse(dialog.validate())
        self.assertEqual(client.file_patterns, ["*.pdf", "*.jpg"])

    def test_service_export_keeps_filters_and_settings(self):
        self.window.config.settings.target_dir = self.temp.name
        self.window.config.clients.append(core.Client("PC", file_patterns=["*.pdf"]))
        directory = Path(self.temp.name) / "export"
        directory.mkdir()
        with patch("folder_raider.app.QFileDialog.getExistingDirectory", return_value=str(directory)):
            self.window._export_service()
        exported = core.load_config(directory)
        self.assertEqual(exported.settings.target_dir, self.temp.name)
        self.assertEqual(exported.clients[0].file_patterns, ["*.pdf"])
