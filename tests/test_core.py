import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from folder_raider import core
from folder_raider.core import Client, Config, Settings


class ValidationTests(unittest.TestCase):
    def test_file_patterns_are_case_insensitive_and_empty_means_all(self):
        self.assertTrue(core.matches_file_patterns("Scan.PDF", ["*.pdf", "*.jpg"]))
        self.assertTrue(core.matches_file_patterns("Scan.JPG", ["*.pdf", "*.jpg"]))
        self.assertFalse(core.matches_file_patterns("Scan.txt", ["*.pdf", "*.jpg"]))
        self.assertTrue(core.matches_file_patterns("Scan.txt", []))
        with self.assertRaises(ValueError):
            core.validate_file_patterns([r"C:\*.pdf"])
        with self.assertRaises(ValueError):
            core.validate_file_patterns("*.pdf")

    def test_unc_paths(self):
        self.assertTrue(core.validate_unc(r"\\Desktop-PC\ScannerInbox"))
        self.assertTrue(core.validate_unc(r"\\server\share\sub\dir"))
        self.assertTrue(core.validate_unc(r"  \\server\share\  "))
        self.assertFalse(core.validate_unc(r"\\server"))
        self.assertFalse(core.validate_unc(r"C:\temp"))
        self.assertFalse(core.validate_unc(""))

    def test_valid_folder_accepts_local_and_unc(self):
        self.assertTrue(core.is_valid_folder(r"C:\Scans"))
        self.assertTrue(core.is_valid_folder(r"\\nas\eingang"))
        self.assertFalse(core.is_valid_folder(r"\\nas"))
        self.assertFalse(core.is_valid_folder("relativ\\pfad"))

    def test_effective_host_falls_back_to_unc(self):
        self.assertEqual(Client("A", folders=[r"\\scanner-pc\in"]).effective_host, "scanner-pc")
        self.assertEqual(Client("A", host=" 10.0.0.5 ", folders=[r"\\x\y"]).effective_host, "10.0.0.5")

    def test_safe_folder_name(self):
        self.assertEqual(core.safe_folder_name('PC: "Büro"/1.'), "PC_ _Büro__1")
        self.assertEqual(core.safe_folder_name("..."), "Client")


class MoveTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.src = self.root / "src"
        self.dst = self.root / "dst"
        self.src.mkdir()
        self.dst.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def _file(self, path: Path, content: str = "x", age: float = 3600) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def _config(self, **settings) -> Config:
        base = dict(target_dir=str(self.dst), subfolder_per_client=False, min_file_age_seconds=0)
        base.update(settings)
        return Config(settings=Settings(**base), clients=[Client("PC 1", folders=[str(self.src)])])

    def test_unique_destination(self):
        self._file(self.dst / "Datei.pdf")
        self._file(self.dst / "Datei (1).pdf")
        self.assertEqual(core.unique_destination(self.dst / "Datei.pdf").name, "Datei (2).pdf")
        self.assertEqual(core.unique_destination(self.dst / "Neu.pdf").name, "Neu.pdf")

    def test_move_file_renames_on_conflict_and_removes_source(self):
        src = self._file(self.src / "scan.pdf", "neu")
        self._file(self.dst / "scan.pdf", "alt")
        final = core.move_file(src, self.dst)
        self.assertEqual(final.name, "scan (1).pdf")
        self.assertEqual(final.read_text(encoding="utf-8"), "neu")
        self.assertEqual((self.dst / "scan.pdf").read_text(encoding="utf-8"), "alt")
        self.assertFalse(src.exists())
        self.assertEqual([p.name for p in self.dst.iterdir() if p.name.endswith(core.PART_SUFFIX)], [])

    def test_locked_source_keeps_no_duplicate(self):
        src = self._file(self.src / "offen.pdf")
        with open(src, "rb"):
            if os.name != "nt":
                self.skipTest("Dateisperren nur unter Windows")
            with self.assertRaises(OSError):
                core.move_file(src, self.dst)
        self.assertTrue(src.exists())
        self.assertEqual(list(self.dst.iterdir()), [])

    def test_run_transfer_respects_min_age_and_subfolder_per_client(self):
        self._file(self.src / "alt.txt", age=600)
        self._file(self.src / "frisch.txt", age=0)
        summary = core.run_transfer(self._config(min_file_age_seconds=60, subfolder_per_client=True))
        self.assertEqual(summary.moved, 1)
        self.assertTrue((self.dst / "PC 1" / "alt.txt").exists())
        self.assertTrue((self.src / "frisch.txt").exists())

    def test_run_transfer_subdirs(self):
        self._file(self.src / "a" / "b.txt")
        self._file(self.src / "top.txt")
        summary = core.run_transfer(self._config())
        self.assertEqual(summary.moved, 1)
        self.assertTrue((self.src / "a" / "b.txt").exists())
        summary = core.run_transfer(self._config(include_subdirs=True))
        self.assertEqual(summary.moved, 1)
        self.assertTrue((self.dst / "a" / "b.txt").exists())

    def test_target_inside_source_is_not_reprocessed(self):
        target = self.src / "ausgang"
        target.mkdir()
        self._file(self.src / "x.txt")
        config = Config(settings=Settings(target_dir=str(target), include_subdirs=True, min_file_age_seconds=0,
                                          subfolder_per_client=False),
                        clients=[Client("PC", folders=[str(self.src)])])
        self.assertEqual(core.run_transfer(config).moved, 1)
        self.assertEqual(core.run_transfer(config).moved, 0)
        self.assertTrue((target / "x.txt").exists())

    def test_source_equals_destination_is_rejected(self):
        self._file(self.dst / "x.txt")
        config = Config(settings=Settings(target_dir=str(self.dst), subfolder_per_client=False, min_file_age_seconds=0),
                        clients=[Client("PC", folders=[str(self.dst)])])
        summary = core.run_transfer(config)
        self.assertEqual((summary.moved, summary.errors), (0, 1))
        self.assertEqual([p.name for p in self.dst.iterdir()], ["x.txt"])

    def test_missing_target_and_unreachable_folder(self):
        summary = core.run_transfer(Config(settings=Settings(target_dir="")))
        self.assertEqual(summary.errors, 1)
        config = self._config()
        config.clients[0].folders = [str(self.root / "fehlt")]
        summary = core.run_transfer(config)
        self.assertEqual(summary.events[0].level, "warning")

    def test_offline_unc_host_is_skipped_quickly(self):
        checked = []
        cache = core.ReachabilityCache(check=lambda host: checked.append(host) or False)
        config = self._config()
        config.clients[0].folders = [r"\\offline-pc\scans", r"\\OFFLINE-PC\export"]
        started = time.monotonic()
        summary = core.run_transfer(config, reachability=cache)
        self.assertLess(time.monotonic() - started, 1)
        self.assertEqual([e.message for e in summary.events], ["PC nicht erreichbar (SMB)"] * 2)
        self.assertEqual(checked, ["offline-pc"])

    def test_local_client_detection(self):
        self.assertTrue(Client("A", folders=[r"C:\Scans"]).is_local)
        self.assertFalse(Client("A", folders=[r"\\pc\scans"]).is_local)
        self.assertFalse(Client("A", host="pc", folders=[r"C:\Scans"]).is_local)

    def test_disabled_client_is_skipped(self):
        self._file(self.src / "x.txt")
        config = self._config()
        config.clients[0].enabled = False
        self.assertEqual(core.run_transfer(config).moved, 0)

    def test_filters_apply_to_pending_count_and_recursive_transfers(self):
        self._file(self.src / "Scan.PDF")
        self._file(self.src / "sub" / "Foto.JPG")
        self._file(self.src / "bleibt.txt")
        self._file(self.src / ("intern.pdf" + core.PART_SUFFIX))
        config = self._config(include_subdirs=True)
        config.clients[0].file_patterns = ["*.pdf", "*.jpg"]
        self.assertEqual(core.check_client(config.clients[0], config.settings).pending, 2)
        summary = core.run_transfer(config)
        self.assertEqual((summary.moved, summary.errors), (2, 0))
        self.assertTrue((self.src / "bleibt.txt").exists())
        self.assertTrue((self.dst / "Scan.PDF").exists())
        self.assertTrue((self.dst / "sub" / "Foto.JPG").exists())
        self.assertEqual(core.check_client(config.clients[0], config.settings).pending, 0)


