import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication

from folder_raider import core
from folder_raider.app import MainWindow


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
        log_file = Path(self.temp.name) / "logs" / "test.log"
        self.logging = patch.object(core, "setup_logging", return_value=log_file)
        self.logging.start()
        self.addCleanup(self.logging.stop)
        self.window = MainWindow()
        self.addCleanup(self.window.close)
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
            reopened.close()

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
                reopened.close()