class ConfigTests(unittest.TestCase):
    def test_background_and_filter_settings_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Config(settings=Settings(close_to_tray=False, notifications=False),
                            clients=[Client("PC", file_patterns=["*.pdf", "*.jpg"])])
            core.save_config(config, Path(tmp))
            loaded = core.load_config(Path(tmp))
            self.assertFalse(loaded.settings.close_to_tray)
            self.assertFalse(loaded.settings.notifications)
            self.assertEqual(loaded.clients[0].file_patterns, ["*.pdf", "*.jpg"])
        old = core.config_from_dict({"clients": [{"name": "Alt"}]})
        self.assertEqual(old.clients[0].file_patterns, [])
        self.assertTrue(old.settings.close_to_tray)

    def test_roundtrip_and_migration(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)
            (directory / core.LEGACY_CONFIG_FILE_NAME).write_text(json.dumps({
                "theme": "dark",
                "clients": [{"name": "Alt", "ip": "1.2.3.4", "folders": [r"\\a\b"], "notify": True}],
            }), encoding="utf-8")
            config = core.load_config(directory)
            self.assertEqual(config.settings.theme, "dark")
            self.assertEqual((config.clients[0].name, config.clients[0].host), ("Alt", "1.2.3.4"))

            config.settings.target_dir = r"\\nas\eingang"
            core.save_config(config, directory)
            loaded = core.load_config(directory)
            self.assertEqual(loaded.settings.target_dir, r"\\nas\eingang")
            self.assertEqual(loaded.clients[0].id, config.clients[0].id)
            self.assertEqual([p.name for p in directory.glob("*.tmp")], [])

    def test_corrupt_config_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / core.CONFIG_FILE_NAME).write_text("{kaputt", encoding="utf-8")
            self.assertEqual(core.load_config(Path(tmp)).clients, [])

    def test_unknown_fields_and_bad_values_are_tolerated(self):
        config = core.config_from_dict({"settings": {"interval_minutes": 0, "theme": "pink", "neu": 1},
                                        "clients": [{"name": "X", "extra": True}]})
        self.assertEqual(config.settings.interval_minutes, 1)
        self.assertEqual(config.settings.theme, "auto")
        self.assertEqual(config.clients[0].name, "X")


if __name__ == "__main__":
    unittest.main()
